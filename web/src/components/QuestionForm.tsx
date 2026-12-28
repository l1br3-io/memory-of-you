import { useId, useState, type ChangeEvent, type FormEvent } from 'react'
import type { ReadyCloud } from '../types'

// The server takes 1 to 500 characters, measured after trimming. The field
// refuses a longer question as it is typed; the check in submit() stands
// behind that for a value that arrives another way.
const LIMIT = 500
const INVALID_MESSAGE = 'Enter a question of 1 to 500 characters.'
// The cloud's box: what it is called, and the one line under it.
const CLOUD_LINE =
  'The question and the matching messages go to that address. Leave it unchecked and nothing leaves this machine.'

function cloudLabel(cloud: ReadyCloud): string {
  return `Answer with the cloud model (${cloud.model} at ${cloud.host})`
}

interface QuestionFormProps {
  // True while the page waits for an answer. The field, the box and the
  // button are disabled then.
  asking: boolean
  // The cloud as health last said it ready, naming the model and the host a
  // ticked question goes to. Null when it is not ready, and then there is
  // no box.
  cloud: ReadyCloud | null
  // Called with the trimmed question, never with one outside 1 to LIMIT
  // characters, and with whether the box was ticked. The tick goes when
  // the box goes, so there is never a tick without the box on the page.
  onSubmit: (question: string, useCloud: boolean) => void
}

export function QuestionForm({ asking, cloud, onSubmit }: QuestionFormProps) {
  const [question, setQuestion] = useState('')
  const [invalid, setInvalid] = useState(false)
  // The owner's tick, for this page and for as long as it is open: it starts
  // unchecked at every load, and it is stored nowhere.
  const [ticked, setTicked] = useState(false)
  const id = useId()
  const messageId = `${id}-message`
  const boxId = `${id}-cloud`
  const lineId = `${id}-cloud-line`

  // The box gone, its tick goes with it: none is kept for a cloud that is
  // not on the page.
  if (cloud === null && ticked) setTicked(false)

  function change(event: ChangeEvent<HTMLInputElement>) {
    setQuestion(event.target.value)
    setInvalid(false)
  }

  function tick(event: ChangeEvent<HTMLInputElement>) {
    setTicked(event.target.checked)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = question.trim()
    if (trimmed.length === 0 || trimmed.length > LIMIT) {
      setInvalid(true)
      return
    }
    onSubmit(trimmed, ticked)
  }

  return (
    <form className="question-form" onSubmit={submit}>
      <label htmlFor={id}>Your question</label>
      <input
        id={id}
        type="text"
        value={question}
        onChange={change}
        maxLength={LIMIT}
        disabled={asking}
        aria-invalid={invalid || undefined}
        aria-describedby={invalid ? messageId : undefined}
      />
      {invalid && (
        <p id={messageId} className="field-message" role="alert">
          {INVALID_MESSAGE}
        </p>
      )}
      <button type="submit" disabled={asking}>
        Ask
      </button>
      {cloud !== null && (
        <div className="cloud-box">
          <input id={boxId} type="checkbox" checked={ticked} onChange={tick} disabled={asking} aria-describedby={lineId} />
          <label htmlFor={boxId}>{cloudLabel(cloud)}</label>
          <p id={lineId} className="cloud-box-line">
            {CLOUD_LINE}
          </p>
        </div>
      )}
    </form>
  )
}
