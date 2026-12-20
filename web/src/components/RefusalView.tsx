import type { Refusal } from '../types'

interface RefusalViewProps {
  // The refusal of a refused reply. Its text is the server's own, and is
  // shown as text like everything else that arrives.
  refusal: Refusal
  // Asks the same question again. Only a refusal for the model's output can
  // be retried with a different result: the other two would come back the
  // same.
  onRetry?: () => void
}

export function RefusalView({ refusal, onRetry }: RefusalViewProps) {
  const retry = refusal.reason === 'INVALID_MODEL_OUTPUT' ? onRetry : undefined

  return (
    <div className="refusal">
      <p className="refusal-text">{refusal.text}</p>
      {retry !== undefined && (
        <button type="button" className="button-secondary" onClick={() => retry()}>
          Try again
        </button>
      )}
    </div>
  )
}
