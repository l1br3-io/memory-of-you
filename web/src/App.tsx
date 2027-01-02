import { useEffect, useRef, useState } from 'react'
import { postQuestion } from './api'
import { AnswerView } from './components/AnswerView'
import { LockedView } from './components/LockedView'
import { QuestionForm } from './components/QuestionForm'
import { RefusalView } from './components/RefusalView'
import { StatusBanner } from './components/StatusBanner'
import { useHealth } from './health'
import { openSession, sessionAtLoad, unauthorized, type Session } from './session'
import type { Capture } from './speech/dictation'
import type { AnswerBody, AskResult, Failure, ModelInfo, Refusal } from './types'

// The server takes 1 to 500 characters, after trimming. The form holds to it;
// this stands behind it for a value that arrives another way.
const LIMIT = 500

// What the page is to the one who opened it: opening, while a ticket is
// traded; then open, with a token, or locked, without one.
type Access = 'opening' | Session['state']

// The five states of a question. An answer carries the model that gave it and
// the host it came from, where that is known.
type Screen =
  | { state: 'idle' }
  | { state: 'asking' }
  | { state: 'answered'; answer: AnswerBody; model: ModelInfo; host: string | null }
  | { state: 'refused'; refusal: Refusal }
  | { state: 'failed'; failure: Failure }

function screenOf(result: AskResult, host: string | null): Screen {
  switch (result.kind) {
    case 'answered':
      return { state: 'answered', answer: result.answer, model: result.model, host }
    case 'refused':
      return { state: 'refused', refusal: result.refusal }
    default:
      return { state: 'failed', failure: result }
  }
}

// The capture of the form's dictation: the browser's own, or a fake of the tests.
interface AppProps {
  capture?: Capture
}

export default function App({ capture }: AppProps) {
  // Known at the first render, and without a request: with a ticket in the
  // address the page is opening; with a token in the tab, it is open.
  const [access, setAccess] = useState<Access>(sessionAtLoad)
  const [screen, setScreen] = useState<Screen>({ state: 'idle' })
  // Each submission takes a number. A reply is shown only while its number is
  // the latest, so a slow reply to an older question is ignored.
  const latest = useRef(0)
  const lastQuestion = useRef('')
  // The tick the last question was asked with, for asking it again.
  const lastUseCloud = useRef(false)
  const result = useRef<HTMLDivElement>(null)
  // The one trade of the page. Development mounts the page twice (StrictMode,
  // in main.tsx), and a ticket is redeemed once: a second trade would be
  // refused, and lock the page. Both mounts wait on this one.
  const opening = useRef<Promise<Session> | null>(null)

  // With a ticket in the address, the page waits on its trade: until the
  // trade has ended there is no form, and no request but the trade.
  useEffect(() => {
    if (access !== 'opening') return
    opening.current ??= openSession()
    void opening.current.then((session) => setAccess(session.state))
  }, [access])

  // The dependencies, read once the page is open and again on Retry: what is
  // down is named in a banner above the form, nothing is shown when all is
  // ready, and a read that says UNAUTHORIZED locks the page.
  const health = useHealth({ open: access === 'open', onUnauthorized: () => setAccess('locked') })

  async function ask(value: string, useCloud: boolean) {
    const question = value.trim()
    if (question.length === 0 || question.length > LIMIT) return
    const number = ++latest.current
    lastQuestion.current = question
    lastUseCloud.current = useCloud
    setScreen({ state: 'asking' })

    // The cloud's host as the page knew it when the question was asked: an
    // answer by the cloud ends by naming where it came from.
    const host = health.cloud?.host ?? null
    const reply = await postQuestion(question, useCloud)
    if (number !== latest.current) return
    if (unauthorized(reply)) {
      setAccess('locked')
      return
    }
    setScreen(screenOf(reply, host))
  }

  // Focus follows the result: once an answer, a refusal or an error has
  // arrived, a keyboard user is where it is. Nothing is focused on load.
  const settled = screen.state !== 'idle' && screen.state !== 'asking'
  useEffect(() => {
    if (settled) result.current?.focus()
  }, [screen, settled])

  const asking = screen.state === 'asking'

  return (
    <main className="page">
      <h1>Memory of you</h1>
      <p className="lede">Ask a question about your past, answered from your Telegram history.</p>
      {access === 'locked' && <LockedView />}
      {access === 'open' && (
        <>
          <StatusBanner status={health.banner} onRetry={health.read} />
          <QuestionForm
            asking={asking}
            cloud={health.cloud}
            speechReady={health.speechReady}
            capture={capture}
            onSubmit={(question, useCloud) => {
              void ask(question, useCloud)
            }}
          />
          <div
            ref={result}
            className="result"
            role="status"
            aria-live="polite"
            aria-busy={asking}
            tabIndex={-1}
          >
            {screen.state === 'asking' && <StatusBanner status={{ kind: 'pending' }} />}
            {screen.state === 'answered' && (
              <AnswerView
                answer={screen.answer}
                model={screen.model}
                host={screen.host}
                ttsReady={health.ttsReady}
                onUnauthorized={() => setAccess('locked')}
              />
            )}
            {screen.state === 'refused' && (
              <RefusalView
                refusal={screen.refusal}
                onRetry={() => {
                  void ask(lastQuestion.current, lastUseCloud.current)
                }}
              />
            )}
            {screen.state === 'failed' && (
              <StatusBanner status={{ kind: 'failed', failure: screen.failure }} />
            )}
          </div>
        </>
      )}
    </main>
  )
}
