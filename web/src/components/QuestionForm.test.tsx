import { fireEvent, render, screen } from '@testing-library/react'
import { QuestionForm } from './QuestionForm'

const LABEL = 'Your question'
const MESSAGE = 'Enter a question of 1 to 500 characters.'

function setup(asking = false) {
  const onSubmit = vi.fn()
  render(<QuestionForm asking={asking} onSubmit={onSubmit} />)
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  if (!field.form) throw new Error('the field is not inside a form')
  return {
    onSubmit,
    field,
    form: field.form,
    button: screen.getByRole<HTMLButtonElement>('button', { name: 'Ask' }),
  }
}

test('the field is named by its own label', () => {
  const { field } = setup()

  expect(field.labels).toHaveLength(1)
  expect(field.labels?.[0]).toHaveTextContent(LABEL)
})

test('the field refuses more than 500 characters', () => {
  const { field } = setup()

  expect(field).toHaveAttribute('maxlength', '500')
})

test('the Ask button sends the question, trimmed, once', () => {
  const { onSubmit, field, button } = setup()

  fireEvent.change(field, { target: { value: '  When did Anna move to Lisbon?  ' } })
  fireEvent.click(button)

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('When did Anna move to Lisbon?')
})

test('a question of exactly 500 characters is sent', () => {
  const { onSubmit, field, button } = setup()
  const question = 'x'.repeat(500)

  fireEvent.change(field, { target: { value: question } })
  fireEvent.click(button)

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith(question)
})

// A browser submits a form with a submit button when Enter is pressed in one
// of its fields. jsdom does not, so this sends the submit event itself.
test('a submit event, which is what Enter in the field produces, sends the question once', () => {
  const { onSubmit, field, form } = setup()

  fireEvent.change(field, { target: { value: 'When did Anna move to Lisbon?' } })
  fireEvent.submit(form)

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('When did Anna move to Lisbon?')
})

test.each([
  ['is empty', ''],
  ['is blank', '   '],
  ['has 501 characters', 'x'.repeat(501)],
])('a question that %s shows the length message and sends nothing', (_case, value) => {
  const { onSubmit, field, button } = setup()

  fireEvent.change(field, { target: { value } })
  fireEvent.click(button)

  expect(screen.getByRole('alert')).toHaveTextContent(MESSAGE)
  expect(onSubmit).not.toHaveBeenCalled()
})

test('the length message is tied to the field it is about', () => {
  const { field, button } = setup()

  fireEvent.click(button)

  expect(field).toHaveAttribute('aria-invalid', 'true')
  const describedBy = field.getAttribute('aria-describedby')
  expect(describedBy).not.toBeNull()
  expect(document.getElementById(describedBy ?? '')).toHaveTextContent(MESSAGE)
})

test('the length message goes once the question is corrected', () => {
  const { field, button } = setup()
  fireEvent.click(button)

  fireEvent.change(field, { target: { value: 'When did Anna move to Lisbon?' } })

  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(field).not.toHaveAttribute('aria-invalid')
})

test('nothing can be typed or asked while the page waits for an answer', () => {
  const { onSubmit, field, button, form } = setup(true)

  expect(field).toBeDisabled()
  expect(button).toBeDisabled()
  fireEvent.submit(form)

  expect(onSubmit).not.toHaveBeenCalled()
})
