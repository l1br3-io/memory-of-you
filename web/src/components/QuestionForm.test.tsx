import { fireEvent, render, screen } from '@testing-library/react'
import type { ReadyCloud } from '../types'
import { QuestionForm } from './QuestionForm'

const LABEL = 'Your question'
const MESSAGE = 'Enter a question of 1 to 500 characters.'
const CLOUD: ReadyCloud = { model: 'cloud-model', host: 'cloud.example' }
const CLOUD_LABEL = 'Answer with the cloud model (cloud-model at cloud.example)'
const CLOUD_LINE =
  'The question and the matching messages go to that address. Leave it unchecked and nothing leaves this machine.'

function setup(asking = false, cloud: ReadyCloud | null = null) {
  const onSubmit = vi.fn()
  const rendered = render(<QuestionForm asking={asking} cloud={cloud} onSubmit={onSubmit} />)
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  if (!field.form) throw new Error('the field is not inside a form')
  return {
    onSubmit,
    field,
    form: field.form,
    button: screen.getByRole<HTMLButtonElement>('button', { name: 'Ask' }),
    ...rendered,
  }
}

function box(): HTMLInputElement | null {
  return screen.queryByRole<HTMLInputElement>('checkbox', { name: CLOUD_LABEL })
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

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('When did Anna move to Lisbon?', false)
})

test('a question of exactly 500 characters is sent', () => {
  const { onSubmit, field, button } = setup()
  const question = 'x'.repeat(500)

  fireEvent.change(field, { target: { value: question } })
  fireEvent.click(button)

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith(question, false)
})

// A browser submits a form with a submit button when Enter is pressed in one
// of its fields. jsdom does not, so this sends the submit event itself.
test('a submit event, which is what Enter in the field produces, sends the question once', () => {
  const { onSubmit, field, form } = setup()

  fireEvent.change(field, { target: { value: 'When did Anna move to Lisbon?' } })
  fireEvent.submit(form)

  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('When did Anna move to Lisbon?', false)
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

// ---- The cloud's box ----

test('there is no box while no cloud is ready', () => {
  setup()

  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
})

test('with a ready cloud the box is there, unchecked, named as the cloud is, and its line is tied to it', () => {
  setup(false, CLOUD)

  const tick = box()
  if (tick === null) throw new Error('the box is not on the page')
  expect(tick).toHaveAttribute('type', 'checkbox')
  expect(tick).not.toBeChecked()
  expect(tick.labels).toHaveLength(1)
  expect(tick.labels?.[0]).toHaveTextContent(CLOUD_LABEL)
  expect(tick).toBeEnabled()
  const describedBy = tick.getAttribute('aria-describedby')
  expect(describedBy).not.toBeNull()
  expect(document.getElementById(describedBy ?? '')).toHaveTextContent(CLOUD_LINE)
})

test('the box ticked, the question is sent with the tick; unticked, without it', () => {
  const { onSubmit, field, button } = setup(false, CLOUD)
  fireEvent.change(field, { target: { value: 'When did Anna move to Lisbon?' } })
  const tick = box()
  if (tick === null) throw new Error('the box is not on the page')

  fireEvent.click(tick)
  expect(tick).toBeChecked()
  fireEvent.click(button)
  expect(onSubmit).toHaveBeenLastCalledWith('When did Anna move to Lisbon?', true)

  fireEvent.click(tick)
  expect(tick).not.toBeChecked()
  fireEvent.click(button)
  expect(onSubmit).toHaveBeenLastCalledWith('When did Anna move to Lisbon?', false)
})

test('the box cannot be changed while the page waits for an answer', () => {
  const { onSubmit, form } = setup(true, CLOUD)
  const tick = box()
  if (tick === null) throw new Error('the box is not on the page')

  expect(tick).toBeDisabled()
  fireEvent.submit(form)

  expect(tick).not.toBeChecked()
  expect(onSubmit).not.toHaveBeenCalled()
})

test('a box taken away, by a later read of health, sends no tick', () => {
  const { onSubmit, field, button, rerender } = setup(false, CLOUD)
  fireEvent.change(field, { target: { value: 'When did Anna move to Lisbon?' } })
  const tick = box()
  if (tick === null) throw new Error('the box is not on the page')
  fireEvent.click(tick)

  rerender(<QuestionForm asking={false} cloud={null} onSubmit={onSubmit} />)

  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  fireEvent.click(button)
  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('When did Anna move to Lisbon?', false)

  // Back again, the box is as at a load: unchecked.
  rerender(<QuestionForm asking={false} cloud={CLOUD} onSubmit={onSubmit} />)
  const back = box()
  if (back === null) throw new Error('the box is not back on the page')
  expect(back).not.toBeChecked()
})
