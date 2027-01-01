import { useEffect, useRef, useState } from 'react'
import { checkHealth, postQuestion } from './api'
import { AnswerView } from './components/AnswerView'
import { LockedView } from './components/LockedView'
import { QuestionForm } from './components/QuestionForm'
import { RefusalView } from './components/RefusalView'
import { StatusBanner, type Status } from './components/StatusBanner'
import { openSession, sessionAtLoad, type Session } from './session'
import type { Capture } from './speech/dictation'
import type {
  AnswerBody,
  AskResult,
  Failure,
  HealthResult,
  ModelInfo,
  ReadyCloud,
  Refusal,
} from './types'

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

// A reply that says UNAUTHORIZED has shown the page's token worth nothing:
// api.ts has dropped the stored one, and the page locks.
function unauthorized(result: AskResult | HealthResult): boolean {
  return result.kind === 'error' && result.code === 'UNAUTHORIZED'
}

// The banner of the dependencies: nothing when they are ready.
function bannerOf(result: HealthResult): Status | null {
  if (result.kind !== 'health') return { kind: 'failed', failure: result }
  return result.health.status === 'DEGRADED' ? { kind: 'degraded', health: result.health } : null
}

// The cloud a tick can have, from a read of health: ready, or nothing. A read
// that failed says nothing, and then there is no box.
function cloudOf(result: HealthResult): ReadyCloud | null {
  if (result.kind !== 'health') return null
  const { cloud } = result.health
  return cloud.state === 'READY' ? { model: cloud.model, host: cloud.host } : null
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
  const [banner, setBanner] = useState<Status | null>(null)
  // The cloud as the last read of health said it: ready, and then the form
  // shows its box, or nothing. Known only once the page is open.
  const [cloud, setCloud] = useState<ReadyCloud | null>(null)
  // Speech as the last read of health said it: true only for READY.
  const [speechReady, setSpeechReady] = useState(false)
  // Whether the answer can be read aloud, from the same read of health.
  const [ttsReady, setTtsReady] = useState(false)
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

  // A read of the dependencies, and what it does to the page: UNAUTHORIZED
  // locks it, and otherwise the banner is the reply's and so is the cloud's
  // box, there when the reply says the cloud is ready and not otherwise.
  function readHealth() {
    void checkHealth().then((health) => {
      if (unauthorized(health)) setAccess('locked')
      else {
        setBanner(bannerOf(health))
        setCloud(cloudOf(health))
        setSpeechReady(health.kind === 'health' && health.health.speech?.state === 'READY')
        // The reading: its files are there, or they were and the last run
        // failed, whose next press tries again; anything else leaves it out.
        setTtsReady(
          health.kind === 'health' &&
            (health.health.tts?.state === 'READY' || health.health.tts?.state === 'FAILED'),
        )
      }
    })
  }

  // The dependencies are read once the page is open, and again on Retry: what
  // is down is named in a banner above the form, nothing is shown when all is
  // ready.
  useEffect(() => {
    if (access === 'open') readHealth()
  }, [access])

  async function ask(value: string, useCloud: boolean) {
    const question = value.trim()
    if (question.length === 0 || question.length > LIMIT) return
    const number = ++latest.current
    lastQuestion.current = question
    lastUseCloud.current = useCloud
    setScreen({ state: 'asking' })

    // The cloud's host as the page knew it when the question was asked: an
    // answer by the cloud ends by naming where it came from.
    const host = cloud?.host ?? null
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
          <StatusBanner status={banner} onRetry={readHealth} />
          <QuestionForm
            asking={asking}
            cloud={cloud}
            speechReady={speechReady}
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
                ttsReady={ttsReady}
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
