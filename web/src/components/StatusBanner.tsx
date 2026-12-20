import type { Degraded, Failure } from '../types'

// What the banner shows: that a question is being answered, that one failed,
// or that a dependency the answers need is down.
export type Status =
  | { kind: 'pending' }
  | { kind: 'failed'; failure: Failure }
  | { kind: 'degraded'; health: Degraded }

interface StatusBannerProps {
  // Nothing is shown without one.
  status: Status | null
  // Called by the Retry button of a banner that can be retried: a dependency
  // that is down, or a health check that failed. There is no button without
  // it, and none on a failed question.
  onRetry?: () => void
}

// The copy of the spec's table. A code the page does not know gets the last
// line, as does a reply the page cannot read.
const PENDING_COPY = 'Searching your history...'
const TIMEOUT_COPY = 'The model took too long. Try a shorter question.'
const UNKNOWN_COPY = 'Something went wrong. Try again.'
const OLLAMA_COPY = 'Ollama is not running or a model is missing.'
const GRAPH_COPY = 'The memory graph could not be opened.'

function RetryButton({ onRetry }: { onRetry: () => void }) {
  return (
    <button type="button" className="button-secondary" onClick={() => onRetry()}>
      Retry
    </button>
  )
}

// The page's line, and the server's message where the table puts one beside
// it.
function copyOf(error: { code: string; message: string }): { line: string; detail: string | null } {
  switch (error.code) {
    case 'OLLAMA_UNREACHABLE':
      return { line: OLLAMA_COPY, detail: error.message }
    case 'GRAPH_UNAVAILABLE':
      return { line: GRAPH_COPY, detail: error.message }
    case 'ANSWER_TIMEOUT':
      return { line: TIMEOUT_COPY, detail: null }
    default:
      return { line: UNKNOWN_COPY, detail: null }
  }
}

// Each dependency that is not ready, by name.
function linesOf(health: Degraded): string[] {
  const lines: string[] = []
  if (health.ollama.state !== 'REACHABLE') {
    lines.push(OLLAMA_COPY)
    if (health.ollama.missingModels.length > 0) {
      lines.push(`Missing: ${health.ollama.missingModels.join(', ')}.`)
    }
  }
  if (health.graph.state !== 'READY') {
    lines.push(GRAPH_COPY)
  }
  return lines
}

function FailureBanner({ failure, onRetry }: { failure: Failure; onRetry?: () => void }) {
  if (failure.kind === 'network') {
    return (
      <div className="status-banner status-error" role="alert">
        <p>
          Cannot reach the backend. Is <code>just serve</code> running?
        </p>
        {onRetry !== undefined && <RetryButton onRetry={onRetry} />}
      </div>
    )
  }

  const { line, detail } =
    failure.kind === 'error'
      ? copyOf(failure)
      : { line: failure.kind === 'timeout' ? TIMEOUT_COPY : UNKNOWN_COPY, detail: null }

  return (
    <div className="status-banner status-error" role="alert">
      <p>{line}</p>
      {detail !== null && <p className="status-detail">{detail}</p>}
      {onRetry !== undefined && <RetryButton onRetry={onRetry} />}
    </div>
  )
}

export function StatusBanner({ status, onRetry }: StatusBannerProps) {
  if (status === null) return null

  if (status.kind === 'pending') {
    return <p className="status-banner status-pending">{PENDING_COPY}</p>
  }

  if (status.kind === 'degraded') {
    const lines = linesOf(status.health)
    if (lines.length === 0) return null
    return (
      <div className="status-banner status-degraded" role="status">
        {lines.map((line) => (
          <p key={line}>{line}</p>
        ))}
        {onRetry !== undefined && <RetryButton onRetry={onRetry} />}
      </div>
    )
  }

  return <FailureBanner failure={status.failure} onRetry={onRetry} />
}
