import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { StrictMode } from 'react'
import App from './App'
import { TOKEN_KEY } from './session'

const HEADING = 'Memory of you'
const LEDE = 'Ask a question about your past, answered from your Telegram history.'
const LABEL = 'Your question'
const PENDING = 'Searching your history...'
const LOCKED = 'This page opens with just open.'
const QUESTION = 'When did Anna move to Lisbon?'
const TOKEN = 'the-caller-token-5d1e-as-a-trade-hands-it'
const TOKEN_GRANTED = { token: TOKEN }
const UNAUTHORIZED = {
  error: { code: 'UNAUTHORIZED', message: 'The request carries no valid caller token.' },
}
const LOCAL = { kind: 'local', name: 'deepseek-r1:7b' }
// The cloud as health reports it, each way it can be.
const CLOUD_OFF = { state: 'OFF', model: null, host: null, missing: [] }
const CLOUD_NOT_READY = { state: 'NOT_READY', model: 'cloud-model', host: 'cloud.example', missing: ['key'] }
const CLOUD_READY = { state: 'READY', model: 'cloud-model', host: 'cloud.example', missing: [] }
const CLOUD_LABEL = 'Answer with the cloud model (cloud-model at cloud.example)'
const CLOUD_LINE =
  'The question and the matching messages go to that address. Leave it unchecked and nothing leaves this machine.'
const HEALTH_OK = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
  cloud: CLOUD_OFF,
}
const THREE_SOURCES = {
  status: 'ANSWERED',
  model: LOCAL,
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
  return { status: 'ANSWERED', model: LOCAL, answer: { text, citations: [] } }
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

// The page holds a token unless a test says otherwise: with one in the tab and
// no ticket in the address, it is the page that was built.
beforeEach(() => {
  sessionStorage.setItem(TOKEN_KEY, TOKEN)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  sessionStorage.clear()
  history.replaceState(null, '', '/')
})

// Each request the page made, by its path.
function askedPaths(fetchMock: ReturnType<typeof stubFetch>): string[] {
  return fetchMock.mock.calls.map(([path]) => String(path))
}

// Everything the document holds where a value could be left: its text, every
// attribute, and what its forms hold.
function everythingTheDocumentHolds(): string {
  const held = [document.documentElement.outerHTML]
  for (const form of document.forms) {
    for (const control of form.elements) held.push((control as HTMLInputElement).value)
  }
  return held.join('\n')
}

describe('the session', () => {
  const TICKET = 'a-ticket-just-open-asked-for_7f3a'
  const INVALID_TICKET = { error: { code: 'INVALID_TICKET', message: 'The ticket is not valid.' } }

  // The address as `just open` leaves it: the page's, with the ticket.
  function openedWith(ticket: string) {
    location.hash = `#ticket=${ticket}`
    expect(location.hash).toBe(`#ticket=${ticket}`)
  }

  // The server of a good trade: the token once for the ticket, health after.
  function aServerThatGrantsTheTicket() {
    return stubFetch((path) => jsonResponse(path === '/api/token' ? TOKEN_GRANTED : HEALTH_OK))
  }

  test('with no ticket and nothing stored, the page is locked: the sentence, no form, and no request', async () => {
    sessionStorage.clear()
    expect(location.hash).toBe('')
    const fetchMock = stubFetch(() => jsonResponse(HEALTH_OK))
    render(<App />)
    await act(async () => {})

    expect(screen.getByText(LOCKED)).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: HEADING })).toBeVisible()
    expect(screen.getByText(LEDE)).toBeVisible()
    expect(document.querySelector('form')).toBeNull()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  test('with a ticket in the address and a good trade, the page is the one that was built, and the request for health carries the token', async () => {
    openedWith(TICKET)
    const fetchMock = aServerThatGrantsTheTicket()
    render(<App />)

    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(screen.getByRole('heading', { level: 1, name: HEADING })).toBeVisible()
    expect(screen.getByText(LEDE)).toBeVisible()
    expect(screen.queryByText(LOCKED)).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health'])
    expect(fetchMock.mock.calls[1][1]?.headers).toEqual({ Authorization: `Bearer ${TOKEN}` })
    expect(sessionStorage.length).toBe(1)
  })

  test('a failed trade locks the page, and fetch was called once', async () => {
    openedWith(TICKET)
    const fetchMock = stubFetch(() => jsonResponse(INVALID_TICKET, 401))
    render(<App />)

    expect(await screen.findByText(LOCKED)).toBeVisible()
    await act(async () => {})

    expect(askedPaths(fetchMock)).toEqual(['/api/token'])
    expect(document.querySelector('form')).toBeNull()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  test('a health check that answers 401 UNAUTHORIZED removes the stored token, shows the sentence, and takes the form away', async () => {
    const fetchMock = stubFetch((path) =>
      jsonResponse(path === '/api/health' ? UNAUTHORIZED : HEALTH_OK, path === '/api/health' ? 401 : 200),
    )
    render(<App />)
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()

    expect(await screen.findByText(LOCKED)).toBeVisible()

    expect(sessionStorage.length).toBe(0)
    expect(document.querySelector('form')).toBeNull()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(askedPaths(fetchMock)).toEqual(['/api/health'])
  })

  test('a question answered with 401 UNAUTHORIZED locks the page too', async () => {
    const fetchMock = stubFetch((path) =>
      jsonResponse(path === '/api/health' ? HEALTH_OK : UNAUTHORIZED, path === '/api/health' ? 200 : 401),
    )
    render(<App />)
    ask()

    expect(await screen.findByText(LOCKED)).toBeVisible()

    expect(sessionStorage.length).toBe(0)
    expect(document.querySelector('form')).toBeNull()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(askedPaths(fetchMock)).toEqual(['/api/health', '/api/answers'])
  })

  test('with a stored token and no ticket, the page is as it was and trades nothing', async () => {
    expect(location.hash).toBe('')
    const fetchMock = stubFetch(apiFor(() => jsonResponse(answered('Answered with the stored token.'))))
    render(<App />)
    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()

    ask()

    expect(await screen.findByText('Answered with the stored token.')).toBeVisible()
    expect(askedPaths(fetchMock)).toEqual(['/api/health', '/api/answers'])
    expect(fetchMock.mock.calls[1][1]?.headers).toEqual({
      'Content-Type': 'application/json',
      Authorization: `Bearer ${TOKEN}`,
    })
  })

  test('after a trade the token is nowhere in the document: not in its text, not in an attribute, not in a form', async () => {
    openedWith(TICKET)
    stubFetch((path) =>
      jsonResponse(
        path === '/api/token' ? TOKEN_GRANTED : path === '/api/answers' ? answered('Answered.') : HEALTH_OK,
      ),
    )
    render(<App />)
    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()

    ask('A question asked with the traded token.')
    expect(await screen.findByText('Answered.')).toBeVisible()

    const held = everythingTheDocumentHolds()
    expect(held).not.toContain(TOKEN)
    expect(held).not.toContain(TICKET)
    for (const part of [TOKEN.slice(0, 21), TOKEN.slice(21)]) {
      expect(held).not.toContain(part)
    }
  })

  test('while the ticket is traded, the page shows the heading and the lede only, and makes no request but the trade', async () => {
    openedWith(TICKET)
    const trade = deferred<Response>()
    const fetchMock = stubFetch((path) => (path === '/api/token' ? trade.promise : jsonResponse(HEALTH_OK)))
    const { container } = render(<App />)

    expect(container.querySelectorAll('main > *')).toHaveLength(2)
    expect(screen.getByRole('heading', { level: 1, name: HEADING })).toBeVisible()
    expect(screen.getByText(LEDE)).toBeVisible()
    expect(document.querySelector('form')).toBeNull()
    expect(screen.queryByText(LOCKED)).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(askedPaths(fetchMock)).toEqual(['/api/token'])

    await act(async () => {
      trade.resolve(jsonResponse(TOKEN_GRANTED))
    })

    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health'])
  })

  test('under StrictMode, as development mounts the page twice, the ticket is traded once', async () => {
    openedWith(TICKET)
    // The server redeems a ticket once: a second trade of it is refused.
    let trades = 0
    const fetchMock = stubFetch((path) => {
      if (path !== '/api/token') return jsonResponse(HEALTH_OK)
      trades += 1
      return jsonResponse(trades === 1 ? TOKEN_GRANTED : INVALID_TICKET, trades === 1 ? 200 : 401)
    })
    render(
      <StrictMode>
        <App />
      </StrictMode>,
    )

    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health'])
    expect(sessionStorage.length).toBe(1)
    expect(screen.queryByText(LOCKED)).not.toBeInTheDocument()
  })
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
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ question: QUESTION, useCloud: false }) }),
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
      expect.objectContaining({ body: JSON.stringify({ question: QUESTION, useCloud: false }) }),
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
      JSON.stringify({ question: QUESTION, useCloud: false }),
      JSON.stringify({ question: QUESTION, useCloud: false }),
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

describe("the cloud's box", () => {
  const READY = { ...HEALTH_OK, cloud: CLOUD_READY }

  // The API with the cloud as the test says it, healthy otherwise; a question
  // is answered.
  function apiWithCloud(cloud: object, reply: () => Response = () => jsonResponse(answered('Answered.'))) {
    return (path: string) => (path === '/api/health' ? jsonResponse({ ...HEALTH_OK, cloud }) : reply())
  }

  function box(): HTMLInputElement | null {
    return screen.queryByRole<HTMLInputElement>('checkbox', { name: CLOUD_LABEL })
  }

  function tick(): HTMLInputElement {
    const found = box()
    if (found === null) throw new Error('the box is not on the page')
    return found
  }

  function bodies(fetchMock: ReturnType<typeof stubFetch>): unknown[] {
    return fetchMock.mock.calls
      .filter(([path]) => path === '/api/answers')
      .map(([, init]) => JSON.parse(init?.body as string))
  }

  test.each([
    ['off', CLOUD_OFF],
    ['not ready', CLOUD_NOT_READY],
  ])('the box is absent when the cloud is %s', async (_case, cloud) => {
    stubFetch(apiWithCloud(cloud))
    render(<App />)

    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(box()).not.toBeInTheDocument()
    expect(screen.queryByText(CLOUD_LINE)).not.toBeInTheDocument()
  })

  test('the box is absent until health says the cloud is ready, and then it is there, unchecked, with its line', async () => {
    const health = deferred<Response>()
    stubFetch((path) => (path === '/api/health' ? health.promise : jsonResponse(answered('Answered.'))))
    render(<App />)

    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await act(async () => {
      health.resolve(jsonResponse(READY))
    })

    expect(tick()).not.toBeChecked()
    expect(tick().closest('form')).not.toBeNull()
    expect(screen.getByText(CLOUD_LINE)).toBeVisible()
  })

  test('ticked, the question is posted with useCloud true, and unticked again with false', async () => {
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    fireEvent.click(tick())
    ask('First question.')
    expect(await screen.findByText('Answered.')).toBeVisible()

    fireEvent.click(tick())
    ask('Second question.')
    expect(await screen.findByText('Answered.')).toBeVisible()

    expect(bodies(fetchMock)).toEqual([
      { question: 'First question.', useCloud: true },
      { question: 'Second question.', useCloud: false },
    ])
  })

  test('Try again, after a refusal, asks again with the tick as it was', async () => {
    let asks = 0
    const fetchMock = stubFetch(
      apiWithCloud(CLOUD_READY, () => jsonResponse(asks++ === 0 ? refused('INVALID_MODEL_OUTPUT') : answered('Answered.'))),
    )
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    fireEvent.click(tick())
    ask()
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    expect(bodies(fetchMock)).toEqual([
      { question: QUESTION, useCloud: true },
      { question: QUESTION, useCloud: true },
    ])
    expect(tick()).toBeChecked()
  })

  test('the choice is kept by the page alone: no store holds a trace of it', async () => {
    stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())
    expect(localStorage.length).toBe(0)

    fireEvent.click(tick())
    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    // The token is the one thing stored, as before, and nothing beside it.
    expect(sessionStorage.length).toBe(1)
    expect(localStorage.length).toBe(0)
    const stored = Object.keys(sessionStorage).map((key) => `${key}=${sessionStorage.getItem(key)}`).join('\n')
    for (const trace of ['cloud', 'useCloud', 'cloud-model', 'cloud.example']) {
      expect(stored).not.toContain(trace)
      expect(JSON.stringify(Object.keys(localStorage))).not.toContain(trace)
    }
  })

  test('the page makes no request to the provider: every request is to the API', async () => {
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    fireEvent.click(tick())
    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    expect(askedPaths(fetchMock)).toEqual(['/api/health', '/api/answers'])
  })

  test('a locked page never shows the box, and asks nothing', async () => {
    sessionStorage.clear()
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await act(async () => {})

    expect(screen.getByText(LOCKED)).toBeVisible()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  test('while the ticket is traded there is no box; the box comes with the page open and its health', async () => {
    sessionStorage.clear()
    location.hash = '#ticket=a-ticket-for-the-box_3c7d'
    const trade = deferred<Response>()
    const fetchMock = stubFetch((path) => (path === '/api/token' ? trade.promise : jsonResponse(READY)))
    render(<App />)

    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await act(async () => {
      trade.resolve(jsonResponse(TOKEN_GRANTED))
    })
    await waitFor(() => expect(box()).not.toBeNull())

    expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health'])
  })

  test('a later read of health that no longer says ready takes the box away, and a tick left on it is not sent', async () => {
    let ready = true
    const fetchMock = stubFetch((path) => {
      if (path !== '/api/health') return jsonResponse(answered('Answered.'))
      return ready
        ? jsonResponse({ ...READY, status: 'DEGRADED', ollama: { state: 'UNREACHABLE', missingModels: [] } })
        : jsonResponse({ ...HEALTH_OK, cloud: CLOUD_NOT_READY })
    })
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())
    fireEvent.click(tick())
    expect(tick()).toBeChecked()

    ready = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(screen.queryByRole('checkbox')).not.toBeInTheDocument())

    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())
    expect(bodies(fetchMock)).toEqual([{ question: QUESTION, useCloud: false }])
  })
})
