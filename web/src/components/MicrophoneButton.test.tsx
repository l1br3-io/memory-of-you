// The microphone button: its name says what a press does, and it is
// disabled while a transcription runs and while the page asks.

import { fireEvent, render, screen } from '@testing-library/react'

import { MicrophoneButton } from './MicrophoneButton'

test('the name says what a press does: Dictate while idle, Cancel while the prompt is open, Stop dictating while recording', () => {
  const onToggle = vi.fn()
  const { rerender } = render(<MicrophoneButton state="idle" asking={false} onToggle={onToggle} />)

  expect(screen.getByRole('button', { name: 'Dictate' })).toBeEnabled()

  rerender(<MicrophoneButton state="starting" asking={false} onToggle={onToggle} />)
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()

  rerender(<MicrophoneButton state="recording" asking={false} onToggle={onToggle} />)
  expect(screen.getByRole('button', { name: 'Stop dictating' })).toBeEnabled()
})

test('while the dictation is transcribing the button is disabled and named as at rest', () => {
  render(<MicrophoneButton state="transcribing" asking={false} onToggle={vi.fn()} />)

  expect(screen.getByRole('button', { name: 'Dictate' })).toBeDisabled()
})

test('the button is disabled while transcribing and while the page asks', () => {
  const { rerender } = render(<MicrophoneButton state="transcribing" asking={false} onToggle={vi.fn()} />)

  expect(screen.getByRole('button')).toBeDisabled()

  rerender(<MicrophoneButton state="idle" asking={true} onToggle={vi.fn()} />)
  expect(screen.getByRole('button')).toBeDisabled()

  rerender(<MicrophoneButton state="idle" asking={false} onToggle={vi.fn()} />)
  expect(screen.getByRole('button')).toBeEnabled()
})

test('a press is handed to the hook, and the icon says nothing on its own', () => {
  const onToggle = vi.fn()
  render(<MicrophoneButton state="idle" asking={false} onToggle={onToggle} />)

  const button = screen.getByRole('button', { name: 'Dictate' })
  fireEvent.click(button)

  expect(onToggle).toHaveBeenCalledExactlyOnceWith()
  expect(button.querySelector('svg')).not.toBeNull()
  expect(button.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
})
