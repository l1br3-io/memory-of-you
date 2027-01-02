import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { StrictMode } from 'react'
import App from './App'
import {
  LABEL,
  LEDE,
  LOCKED,
  PENDING,
  HEADING,
  askedPaths,
  ask,
  askAgainWhileAsking,
  deferred,
  everythingTheDocumentHolds,
  expectFocusOnResult,
  holdAToken,
  resetTheTab,
  resultRegion,
} from './testing/page'
import {
  HEALTH_OK,
  LOCAL,
  QUESTION,
  REFUSALS,
  SPEECH_READY,
  TOKEN,
  TOKEN_GRANTED,
  UNAUTHORIZED,
  answered,
  apiFor,
  jsonResponse,
  refused,
  stubFetch,
} from './testing/server'
import type { Capture, Recorder } from './speech/dictation'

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
        source: 'telegram',
        sourceLabel: 'Telegram',
      },
      {
        chatId: 1,
        chatName: 'Anna',
        messageId: 10,
        sentAt: '2024-03-06T06:15:00Z',
        sender: 'Anna',
        excerpt: 'Yes, I sign the lease today.',
        source: 'telegram',
        sourceLabel: 'Telegram',
      },
      {
        chatId: 2,
        chatName: null,
        messageId: 77,
        sentAt: null,
        sender: 'Anna',
        excerpt: 'Lisbon it is.',
        source: 'telegram',
        sourceLabel: 'Telegram',
      },
    ],
  },
}

beforeEach(holdAToken)

afterEach(resetTheTab)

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
    // The form can be on the page a moment before the effect that reads
    // health has run, so the request is waited for and not assumed.
    await waitFor(() => expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health']))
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
    await waitFor(() => expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health']))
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

  test('an answer resting on a line of another source names its source first, and a Telegram line as before', async () => {
    const sample = {
      chatId: 7,
      chatName: 'Trip plans',
      messageId: 3,
      sentAt: '2024-05-03T09:00:00Z',
      sender: 'me',
      excerpt: 'Book the train',
      source: 'sample',
      sourceLabel: 'Sample',
    }
    stubFetch(
      apiFor(() =>
        jsonResponse({
          ...THREE_SOURCES,
          answer: { ...THREE_SOURCES.answer, citations: [sample, THREE_SOURCES.answer.citations[0]] },
        }),
      ),
    )
    render(<App />)
    ask()

    const sources = await screen.findByRole('list', { name: 'Sources' })
    const entries = within(sources).getAllByRole('listitem')
    expect(entries.map((entry) => within(entry).getByText(/ · /).textContent)).toEqual([
      'Sample · Trip plans · you · 3 May 2024',
      'Anna · you · 5 March 2024',
    ])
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

  // ---- Dictation ----


class FakeRecorder implements Recorder {
  stopped = 0
  private readonly recording: Blob

  constructor(recording: Blob) {
    this.recording = recording
  }

  stop(): Promise<Blob> {
    this.stopped += 1
    return Promise.resolve(this.recording)
  }
}

function fakeCapture(): { capture: Capture; recorder: FakeRecorder } {
  const recorder = new FakeRecorder(new Blob([new Uint8Array(46)], { type: 'audio/wav' }))
  return { capture: vi.fn(() => Promise.resolve(recorder)), recorder }
}

describe('the microphone on the page', () => {
  test('speech READY puts the button on the page', async () => {
    stubFetch((path) =>
      jsonResponse(path === '/api/health' ? { ...HEALTH_OK, speech: SPEECH_READY } : { text: 'a draft' }),
    )
    render(<App />)

    expect(await screen.findByRole('button', { name: 'Dictate' })).toBeEnabled()
  })

  test('the button is not on the page while health says OFF', async () => {
    const fetchMock = stubFetch(apiFor(() => jsonResponse({ text: 'a draft' })))
    render(<App />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))

    expect(screen.queryByRole('button', { name: 'Dictate' })).not.toBeInTheDocument()
  })

  test('the button is not on the page when the reply carries no speech, as an older server does not', async () => {
    const older = { ...HEALTH_OK }
    delete (older as Record<string, unknown>).speech
    const fetchMock = stubFetch((path) => jsonResponse(path === '/api/health' ? older : { text: 'a draft' }))
    render(<App />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))

    expect(screen.queryByRole('button', { name: 'Dictate' })).not.toBeInTheDocument()
  })

  test('a health check that cannot reach the backend keeps the button off', async () => {
    stubFetch((path) =>
      path === '/api/health' ? Promise.reject(new TypeError('Failed to fetch')) : jsonResponse({ text: 'a draft' }),
    )
    render(<App />)

    expect(await screen.findByRole('alert')).toBeVisible()

    expect(screen.queryByRole('button', { name: 'Dictate' })).not.toBeInTheDocument()
  })

  test('a press dictates, a second stops it, and the draft lands in the field with no question asked', async () => {
    const fetchMock = stubFetch((path) =>
      jsonResponse(path === '/api/health' ? { ...HEALTH_OK, speech: SPEECH_READY } : { text: 'a spoken question' }),
    )
    const { capture, recorder } = fakeCapture()
    render(<App capture={capture} />)

    const button = await screen.findByRole('button', { name: 'Dictate' })
    fireEvent.click(button)
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()

    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: 'Stop dictating' }))

    const field = screen.getByRole('textbox', { name: LABEL })
    await waitFor(() => expect(field).toHaveValue('a spoken question'))
    expect(field).toHaveFocus()
    expect(recorder.stopped).toBe(1)
    const asks = fetchMock.mock.calls.filter(([path]) => path === '/api/answers')
    expect(asks).toEqual([])
  })

  test('a press in a browser that has no microphone is said in words, and sends nothing', async () => {
    const fetchMock = stubFetch((path) =>
      jsonResponse(path === '/api/health' ? { ...HEALTH_OK, speech: SPEECH_READY } : { text: 'never' }),
    )
    render(<App />)

    fireEvent.click(await screen.findByRole('button', { name: 'Dictate' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'This page cannot reach a microphone over plain HTTP. Open it through localhost or HTTPS.',
    )
    expect(fetchMock.mock.calls.filter(([path]) => path === '/api/transcriptions')).toEqual([])
  })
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

// The reading aloud: the button shows beside an answer when health said the
// reading's files are there, a press reads the answer's text as it is
// shown, and a reply of UNAUTHORIZED locks the page as any other does. The
// environment cannot play, so a press is proven as far as the ask to play.
describe('reading an answer aloud', () => {
  const HEALTH_TTS = (state: string) => ({
    ...HEALTH_OK,
    speech: { state: 'OFF', language: null },
    tts: { state },
  })

  function renderPage() {
    render(<App />)
  }

  test.each(['READY', 'FAILED'] as const)(
    'health saying the reading is %s shows the button beside the answer',
    async (state) => {
      stubFetch((path) =>
        path === '/api/health'
          ? jsonResponse(HEALTH_TTS(state))
          : jsonResponse(answered('Anna moved to Lisbon in March 2024.')),
      )
      renderPage()
      ask()
      await screen.findByText('Anna moved to Lisbon in March 2024.')

      expect(screen.getByRole('button', { name: 'Read aloud' })).toBeInTheDocument()
    },
  )

  test.each(['OFF', 'NOT_READY'] as const)(
    'health saying the reading is %s leaves the button out',
    async (state) => {
      stubFetch((path) =>
        path === '/api/health'
          ? jsonResponse(HEALTH_TTS(state))
          : jsonResponse(answered('Anna moved to Lisbon in March 2024.')),
      )
      renderPage()
      ask()
      await screen.findByText('Anna moved to Lisbon in March 2024.')

      expect(screen.queryByRole('button', { name: 'Read aloud' })).toBeNull()
    },
  )

  test('a health reply without tts, as an older server sends, leaves the button out', async () => {
    stubFetch((path) =>
      path === '/api/health'
        ? jsonResponse(HEALTH_OK)
        : jsonResponse(answered('Anna moved to Lisbon in March 2024.')),
    )
    renderPage()
    ask()
    await screen.findByText('Anna moved to Lisbon in March 2024.')

    expect(screen.queryByRole('button', { name: 'Read aloud' })).toBeNull()
  })

  test('a press sends the answer text as it is shown, and asks to play it', async () => {
    const urlMade: string[] = []
    const madeUrl = Object.getOwnPropertyDescriptor(URL, 'createObjectURL')
    const madeRevoke = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL')
    Object.defineProperty(URL, 'createObjectURL', {
      value: (blob: Blob) => {
        urlMade.push(String(blob.size))
        return 'blob:test-1'
      },
      configurable: true,
    })
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => {}, configurable: true })

    try {
      // The audio reply is an object of the test's own: the environment's
      // own Response cannot hand its bytes over as a Blob this test can hold.
      const audioReply = {
        status: 200,
        headers: { get: (name: string) => (name === 'content-type' ? 'audio/wav' : null) },
        blob: () => Promise.resolve(new Blob([new Uint8Array([1, 0, 2, 0, 3, 0, 4, 0])])),
      } as unknown as Response
      const fetchMock = stubFetch((path) =>
        path === '/api/health'
          ? jsonResponse(HEALTH_TTS('READY'))
          : path === '/api/speech'
            ? audioReply
            : jsonResponse(answered('Anna moved\nto Lisbon.')),
      )
      renderPage()
      ask()
      await screen.findByText('Anna moved to Lisbon.')

      fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }))

      const speechCall = fetchMock.mock.calls.find(([path]) => path === '/api/speech')
      expect(speechCall).toBeDefined()
      expect(JSON.parse(speechCall?.[1]?.body as string)).toEqual({
        text: 'Anna moved\nto Lisbon.',
      })
      await act(async () => {
        await Promise.resolve() // the reply's bytes become the Blob the page holds
      })
      expect(urlMade).toEqual(['8']) // one Blob of the reply's bytes
    } finally {
      if (madeUrl !== undefined) Object.defineProperty(URL, 'createObjectURL', madeUrl)
      if (madeRevoke !== undefined) Object.defineProperty(URL, 'revokeObjectURL', madeRevoke)
    }
  })

  test('a reading that answers UNAUTHORIZED locks the page, and the token is gone', async () => {
    stubFetch((path) =>
      path === '/api/health'
        ? jsonResponse(HEALTH_TTS('READY'))
        : path === '/api/speech'
          ? jsonResponse(UNAUTHORIZED, 401)
          : jsonResponse(answered('Anna moved to Lisbon in March 2024.')),
    )
    renderPage()
    ask()
    await screen.findByText('Anna moved to Lisbon in March 2024.')

    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }))
    await screen.findByText(LOCKED)

    expect(sessionStorage.getItem(TOKEN)).toBeNull()
    expect(screen.queryByText('Anna moved to Lisbon in March 2024.')).toBeNull()
  })
})
