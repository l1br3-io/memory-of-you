import { useId } from 'react'
import { useReadAloud } from '../tts/useReadAloud'
import type { AnswerBody, Citation, ModelInfo } from '../types'
import { ReadAloudButton } from './ReadAloudButton'

// The server already cuts an excerpt here, and counts code points as Python
// does. The page cuts the same way, so an excerpt rich in emoji is not cut
// twice as short, and no pair of surrogates is split.
const EXCERPT_LIMIT = 200
// Telegram's entries are as they always were; another source's name their source.
const TELEGRAM = 'telegram'
const DATE_FORMAT: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'long', year: 'numeric' }

interface AnswerViewProps {
  // The answer of an answered reply: its text and the messages it rests on.
  answer: AnswerBody
  // The model that gave it, as the reply names it.
  model: ModelInfo
  // The cloud's host as the page knew it when the question was asked, shown
  // by an answer the reply says the cloud gave. Null when none is known.
  host: string | null
  // Whether the reading's files are there, as the last read of health said.
  // False hides the button.
  ttsReady: boolean
  // A reply of UNAUTHORIZED to a reading has shown the token worth nothing,
  // and the page is to lock.
  onUnauthorized: () => void
}

function cut(excerpt: string): string {
  const points = Array.from(excerpt)
  return points.length > EXCERPT_LIMIT ? points.slice(0, EXCERPT_LIMIT).join('') : excerpt
}

// The server sends a time in UTC. The owner reads the day a message was sent
// where they were, so the date is the viewer's own.
function date(sentAt: string | null): string | undefined {
  if (sentAt === null) return undefined
  const parsed = new Date(sentAt)
  return Number.isNaN(parsed.getTime()) ? sentAt : parsed.toLocaleDateString('en-GB', DATE_FORMAT)
}

function isText(part: string | undefined): part is string {
  return part !== undefined
}

// The last line of an answer: who gave it and, for the cloud, where it came
// from.
function answeredBy(model: ModelInfo, host: string | null): string {
  if (model.kind === 'local') return `Answered by ${model.name} on this machine.`
  const where = host === null ? '' : ` at ${host}`
  return `Answered by the cloud model ${model.name}${where}.`
}

function Source({ citation }: { citation: Citation }) {
  const chat = citation.chatName || `chat ${citation.chatId}`
  const sender = citation.sender === 'me' ? 'you' : citation.sender
  // The label is text the server sent; it is rendered as text, as every field is.
  const label = citation.source === TELEGRAM ? undefined : citation.sourceLabel
  const meta = [label, chat, sender, date(citation.sentAt)].filter(isText).join(' · ')

  return (
    <li className="source">
      <p className="source-meta">{meta}</p>
      <p className="source-excerpt">{cut(citation.excerpt)}</p>
    </li>
  )
}

export function AnswerView({ answer, model, host, ttsReady, onUnauthorized }: AnswerViewProps) {
  const headingId = useId()
  // The reading is the view's: it holds the hook, and a press reads the
  // text as it is shown here, the citations staying on the screen.
  const readAloud = useReadAloud({ onUnauthorized })

  return (
    <div className="answer">
      <p className="answer-text">{answer.text}</p>
      {ttsReady && (
        <ReadAloudButton
          state={readAloud.state}
          problem={readAloud.problem}
          onToggle={() => readAloud.toggle(answer.text)}
        />
      )}
      {answer.citations.length > 0 && (
        <section className="sources">
          <h2 id={headingId}>Sources</h2>
          <ol className="source-list" aria-labelledby={headingId}>
            {answer.citations.map((citation, index) => (
              <Source key={`${citation.chatId}:${citation.messageId}:${index}`} citation={citation} />
            ))}
          </ol>
        </section>
      )}
      <p className="answer-by">{answeredBy(model, host)}</p>
    </div>
  )
}
