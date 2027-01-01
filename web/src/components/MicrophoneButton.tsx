import type { DictationState } from '../speech/dictation'

// The microphone button: one press starts a dictation, the second stops it
// or cancels it, and its name says what the next press would do. While a
// transcription runs, and while the page asks, it takes no press.
interface MicrophoneButtonProps {
  state: DictationState
  asking: boolean
  onToggle: () => void
}

// The name of the next press: nothing is named while a transcription runs,
// for no press can be taken then.
function nameOf(state: DictationState): string {
  switch (state) {
    case 'starting':
      return 'Cancel'
    case 'recording':
      return 'Stop dictating'
    default:
      return 'Dictate'
  }
}

export function MicrophoneButton({ state, asking, onToggle }: MicrophoneButtonProps) {
  return (
    <button
      type="button"
      className="microphone-button"
      onClick={() => onToggle()}
      disabled={asking || state === 'transcribing'}
      aria-label={nameOf(state)}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm6-3a6 6 0 0 1-12 0H4a8 8 0 0 0 7 7.94V22h2v-2.06A8 8 0 0 0 20 12h-2Z" />
      </svg>
    </button>
  )
}
