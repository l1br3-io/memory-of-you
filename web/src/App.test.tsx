import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

const HEADING = 'Memory of you'
const LEDE = 'Ask a question about your past, answered from your Telegram history.'
const LABEL = 'Your question'
const PENDING = 'Searching your history...'
const QUESTION = 'When did Anna move to Lisbon?'
const HEALTH_OK = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
}
const THREE_SOURCES = {
  status: 'ANSWERED',
  answer: {
    text: 'Anna moved to Lisbon in March 2024.',
    citations: [
      {
        chatId: 1,
        chatName: 'Anna',
        messageId: 9,
        sentAt: '2024-03-05T06:02:11Z',
        sender: 'me',
        excerpt: 'Is the flat sorted?',
      },
      {
        chatId: 1,
        chatName: 'Anna',
        messageId: 10,
        sentAt: '2024-03-06T06:15:00Z',
        sender: 'Anna',
        excerpt: 'Yes, I sign the lease today.',
      },
      { chatId: 2, chatName: null, messageId: 77, sentAt: null, sender: 'Anna', excerpt: 'Lisbon it is.' },
    ],
  },
}
const REFUSALS = [
  ['NOT_IN_HISTORY', 'Your history does not contain an answer to this.'],
  ['NOTHING_RETRIEVED', 'Nothing in your history matches this question.'],
  [
    'INVALID_MODEL_OUTPUT',
    'No reply from the model could be checked against your messages, so no answer is shown.',
  ],
] as const

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function answered(text: string) {
  return { status: 'ANSWERED', answer: { text, citations: [] } }
}

function refused(reason: string) {
  const text = REFUSALS.find(([name]) => name === reason)?.[1] ?? ''
  return { status: 'REFUSED', refusal: { reason, text } }
}

// A promise the test resolves when it chooses.
function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve: (value: T) => void resolve(value) }
}

// Each test gives the page its own fetch, with a mock of its own.
function stubFetch(reply: (path: string, init?: RequestInit) => Response | Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => reply(String(input), init))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

// The API is healthy unless a test says otherwise; the reply to the question
// is the test's.
function apiFor(reply: () => Response | Promise<Response>) {
  return (path: string) => (path === '/api/health' ? jsonResponse(HEALTH_OK) : reply())
}

function resultRegion(): HTMLElement {
  const region = document.querySelector<HTMLElement>('[aria-live="polite"]')
  if (!region) throw new Error('the page has no result region')
  return region
}

// Focus follows a result once the page's effect for it has run, which is a
// moment after the result is on screen.
async function expectFocusOnResult() {
  await waitFor(() => expect(resultRegion()).toHaveFocus())
}

function ask(question = QUESTION) {
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  fireEvent.change(field, { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

// A second submission that arrives while the page is still asking. The form's
// controls are disabled by then, and a click does nothing, so the submit event
// is sent to the form itself.
function askAgainWhileAsking(question: string) {
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  if (!field.form) throw new Error('the field is not inside a form')
  fireEvent.change(field, { target: { value: question } })
  fireEvent.submit(field.form)
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('the page on load', () => {
  test('the page shows its heading, one line about itself and the form', async () => {
    const health = deferred<Response>()
    stubFetch((path) => (path === '/api/health' ? health.promise : jsonResponse(HEALTH_OK)))
    render(<App />)

    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
    expect(screen.getByRole('heading', { level: 1, name: HEADING })).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: HEADING }).tagName).toBe('H1')
    expect(screen.getByText(LEDE)).toBeVisible()
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled()

    await act(async () => {
      health.resolve(jsonResponse(HEALTH_OK))
    })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('health is checked once on load, and a healthy backend shows no banner', async () => {
    const fetchMock = stubFetch(apiFor(() => jsonResponse(HEALTH_OK)))
    render(<App />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual(['/api/health'])
    expect(screen.queryByText('Ollama is not running or a model is missing.')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(resultRegion()).toBeEmptyDOMElement()
    expect(resultRegion()).not.toHaveFocus()
  })

  test('a dependency that is down on load is named, and Retry asks again', async () => {
    let down = true
    const fetchMock = stubFetch((path) =>
      jsonResponse(
        path === '/api/health' && down
          ? { ...HEALTH_OK, status: 'DEGRADED', ollama: { state: 'UNREACHABLE', missingModels: [] } }
          : HEALTH_OK,
      ),
    )
    render(<App />)

    const line = await screen.findByText('Ollama is not running or a model is missing.')
    expect(line.closest('[role="status"]')).not.toBeNull()

    down = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() =>
      expect(screen.queryByText('Ollama is not running or a model is missing.')).not.toBeInTheDocument(),
    )
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual(['/api/health', '/api/health'])
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
  })

  test('a health check that cannot reach the backend is said, and Retry asks again', async () => {
    let down = true
    const fetchMock = stubFetch((path) => {
      if (path !== '/api/health') return jsonResponse(HEALTH_OK)
      return down ? Promise.reject(new TypeError('Failed to fetch')) : jsonResponse(HEALTH_OK)
    })
    render(<App />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Cannot reach the backend. Is just serve running?')

    down = false
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})

describe('a question being asked', () => {
  test('the page says it is searching, the form is disabled, and the result is busy', async () => {
    const reply = deferred<Response>()
    const health = deferred<Response>()
    const fetchMock = stubFetch((path) => (path === '/api/health' ? health.promise : reply.promise))
    render(<App />)

    ask()

    expect(screen.getByText(PENDING)).toBeVisible()
    expect(screen.getByRole('textbox', { name: LABEL })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    const region = resultRegion()
    expect(region).toHaveAttribute('role', 'status')
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toHaveAttribute('aria-busy', 'true')
    expect(region).toHaveTextContent(PENDING)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/answers',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ question: QUESTION }) }),
    )

    // A healthy reply arriving meanwhile changes nothing on the page.
    await act(async () => {
      health.resolve(jsonResponse(HEALTH_OK))
    })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText(PENDING)).toBeVisible()
  })

  test('a submit event, which is what Enter in the field produces, asks too', async () => {
    const fetchMock = stubFetch(apiFor(() => jsonResponse(answered('Asked by Enter.'))))
    render(<App />)

    const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
    if (!field.form) throw new Error('the field is not inside a form')
    fireEvent.change(field, { target: { value: QUESTION } })
    fireEvent.submit(field.form)

    expect(await screen.findByText('Asked by Enter.')).toBeVisible()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/answers',
      expect.objectContaining({ body: JSON.stringify({ question: QUESTION }) }),
    )
  })
})

describe('the reply', () => {
  test('an answer arrives with its three sources in order, and focus lands on the result', async () => {
    stubFetch(apiFor(() => jsonResponse(THREE_SOURCES)))
    render(<App />)
    ask()

    const sources = await screen.findByRole('list', { name: 'Sources' })
    const entries = within(sources).getAllByRole('listitem')
    expect(entries.map((entry) => within(entry).getByText(/ · /).textContent)).toEqual([
      'Anna · you · 5 March 2024',
      'Anna · Anna · 6 March 2024',
      'chat 2 · Anna',
    ])
    expect(screen.getByText('Anna moved to Lisbon in March 2024.')).toBeVisible()

    await expectFocusOnResult()
    expect(resultRegion()).toHaveAttribute('aria-busy', 'false')
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
  })

  test.each(REFUSALS)("a refusal for %s shows the server's text, with focus on it", async (reason, text) => {
    stubFetch(apiFor(() => jsonResponse(refused(reason))))
    render(<App />)
    ask()

    expect(await screen.findByText(text)).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await expectFocusOnResult()
  })

  test('Try again asks the same question again, and the new reply is the one shown', async () => {
    let asks = 0
    const fetchMock = stubFetch(
      apiFor(() => jsonResponse(asks++ === 0 ? refused('INVALID_MODEL_OUTPUT') : answered('On the second ask.'))),
    )
    render(<App />)
    ask()

    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))

    expect(await screen.findByText('On the second ask.')).toBeVisible()
    const questions = fetchMock.mock.calls
      .filter(([path]) => path === '/api/answers')
      .map(([, init]) => init?.body)
    expect(questions).toEqual([
      JSON.stringify({ question: QUESTION }),
      JSON.stringify({ question: QUESTION }),
    ])
  })

  test.each([
    ['OLLAMA_UNREACHABLE', 503, 'Ollama is not running or a model is missing.'],
    ['GRAPH_UNAVAILABLE', 503, 'The memory graph could not be opened.'],
    ['ANSWER_TIMEOUT', 504, 'The model took too long. Try a shorter question.'],
    ['INTERNAL_ERROR', 500, 'Something went wrong. Try again.'],
  ] as const)('the error %s shows its line as an alert, and focus lands on it', async (code, status, line) => {
    stubFetch(apiFor(() => jsonResponse({ error: { code, message: 'The server failed.' } }, status)))
    render(<App />)
    ask()

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(line)
    await expectFocusOnResult()
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
  })

  test('a network failure is said as such', async () => {
    stubFetch((path) =>
      path === '/api/health' ? jsonResponse(HEALTH_OK) : Promise.reject(new TypeError('Failed to fetch')),
    )
    render(<App />)
    ask()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Cannot reach the backend. Is just serve running?',
    )
  })

  test('a reply that never comes is given up on after 150 seconds, and said so', async () => {
    vi.useFakeTimers()
    stubFetch((path, init) => {
      if (path === '/api/health') return jsonResponse(HEALTH_OK)
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
      })
    })
    render(<App />)
    ask()
    expect(screen.getByText(PENDING)).toBeVisible()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(150_000)
    })

    expect(screen.getByRole('alert')).toHaveTextContent('The model took too long. Try a shorter question.')
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
  })

  test.each([
    ['a status the page does not know', jsonResponse({ status: 'PENDING', answer: { text: 'x', citations: [] } })],
    ['a body that is not JSON', new Response('<html>gateway</html>', { status: 502 })],
    ['an empty body', new Response('', { status: 200 })],
  ])('a reply that is %s is said as something that went wrong, not a blank page', async (_case, response) => {
    stubFetch(apiFor(() => response))
    render(<App />)
    ask()

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Something went wrong. Try again.')
    expect(screen.getByRole('heading', { level: 1, name: HEADING })).toBeVisible()
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
  })

  test('a question can be asked again once one was answered', async () => {
    let asks = 0
    stubFetch(
      apiFor(() => {
        asks += 1
        return jsonResponse(answered(asks === 1 ? 'The first answer.' : 'The second answer.'))
      }),
    )
    render(<App />)
    ask('First question')
    expect(await screen.findByText('The first answer.')).toBeVisible()

    ask('Second question')

    expect(screen.queryByText('The first answer.')).not.toBeInTheDocument()
    expect(screen.getByText(PENDING)).toBeVisible()
    expect(await screen.findByText('The second answer.')).toBeVisible()
  })

  test('a slow reply to an older question is ignored once a newer one was asked', async () => {
    const first = deferred<Response>()
    const second = deferred<Response>()
    let asks = 0
    stubFetch((path) => {
      if (path === '/api/health') return jsonResponse(HEALTH_OK)
      asks += 1
      return asks === 1 ? first.promise : second.promise
    })
    render(<App />)

    ask('First question')
    askAgainWhileAsking('Second question')

    await act(async () => {
      second.resolve(jsonResponse(answered('The second answer.')))
    })
    expect(await screen.findByText('The second answer.')).toBeVisible()

    await act(async () => {
      first.resolve(jsonResponse(answered('The first answer.')))
    })

    expect(screen.queryByText('The first answer.')).not.toBeInTheDocument()
    expect(screen.getByText('The second answer.')).toBeVisible()
  })
})
