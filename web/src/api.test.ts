import { checkHealth, postQuestion } from './api'
import { TOKEN_KEY } from './session'

const QUESTION = 'When did Anna move to Lisbon?'
const TOKEN = 'the-caller-token-5d1e-as-a-trade-hands-it'
const UNAUTHORIZED = {
  error: { code: 'UNAUTHORIZED', message: 'The request carries no valid caller token.' },
}

const answeredBody = {
  status: 'ANSWERED',
  answer: {
    text: 'Anna moved to Lisbon in March 2024.',
    citations: [
      {
        chatId: 123,
        chatName: 'Work group',
        messageId: 501,
        sentAt: '2024-03-05T14:02:11Z',
        sender: 'Anna',
        excerpt: 'Can you send me the report?',
      },
    ],
  },
}

const answered = {
  kind: 'answered',
  answer: {
    text: 'Anna moved to Lisbon in March 2024.',
    citations: [
      {
        chatId: 123,
        chatName: 'Work group',
        messageId: 501,
        sentAt: '2024-03-05T14:02:11Z',
        sender: 'Anna',
        excerpt: 'Can you send me the report?',
      },
    ],
  },
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const fetchMock = vi.fn<typeof fetch>()

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  sessionStorage.clear()
})

describe('postQuestion', () => {
  test('a reply with a status the page does not know comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'PENDING', answer: answeredBody.answer }))

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['HTML from a proxy', '<html>Bad gateway</html>'],
    ['an empty body', ''],
    ['JSON that is not an object', '[]'],
    ['nothing', null],
  ])('a reply that is %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body, 502))

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('an answered reply with a citation that lacks its excerpt comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ status: 'ANSWERED', answer: { text: 'A text.', citations: [{ chatId: 123 }] } }),
    )

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('a refusal with a reason the page does not know comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ status: 'REFUSED', refusal: { reason: 'TOO_BUSY', text: 'Not now.' } }),
    )

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('an answered reply comes back as its text and its citations', async () => {
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await expect(postQuestion(QUESTION)).resolves.toEqual(answered)
  })

  test.each(['NOT_IN_HISTORY', 'NOTHING_RETRIEVED', 'INVALID_MODEL_OUTPUT'])(
    'a refusal for %s comes back as its reason and its text',
    async (reason) => {
      fetchMock.mockResolvedValue(
        jsonResponse({ status: 'REFUSED', refusal: { reason, text: 'Your history does not contain an answer to this.' } }),
      )

      await expect(postQuestion(QUESTION)).resolves.toEqual({
        kind: 'refused',
        refusal: { reason, text: 'Your history does not contain an answer to this.' },
      })
    },
  )

  test('an error envelope comes back as its code and its message', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: 'OLLAMA_UNREACHABLE', message: 'Ollama cannot answer now. Missing models: deepseek-r1:7b.' } },
        503,
      ),
    )

    await expect(postQuestion(QUESTION)).resolves.toEqual({
      kind: 'error',
      code: 'OLLAMA_UNREACHABLE',
      message: 'Ollama cannot answer now. Missing models: deepseek-r1:7b.',
    })
  })

  test('an error envelope whose message is not text comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: 'INTERNAL_ERROR', message: {} } }, 500))

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('a request that cannot reach the backend comes back as a network failure', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(postQuestion(QUESTION)).resolves.toEqual({ kind: 'network' })
  })

  test('sends the question as JSON to the answers endpoint, once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/answers')
    expect(init).toMatchObject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: QUESTION }),
    })
  })

  test('gives up on a reply that has not come after 150 seconds', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(
      (_path, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
        }),
    )

    const pending = postQuestion(QUESTION)
    await vi.advanceTimersByTimeAsync(149_999)
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(false)

    await vi.advanceTimersByTimeAsync(1)
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true)
    await expect(pending).resolves.toEqual({ kind: 'timeout' })
  })
})

describe('checkHealth', () => {
  test('a healthy reply comes back as the health it reports', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        status: 'OK',
        version: '0.1.0',
        ollama: { state: 'REACHABLE', missingModels: [] },
        graph: { state: 'READY', storageForm: 'file' },
      }),
    )

    await expect(checkHealth()).resolves.toEqual({
      kind: 'health',
      health: {
        status: 'OK',
        version: '0.1.0',
        ollama: { state: 'REACHABLE', missingModels: [] },
        graph: { state: 'READY', storageForm: 'file' },
      },
    })
    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/health')
    expect(init).toMatchObject({ method: 'GET' })
  })

  test('a degraded reply comes back as the health it reports', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        status: 'DEGRADED',
        version: '0.1.0',
        ollama: { state: 'MISSING_MODELS', missingModels: ['deepseek-r1:7b'] },
        graph: { state: 'READY', storageForm: 'file' },
      }),
    )

    await expect(checkHealth()).resolves.toEqual({
      kind: 'health',
      health: {
        status: 'DEGRADED',
        version: '0.1.0',
        ollama: { state: 'MISSING_MODELS', missingModels: ['deepseek-r1:7b'] },
        graph: { state: 'READY', storageForm: 'file' },
      },
    })
  })

  test('a reply with a status the page does not know comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ status: 'STARTING', version: '0.1.0' }))

    await expect(checkHealth()).resolves.toEqual({ kind: 'unreadable' })
  })

  test('a check that cannot reach the backend comes back as a network failure', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(checkHealth()).resolves.toEqual({ kind: 'network' })
  })
})

describe('the token the page holds', () => {
  // A token the page holds, as a trade leaves it in sessionStorage.
  function holdAToken(token = TOKEN) {
    sessionStorage.setItem(TOKEN_KEY, token)
  }

  test('the request for health carries the token, and nothing else new', async () => {
    holdAToken()
    fetchMock.mockResolvedValue(
      jsonResponse({
        status: 'OK',
        version: '0.1.0',
        ollama: { state: 'REACHABLE', missingModels: [] },
        graph: { state: 'READY', storageForm: 'file' },
      }),
    )

    await checkHealth()

    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/health')
    // The request as it was, with one header more: its keys are the same.
    expect(Object.keys(init ?? {}).sort()).toEqual(['headers', 'method', 'signal'])
    expect(init?.method).toBe('GET')
    expect(init?.headers).toEqual({ Authorization: `Bearer ${TOKEN}` })
  })

  test('the request for a question carries the token beside what it carried before, and the token is in no body', async () => {
    holdAToken()
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION)

    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/answers')
    expect(Object.keys(init ?? {}).sort()).toEqual(['body', 'headers', 'method', 'signal'])
    expect(init?.method).toBe('POST')
    expect(init?.headers).toEqual({
      'Content-Type': 'application/json',
      Authorization: `Bearer ${TOKEN}`,
    })
    expect(init?.body).toBe(JSON.stringify({ question: QUESTION }))
  })

  test('with no token held, a request carries no Authorization header', async () => {
    expect(sessionStorage.length).toBe(0)
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION)

    expect(fetchMock.mock.calls[0][1]?.headers).toEqual({ 'Content-Type': 'application/json' })
  })

  test.each([
    ['the health check', () => checkHealth()],
    ['a question', () => postQuestion(QUESTION)],
  ] as const)(
    'a reply to %s with the code UNAUTHORIZED comes back as that error and removes the stored token',
    async (_case, request) => {
      holdAToken()
      fetchMock.mockResolvedValue(jsonResponse(UNAUTHORIZED, 401))

      await expect(request()).resolves.toEqual({
        kind: 'error',
        code: 'UNAUTHORIZED',
        message: UNAUTHORIZED.error.message,
      })

      expect(sessionStorage.length).toBe(0)
    },
  )

  test.each([
    ['the health check', () => checkHealth()],
    ['a question', () => postQuestion(QUESTION)],
  ] as const)(
    'a reply to %s with the code UNAUTHORIZED and no text for a message comes back as the error, with no message',
    async (_case, request) => {
      holdAToken()
      fetchMock.mockResolvedValue(jsonResponse({ error: { code: 'UNAUTHORIZED', message: {} } }, 401))

      await expect(request()).resolves.toEqual({ kind: 'error', code: 'UNAUTHORIZED', message: '' })

      expect(sessionStorage.length).toBe(0)
    },
  )

  test('a reply with another code leaves the stored token where it is, a 401 too', async () => {
    holdAToken()
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: 'INVALID_TICKET', message: 'The ticket is not valid.' } },
        401,
      ),
    )

    await checkHealth()

    expect(sessionStorage.getItem(TOKEN_KEY)).toBe(TOKEN)
  })
})
