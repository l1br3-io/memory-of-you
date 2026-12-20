import { useId, useState, type ChangeEvent, type FormEvent } from 'react'

// The server takes 1 to 500 characters, measured after trimming. The field
// refuses a longer question as it is typed; the check in submit() stands
// behind that for a value that arrives another way.
const LIMIT = 500
const INVALID_MESSAGE = 'Enter a question of 1 to 500 characters.'

interface QuestionFormProps {
  // True while the page waits for an answer. The field and the button are
  // disabled then.
  asking: boolean
  // Called with the trimmed question, never with one outside 1 to LIMIT
  // characters.
  onSubmit: (question: string) => void
}

export function QuestionForm({ asking, onSubmit }: QuestionFormProps) {
  const [question, setQuestion] = useState('')
  const [invalid, setInvalid] = useState(false)
  const id = useId()
  const messageId = `${id}-message`

  function change(event: ChangeEvent<HTMLInputElement>) {
    setQuestion(event.target.value)
    setInvalid(false)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = question.trim()
    if (trimmed.length === 0 || trimmed.length > LIMIT) {
      setInvalid(true)
      return
    }
    onSubmit(trimmed)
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
    </form>
  )
}
