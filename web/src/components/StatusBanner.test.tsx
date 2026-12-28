import { fireEvent, render, screen, within } from '@testing-library/react'
import type { Degraded, Failure } from '../types'
import { CLOUD_ROWS } from '../testing/page'
import { StatusBanner, type Status } from './StatusBanner'

const TIMEOUT_COPY = 'The model took too long. Try a shorter question.'
const UNKNOWN_COPY = 'Something went wrong. Try again.'
const OLLAMA_COPY = 'Ollama is not running or a model is missing.'
const GRAPH_COPY = 'The memory graph could not be opened.'

const FAILURES: [string, Failure][] = [
  ['a server error', { kind: 'error', code: 'INTERNAL_ERROR', message: 'The server failed.' }],
  ['a network failure', { kind: 'network' }],
  ['a client timeout', { kind: 'timeout' }],
  ['an unreadable reply', { kind: 'unreadable' }],
]

function degraded(overrides: Partial<Degraded> = {}): Degraded {
  return {
    status: 'DEGRADED',
    version: '0.1.0',
    ollama: { state: 'REACHABLE', missingModels: [] },
    graph: { state: 'READY', storageForm: 'file' },
    cloud: { state: 'OFF', model: null, host: null, missing: [] },
    ...overrides,
  }
}

test('while a question is being answered, the banner says so', () => {
  render(<StatusBanner status={{ kind: 'pending' }} />)

  expect(screen.getByText('Searching your history...')).toBeVisible()
})

test('nothing is shown without a status', () => {
  const { container } = render(<StatusBanner status={null} />)

  expect(container).toBeEmptyDOMElement()
})

describe('a failed question', () => {
  test('when Ollama is unreachable, the page\'s line and the server\'s message', () => {
    const message = 'Ollama cannot answer now. Missing models: llama3:8b.'
    render(
      <StatusBanner status={{ kind: 'failed', failure: { kind: 'error', code: 'OLLAMA_UNREACHABLE', message } }} />,
    )

    const alert = screen.getByRole('alert')
    expect(within(alert).getByText(OLLAMA_COPY)).toBeVisible()
    expect(within(alert).getByText(message)).toBeVisible()
  })

  test('when the graph is unavailable, the page\'s line and the server\'s message', () => {
    const message = 'The graph could not answer. The server log says why.'
    render(
      <StatusBanner status={{ kind: 'failed', failure: { kind: 'error', code: 'GRAPH_UNAVAILABLE', message } }} />,
    )

    const alert = screen.getByRole('alert')
    expect(within(alert).getByText(GRAPH_COPY)).toBeVisible()
    expect(within(alert).getByText(message)).toBeVisible()
  })

  test('when the answer timed out, one line and not the server\'s', () => {
    render(
      <StatusBanner
        status={{ kind: 'failed', failure: { kind: 'error', code: 'ANSWER_TIMEOUT', message: 'The question took too long to answer.' } }}
      />,
    )

    expect(screen.getByRole('alert')).toHaveTextContent(TIMEOUT_COPY)
    expect(screen.queryByText('The question took too long to answer.')).not.toBeInTheDocument()
  })

  test.each(['INTERNAL_ERROR', 'NOT_FOUND', 'VALIDATION_ERROR', 'A_CODE_THE_PAGE_DOES_NOT_KNOW'])(
    'any other code, %s, gets the one line and not the server\'s message',
    (code) => {
      render(
        <StatusBanner status={{ kind: 'failed', failure: { kind: 'error', code, message: 'The server failed.' } }} />,
      )

      const alert = screen.getByRole('alert')
      expect(alert).toHaveTextContent(UNKNOWN_COPY)
      expect(alert).not.toHaveTextContent('The server failed.')
    },
  )

  test('a network failure says the backend cannot be reached, naming the command', () => {
    render(<StatusBanner status={{ kind: 'failed', failure: { kind: 'network' } }} />)

    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Cannot reach the backend. Is just serve running?')
    expect(within(alert).getByText('just serve').tagName).toBe('CODE')
  })

  test('an unreadable reply gets the one line', () => {
    render(<StatusBanner status={{ kind: 'failed', failure: { kind: 'unreadable' } }} />)

    expect(screen.getByRole('alert')).toHaveTextContent(UNKNOWN_COPY)
  })

  test('a reply that never came within the client\'s limit reads as a timeout', () => {
    render(<StatusBanner status={{ kind: 'failed', failure: { kind: 'timeout' } }} />)

    expect(screen.getByRole('alert')).toHaveTextContent(TIMEOUT_COPY)
  })

  test.each(FAILURES)('%s is announced as an alert', (_case, failure) => {
    render(<StatusBanner status={{ kind: 'failed', failure }} />)

    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  test('a server message holding HTML is shown as its text and makes no element', () => {
    render(
      <StatusBanner
        status={{ kind: 'failed', failure: { kind: 'error', code: 'OLLAMA_UNREACHABLE', message: '<script>alert(1)</script>' } }}
      />,
    )

    expect(screen.getByText('<script>alert(1)</script>')).toBeVisible()
    expect(document.querySelector('script')).toBeNull()
  })

  // The banner of a health check that failed carries the same Retry button
  // the page gives the banner of a dependency that is down.
  test('a failed status offers Retry only when the page hands it over', () => {
    const onRetry = vi.fn()
    const status: Status = { kind: 'failed', failure: { kind: 'network' } }
    const { unmount } = render(<StatusBanner status={status} onRetry={onRetry} />)
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(onRetry).toHaveBeenCalledExactlyOnceWith()
    unmount()

    render(<StatusBanner status={status} />)

    expect(screen.getByRole('alert')).toHaveTextContent('Cannot reach the backend. Is just serve running?')
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

// The server's message for a cloud code is never shown, whatever it holds.
const CLOUD_MESSAGE = 'MARKER-the-server-s-message-for-a-cloud-code-9f3b'

describe('a question that failed on the cloud', () => {
  test.each(CLOUD_ROWS)('%s shows its own line, and not the server\'s message', (code, line) => {
    render(
      <StatusBanner status={{ kind: 'failed', failure: { kind: 'error', code, message: CLOUD_MESSAGE } }} />,
    )

    const alert = screen.getByRole('alert')
    expect(within(alert).getByText(line)).toBeVisible()
    expect(alert).not.toHaveTextContent(CLOUD_MESSAGE)
    expect(screen.queryByText(CLOUD_MESSAGE)).not.toBeInTheDocument()
  })

  test.each(CLOUD_ROWS)('%s has no Retry button', (code) => {
    render(
      <StatusBanner status={{ kind: 'failed', failure: { kind: 'error', code, message: CLOUD_MESSAGE } }} />,
    )

    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('a dependency that is down on load', () => {
  test('Ollama out of reach is named, with a way to retry that the page hears once', () => {
    const onRetry = vi.fn()
    render(
      <StatusBanner
        status={{ kind: 'degraded', health: degraded({ ollama: { state: 'UNREACHABLE', missingModels: [] } }) }}
        onRetry={onRetry}
      />,
    )

    const banner = screen.getByRole('status')
    expect(banner).toHaveTextContent(OLLAMA_COPY)
    fireEvent.click(within(banner).getByRole('button', { name: 'Retry' }))

    expect(onRetry).toHaveBeenCalledExactlyOnceWith()
  })

  test('a missing model is named', () => {
    render(
      <StatusBanner
        status={{ kind: 'degraded', health: degraded({ ollama: { state: 'MISSING_MODELS', missingModels: ['llama3:8b', 'nomic-embed-text'] } }) }}
        onRetry={vi.fn()}
      />,
    )

    const banner = screen.getByRole('status')
    expect(banner).toHaveTextContent(OLLAMA_COPY)
    expect(within(banner).getByText('Missing: llama3:8b, nomic-embed-text.')).toBeVisible()
  })

  test('a graph that did not open is named', () => {
    render(
      <StatusBanner
        status={{ kind: 'degraded', health: degraded({ graph: { state: 'UNAVAILABLE', storageForm: null } }) }}
        onRetry={vi.fn()}
      />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(GRAPH_COPY)
  })

  test('both down at once are both named', () => {
    render(
      <StatusBanner
        status={{
          kind: 'degraded',
          health: degraded({
            ollama: { state: 'UNREACHABLE', missingModels: [] },
            graph: { state: 'UNAVAILABLE', storageForm: null },
          }),
        }}
        onRetry={vi.fn()}
      />,
    )

    const banner = screen.getByRole('status')
    expect(within(banner).getByText(OLLAMA_COPY)).toBeVisible()
    expect(within(banner).getByText(GRAPH_COPY)).toBeVisible()
  })

  test('a model name holding HTML is shown as its text and makes no element', () => {
    render(
      <StatusBanner
        status={{ kind: 'degraded', health: degraded({ ollama: { state: 'MISSING_MODELS', missingModels: ['<img src=x onerror=alert(1)>'] } }) }}
        onRetry={vi.fn()}
      />,
    )

    expect(screen.getByText('Missing: <img src=x onerror=alert(1)>.')).toBeVisible()
    expect(document.querySelector('img')).toBeNull()
  })

  test('no Retry button when the page gives nothing to retry with', () => {
    render(
      <StatusBanner status={{ kind: 'degraded', health: degraded({ ollama: { state: 'UNREACHABLE', missingModels: [] } }) }} />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(OLLAMA_COPY)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})
