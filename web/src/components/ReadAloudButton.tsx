import { useId } from 'react'
import type { ReadAloudState } from '../tts/useReadAloud'

interface ReadAloudButtonProps {
  // idle says what a press does; loading and playing say how it stops.
  state: ReadAloudState
  // Said in words beside the button, tied to it, until the next press.
  problem: string | null
  onToggle: () => void
}

// The reading aloud's own press: one button, an icon of its own, and a
// name that says what a press does in the state the hook holds.
export function ReadAloudButton({ state, problem, onToggle }: ReadAloudButtonProps) {
  const problemId = useId()
  const label = state === 'idle' ? 'Read aloud' : 'Stop'

  return (
    <div className="read-aloud">
      <button
        type="button"
        className="read-aloud-button"
        onClick={onToggle}
        aria-describedby={problem === null ? undefined : problemId}
      >
        {/* A speaking voice, of the page's own strokes and no icon library. */}
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
          <path
            d="M8 1.5 4.5 5H2v6h2.5L8 14.5ZM10.5 5.5a3.5 3.5 0 0 1 0 5M12.5 3.5a6 6 0 0 1 0 9"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        </svg>
        {label}
      </button>
      {problem !== null && (
        <p role="alert" id={problemId} className="read-aloud-problem">
          {problem}
        </p>
      )}
    </div>
  )
}
