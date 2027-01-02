// The button by its names and its problem: what a press is called in each
// state, the sentence beside it tied to it, and the press handed up. What a
// press then does is the hook's business, on fakes of its own.

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'

import { ReadAloudButton } from './ReadAloudButton'

function aButton(state: 'idle' | 'loading' | 'playing', problem: string | null = null) {
  const onToggle = vi.fn()
  const view = render(
    <ReadAloudButton state={state} problem={problem} onToggle={onToggle} />,
  )
  return { onToggle, view }
}

describe('ReadAloudButton', () => {
  test('idle, it is a button that says what a press does: Read aloud', () => {
    aButton('idle')

    const button = screen.getByRole('button', { name: 'Read aloud' })
    expect(button).toHaveAttribute('type', 'button')
    expect(button.querySelector('svg')).not.toBeNull()
  })

  test.each(['loading', 'playing'] as const)(
    'while %s, the same button says Stop',
    (state) => {
      aButton(state)

      expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
    },
  )

  test('a press is handed up', () => {
    const { onToggle } = aButton('idle')

    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }))

    expect(onToggle).toHaveBeenCalledTimes(1)
  })

  test('a problem is said in words beside the button, as an alert tied to it', () => {
    aButton('idle', 'The browser did not let the page play. Press again.')

    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('The browser did not let the page play. Press again.')
    const button = screen.getByRole('button', { name: 'Read aloud' })
    expect(button).toHaveAttribute(
      'aria-describedby',
      expect.stringContaining(alert.id),
    )
  })

  test('no problem, no alert, and nothing tied to the button', () => {
    aButton('idle')

    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('button', { name: 'Read aloud' })).not.toHaveAttribute(
      'aria-describedby',
    )
  })
})
