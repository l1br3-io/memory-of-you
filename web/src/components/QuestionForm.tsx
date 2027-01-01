import { useEffect, useId, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import type { ReadyCloud } from '../types'
import { captureMicrophone } from '../speech/capture'
import { useDictation, type Capture } from '../speech/dictation'
import { MicrophoneButton } from './MicrophoneButton'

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
  // True while health last said speech is READY: the microphone is in the
  // form only then. Any other state, a failed read and an older reply
  // without speech leave it out.
  speechReady: boolean
  // Called with the trimmed question, never with one outside 1 to LIMIT
  // characters, and with whether the box was ticked. The tick goes when
  // the box goes, so there is never a tick without the box on the page.
  onSubmit: (question: string, useCloud: boolean) => void
  // The capture the dictation uses: the browser's own, or a fake of the
  // tests.
  capture?: Capture
}

export function QuestionForm({
  asking,
  cloud,
  speechReady,
  onSubmit,
  capture = captureMicrophone,
}: QuestionFormProps) {
  const [question, setQuestion] = useState('')
  const [invalid, setInvalid] = useState(false)
  // The owner's tick, for this page and for as long as it is open: it starts
  // unchecked at every load, and it is stored nowhere.
  const [ticked, setTicked] = useState(false)
  const dictation = useDictation({ capture })
  // The problem of a dictation, said in words under the field. It goes at
  // the next press, which the hook does, and at the next change, which is
  // here.
  const [problem, setProblem] = useState<string | null>(null)
  const id = useId()
  const field = useRef<HTMLInputElement>(null)
  const messageId = `${id}-message`
  const problemId = `${id}-problem`
  const boxId = `${id}-cloud`
  const lineId = `${id}-cloud-line`

  useEffect(() => {
    setProblem(dictation.problem)
  }, [dictation.problem])

  // The draft lands in the field as a typed one would, and the cursor with
  // it. Nothing is asked: the owner reads it and presses Ask.
  useEffect(() => {
    if (dictation.text !== null) {
      setQuestion(dictation.text)
      field.current?.focus()
    }
  }, [dictation.text])

  // The box gone, its tick goes with it: none is kept for a cloud that is
  // not on the page.
  if (cloud === null && ticked) setTicked(false)

  function change(event: ChangeEvent<HTMLInputElement>) {
    setQuestion(event.target.value)
    setInvalid(false)
    setProblem(null)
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

  // From the press of the microphone to the text landing, the form takes no
  // question and no typing, as it takes none while the page asks.
  const dictating = dictation.state !== 'idle'
  const busy = asking || dictating
  const describedBy =
    [invalid ? messageId : '', problem !== null ? problemId : ''].filter(Boolean).join(' ') ||
    undefined

  return (
    <form className="question-form" onSubmit={submit}>
      <label htmlFor={id}>Your question</label>
      <input
        id={id}
        ref={field}
        type="text"
        value={question}
        onChange={change}
        maxLength={LIMIT}
        disabled={busy}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
      />
      {invalid && (
        <p id={messageId} className="field-message" role="alert">
          {INVALID_MESSAGE}
        </p>
      )}
      {problem !== null && (
        <p id={problemId} className="field-message" role="alert">
          {problem}
        </p>
      )}
      <div className="question-actions">
        <button type="submit" disabled={busy}>
          Ask
        </button>
        {speechReady && (
          <MicrophoneButton state={dictation.state} asking={asking} onToggle={dictation.toggle} />
        )}
      </div>
      {cloud !== null && (
        <div className="cloud-box">
          <input
            id={boxId}
            type="checkbox"
            checked={ticked}
            onChange={tick}
            disabled={asking}
            aria-describedby={lineId}
          />
          <label htmlFor={boxId}>{cloudLabel(cloud)}</label>
          <p id={lineId} className="cloud-box-line">
            {CLOUD_LINE}
          </p>
        </div>
      )}
    </form>
  )
}
