import { useEffect, useRef, useState } from 'react'
import { checkHealth, postQuestion } from './api'
import { AnswerView } from './components/AnswerView'
import { QuestionForm } from './components/QuestionForm'
import { RefusalView } from './components/RefusalView'
import { StatusBanner, type Status } from './components/StatusBanner'
import type { AnswerBody, AskResult, Failure, HealthResult, Refusal } from './types'

// The server takes 1 to 500 characters, after trimming. The form holds to it;
// this stands behind it for a value that arrives another way.
const LIMIT = 500

// The five states of a question.
type Screen =
  | { state: 'idle' }
  | { state: 'asking' }
  | { state: 'answered'; answer: AnswerBody }
  | { state: 'refused'; refusal: Refusal }
  | { state: 'failed'; failure: Failure }

function screenOf(result: AskResult): Screen {
  switch (result.kind) {
    case 'answered':
      return { state: 'answered', answer: result.answer }
    case 'refused':
      return { state: 'refused', refusal: result.refusal }
    default:
      return { state: 'failed', failure: result }
  }
}

// The banner of the dependencies: nothing when they are ready.
function bannerOf(result: HealthResult): Status | null {
  if (result.kind !== 'health') return { kind: 'failed', failure: result }
  return result.health.status === 'DEGRADED' ? { kind: 'degraded', health: result.health } : null
}

export default function App() {
  const [screen, setScreen] = useState<Screen>({ state: 'idle' })
  const [banner, setBanner] = useState<Status | null>(null)
  // Each submission takes a number. A reply is shown only while its number is
  // the latest, so a slow reply to an older question is ignored.
  const latest = useRef(0)
  const lastQuestion = useRef('')
  const result = useRef<HTMLDivElement>(null)

  // The dependencies are read once on load: what is down is named in a banner
  // above the form, nothing is shown when all is ready.
  useEffect(() => {
    void checkHealth().then((result) => setBanner(bannerOf(result)))
  }, [])

  // Retry on that banner reads them again.
  function checkAgain() {
    void checkHealth().then((result) => setBanner(bannerOf(result)))
  }

  async function ask(value: string) {
    const question = value.trim()
    if (question.length === 0 || question.length > LIMIT) return
    const number = ++latest.current
    lastQuestion.current = question
    setScreen({ state: 'asking' })

    const reply = await postQuestion(question)
    if (number !== latest.current) return
    setScreen(screenOf(reply))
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
      <StatusBanner status={banner} onRetry={checkAgain} />
      <QuestionForm
        asking={asking}
        onSubmit={(question) => {
          void ask(question)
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
        {screen.state === 'answered' && <AnswerView answer={screen.answer} />}
        {screen.state === 'refused' && (
          <RefusalView
            refusal={screen.refusal}
            onRetry={() => {
              void ask(lastQuestion.current)
            }}
          />
        )}
        {screen.state === 'failed' && (
          <StatusBanner status={{ kind: 'failed', failure: screen.failure }} />
        )}
      </div>
    </main>
  )
}
