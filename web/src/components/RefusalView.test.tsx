import { fireEvent, render, screen } from '@testing-library/react'
import type { RefusalReason } from '../types'
import { RefusalView } from './RefusalView'

// The server's own texts, written in its ask module and never by the model.
const REFUSALS: [RefusalReason, string][] = [
  ['NOTHING_RETRIEVED', 'Nothing in your history matches this question.'],
  ['NOT_IN_HISTORY', 'Your history does not contain an answer to this.'],
  [
    'INVALID_MODEL_OUTPUT',
    'No reply from the model could be checked against your messages, so no answer is shown.',
  ],
]

function refusal(reason: RefusalReason) {
  const text = REFUSALS.find(([name]) => name === reason)?.[1]
  if (text === undefined) throw new Error(`no text for ${reason}`)
  return { reason, text }
}

test.each(REFUSALS)('a refusal for %s shows the server\'s text', (reason, text) => {
  render(<RefusalView refusal={refusal(reason)} />)

  expect(screen.getByText(text)).toBeVisible()
})

test.each(['NOTHING_RETRIEVED', 'NOT_IN_HISTORY'] as const)(
  'a refusal for %s offers no way to try again, since the answer would be the same',
  (reason) => {
    render(<RefusalView refusal={refusal(reason)} onRetry={vi.fn()} />)

    expect(screen.getByText(refusal(reason).text)).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  },
)

test('a refusal for invalid model output offers to try again, and the page hears it once', () => {
  const onRetry = vi.fn()
  render(<RefusalView refusal={refusal('INVALID_MODEL_OUTPUT')} onRetry={onRetry} />)

  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))

  expect(onRetry).toHaveBeenCalledExactlyOnceWith()
})

test('no Try again button when the page gives nothing to retry with', () => {
  render(<RefusalView refusal={refusal('INVALID_MODEL_OUTPUT')} />)

  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(screen.getByText(REFUSALS[2][1])).toBeVisible()
})

// The server writes these texts, and the page shows them as text anyway, as
// it does everything that arrives.
test('a refusal text holding HTML is shown as its text and makes no element', () => {
  render(<RefusalView refusal={{ reason: 'NOT_IN_HISTORY', text: '<img src=x onerror=alert(1)>' }} />)

  expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeVisible()
  expect(document.querySelector('img')).toBeNull()
})
