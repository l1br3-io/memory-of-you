import { checkHealth, postAudio, postQuestion, postSpeech } from './api'
import { TOKEN_KEY } from './session'

const QUESTION = 'When did Anna move to Lisbon?'
const TOKEN = 'the-caller-token-5d1e-as-a-trade-hands-it'
const LOCAL = { kind: 'local', name: 'deepseek-r1:7b' }
const CLOUD = { kind: 'cloud', name: 'cloud-model' }
// Speech as health reports it, each way it can be.
const SPEECH_OFF = { state: 'OFF', language: null }
const SPEECH_READY = { state: 'READY', language: 'de' }
// The reading as health reports it, each way it can be.
const TTS_OFF = { state: 'OFF' }
const TTS_READY = { state: 'READY' }
const TTS_NOT_READY = { state: 'NOT_READY' }
const TTS_FAILED = { state: 'FAILED' }
// The cloud as health reports it, each way it can be.
const CLOUD_OFF = { state: 'OFF', model: null, host: null, missing: [] }
const CLOUD_NOT_READY = { state: 'NOT_READY', model: 'cloud-model', host: 'cloud.example', missing: ['key'] }
const CLOUD_READY = { state: 'READY', model: 'cloud-model', host: 'cloud.example', missing: [] }
const HEALTH = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
  cloud: CLOUD_OFF,
  speech: SPEECH_OFF,
  tts: TTS_OFF,
}
// A recording the page sends, as the route takes it.
const A_WAV = new Blob([new Uint8Array([0x52, 0x49, 0x46, 0x46])], { type: 'audio/wav' })
const TRANSCRIBED = { text: 'a spoken question' }
const UNAUTHORIZED = {
  error: { code: 'UNAUTHORIZED', message: 'The request carries no valid caller token.' },
}

const answeredBody = {
  status: 'ANSWERED',
  model: LOCAL,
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
        source: 'telegram',
        sourceLabel: 'Telegram',
      },
    ],
  },
}

const answered = {
  kind: 'answered',
  model: LOCAL,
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
        source: 'telegram',
        sourceLabel: 'Telegram',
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

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['HTML from a proxy', '<html>Bad gateway</html>'],
    ['an empty body', ''],
    ['JSON that is not an object', '[]'],
    ['nothing', null],
  ])('a reply that is %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body, 502))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('an answered reply with a citation that lacks its excerpt comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ status: 'ANSWERED', answer: { text: 'A text.', citations: [{ chatId: 123 }] } }),
    )

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  // The citation's source: its id and what a person reads for it. A citation
  // without both, as a shape the page does not know, makes the reply unreadable.
  test.each([
    ['without a source', { ...answeredBody.answer.citations[0], source: undefined }],
    ['whose source is not text', { ...answeredBody.answer.citations[0], source: 7 }],
    ['without a source label', { ...answeredBody.answer.citations[0], sourceLabel: undefined }],
    ['whose source label is not text', { ...answeredBody.answer.citations[0], sourceLabel: null }],
  ])('an answered reply with a citation %s comes back as an unreadable reply', async (_case, citation) => {
    fetchMock.mockResolvedValue(jsonResponse({ ...answeredBody, answer: { text: 'A text.', citations: [citation] } }))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('a citation of another source comes back with its source and its label, as they were sent', async () => {
    const citation = {
      chatId: 7,
      chatName: 'Trip plans',
      messageId: 3,
      sentAt: '2024-05-03T09:00:00Z',
      sender: 'me',
      excerpt: 'Book the train',
      source: 'sample',
      sourceLabel: 'Sample',
    }
    fetchMock.mockResolvedValue(jsonResponse({ ...answeredBody, answer: { text: 'Book it.', citations: [citation] } }))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({
      kind: 'answered',
      model: LOCAL,
      answer: { text: 'Book it.', citations: [citation] },
    })
  })

  test('a refusal with a reason the page does not know comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ status: 'REFUSED', refusal: { reason: 'TOO_BUSY', text: 'Not now.' } }),
    )

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('an answered reply comes back as its text and its citations', async () => {
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual(answered)
  })

  test.each(['NOT_IN_HISTORY', 'NOTHING_RETRIEVED', 'INVALID_MODEL_OUTPUT'])(
    'a refusal for %s comes back as its reason and its text',
    async (reason) => {
      fetchMock.mockResolvedValue(
        jsonResponse({ status: 'REFUSED', refusal: { reason, text: 'Your history does not contain an answer to this.' } }),
      )

      await expect(postQuestion(QUESTION, false)).resolves.toEqual({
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

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({
      kind: 'error',
      code: 'OLLAMA_UNREACHABLE',
      message: 'Ollama cannot answer now. Missing models: deepseek-r1:7b.',
    })
  })

  test('an error envelope whose message is not text comes back as an unreadable reply', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ error: { code: 'INTERNAL_ERROR', message: {} } }, 500))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('a request that cannot reach the backend comes back as a network failure', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'network' })
  })

  test('sends the question as JSON to the answers endpoint, once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION, false)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/answers')
    expect(init).toMatchObject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: QUESTION, useCloud: false }),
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

    const pending = postQuestion(QUESTION, false)
    await vi.advanceTimersByTimeAsync(149_999)
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(false)

    await vi.advanceTimersByTimeAsync(1)
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true)
    await expect(pending).resolves.toEqual({ kind: 'timeout' })
  })
})

describe('postAudio', () => {
  test('a reply with a text string comes back as the draft it is', async () => {
    fetchMock.mockResolvedValue(jsonResponse(TRANSCRIBED))

    await expect(postAudio(A_WAV)).resolves.toEqual({ kind: 'text', text: 'a spoken question' })
  })

  test('an error envelope comes back as its code and its message', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ error: { code: 'SPEECH_FAILED', message: 'Speech recognition failed. The server log says why.' } }, 503),
    )

    await expect(postAudio(A_WAV)).resolves.toEqual({
      kind: 'error',
      code: 'SPEECH_FAILED',
      message: 'Speech recognition failed. The server log says why.',
    })
  })

  test.each([
    ['a reply whose text is not text', { text: 7 }],
    ['a reply that names nothing', {}],
    ['an envelope whose code is not text', { error: { code: 7, message: 'No.' } }],
    ['an envelope that names no code', { error: { message: 'No.' } }],
    ['HTML from a proxy', '<html>Bad gateway</html>'],
    ['an empty body', ''],
    ['JSON that is not an object', '[]'],
    ['nothing', null],
  ])('a reply that is %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body, 502))

    await expect(postAudio(A_WAV)).resolves.toEqual({ kind: 'unreadable' })
  })

  test('sends the blob as WAV to the transcriptions endpoint, once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(TRANSCRIBED))

    await postAudio(A_WAV)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/transcriptions')
    expect(init).toMatchObject({
      method: 'POST',
      headers: { 'Content-Type': 'audio/wav' },
    })
    expect(init?.body).toBe(A_WAV)
  })

  test('a request that cannot reach the backend comes back as a network failure', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(postAudio(A_WAV)).resolves.toEqual({ kind: 'network' })
  })

  test('gives up on a reply that has not come after 150 seconds', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(
      (_path, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
        }),
    )

    const pending = postAudio(A_WAV)
    await vi.advanceTimersByTimeAsync(150_000)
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
        cloud: CLOUD_OFF,
        speech: SPEECH_OFF,
      }),
    )

    await expect(checkHealth()).resolves.toEqual({
      kind: 'health',
      health: {
        status: 'OK',
        version: '0.1.0',
        ollama: { state: 'REACHABLE', missingModels: [] },
        graph: { state: 'READY', storageForm: 'file' },
        cloud: CLOUD_OFF,
        speech: SPEECH_OFF,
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
        cloud: CLOUD_OFF,
        speech: SPEECH_READY,
      }),
    )

    await expect(checkHealth()).resolves.toEqual({
      kind: 'health',
      health: {
        status: 'DEGRADED',
        version: '0.1.0',
        ollama: { state: 'MISSING_MODELS', missingModels: ['deepseek-r1:7b'] },
        graph: { state: 'READY', storageForm: 'file' },
        cloud: CLOUD_OFF,
        speech: SPEECH_READY,
      },
    })
  })

  test('a reply from an older server without speech comes back read, with none', async () => {
    const withoutSpeech = { ...HEALTH, speech: undefined }
    fetchMock.mockResolvedValue(jsonResponse(withoutSpeech))

    await expect(checkHealth()).resolves.toEqual({ kind: 'health', health: { ...HEALTH, speech: undefined } })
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
        cloud: CLOUD_OFF,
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

    await postQuestion(QUESTION, false)

    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/answers')
    expect(Object.keys(init ?? {}).sort()).toEqual(['body', 'headers', 'method', 'signal'])
    expect(init?.method).toBe('POST')
    expect(init?.headers).toEqual({
      'Content-Type': 'application/json',
      Authorization: `Bearer ${TOKEN}`,
    })
    expect(init?.body).toBe(JSON.stringify({ question: QUESTION, useCloud: false }))
  })

  test('with no token held, a request carries no Authorization header', async () => {
    expect(sessionStorage.length).toBe(0)
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION, false)

    expect(fetchMock.mock.calls[0][1]?.headers).toEqual({ 'Content-Type': 'application/json' })
  })

  test.each([
    ['the health check', () => checkHealth()],
    ['a question', () => postQuestion(QUESTION, false)],
    ['a recording', () => postAudio(A_WAV)],
    ['a text to read', () => postSpeech('the answer', new AbortController().signal)],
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
    ['a question', () => postQuestion(QUESTION, false)],
    ['a recording', () => postAudio(A_WAV)],
    ['a text to read', () => postSpeech('the answer', new AbortController().signal)],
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

describe('the model that answered, and the cloud', () => {
  test.each([
    ['without a model', { ...answeredBody, model: undefined }],
    ['whose model is not an object', { ...answeredBody, model: 'deepseek-r1:7b' }],
    [
      'whose model has a kind the page does not know',
      { ...answeredBody, model: { kind: 'other', name: 'deepseek-r1:7b' } },
    ],
    ['whose model names none', { ...answeredBody, model: { kind: 'local' } }],
  ])('an answered reply %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['the model on this machine', LOCAL],
    ['the cloud model', CLOUD],
  ])('an answered reply comes back naming %s', async (_case, model) => {
    fetchMock.mockResolvedValue(jsonResponse({ ...answeredBody, model }))

    await expect(postQuestion(QUESTION, false)).resolves.toEqual({
      kind: 'answered',
      model,
      answer: answeredBody.answer,
    })
  })

  test.each([
    ['without a cloud', { ...HEALTH, cloud: undefined }],
    ['whose cloud is not an object', { ...HEALTH, cloud: 'OFF' }],
    [
      'whose cloud has a state the page does not know',
      { ...HEALTH, cloud: { ...CLOUD_READY, state: 'PENDING' } },
    ],
    ['whose cloud has a missing list that is not a list', { ...HEALTH, cloud: { ...CLOUD_READY, missing: 'key' } }],
    ['that says the cloud is READY and names no host', { ...HEALTH, cloud: { ...CLOUD_READY, host: null } }],
    ['that says the cloud is READY and names no model', { ...HEALTH, cloud: { ...CLOUD_READY, model: null } }],
    ['whose cloud has a host that is not text', { ...HEALTH, cloud: { ...CLOUD_OFF, host: 9 } }],
  ])('a health reply %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body))

    await expect(checkHealth()).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['off', CLOUD_OFF],
    ['not ready', CLOUD_NOT_READY],
    ['ready', CLOUD_READY],
  ])('a health reply comes back with the cloud %s, as it reports it', async (_case, cloud) => {
    fetchMock.mockResolvedValue(jsonResponse({ ...HEALTH, cloud }))

    const reply = await checkHealth()

    expect(reply.kind === 'health' && reply.health.cloud).toEqual(cloud)
    expect(reply).toEqual({ kind: 'health', health: { ...HEALTH, cloud } })
  })

  test.each([
    ['whose speech is not an object', { ...HEALTH, speech: 'OFF' }],
    [
      'whose speech has a state the page does not know',
      { ...HEALTH, speech: { state: 'PENDING', language: null } },
    ],
    ['whose speech has a language that is not text or null', { ...HEALTH, speech: { state: 'OFF', language: 7 } }],
    ['whose speech names no state', { ...HEALTH, speech: { language: null } }],
  ])('a health reply %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body))

    await expect(checkHealth()).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['off', SPEECH_OFF],
    ['ready in German', SPEECH_READY],
  ])('a health reply comes back with speech %s, as it reports it', async (_case, speech) => {
    fetchMock.mockResolvedValue(jsonResponse({ ...HEALTH, speech }))

    const reply = await checkHealth()

    expect(reply.kind === 'health' && reply.health.speech).toEqual(speech)
    expect(reply).toEqual({ kind: 'health', health: { ...HEALTH, speech } })
  })

  test('a ticked box is sent as useCloud true', async () => {
    fetchMock.mockResolvedValue(jsonResponse(answeredBody))

    await postQuestion(QUESTION, true)

    expect(JSON.parse(fetchMock.mock.calls[0][1]?.body as string)).toEqual({ question: QUESTION, useCloud: true })
  })
})

  test.each([
    ['without a tts', { ...HEALTH, tts: undefined }],
  ])('a health reply %s comes back as the health it reports, with no button', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body))

    await expect(checkHealth()).resolves.toEqual({ kind: 'health', health: body })
  })

  test.each([
    ['whose tts is not an object', { ...HEALTH, tts: 'OFF' }],
    ['whose tts has a state the page does not know', { ...HEALTH, tts: { state: 'PENDING' } }],
    ['whose tts names no state', { ...HEALTH, tts: {} }],
    ['whose tts carries more than a state', { ...HEALTH, tts: { state: 'OFF', missing: ['model'] } }],
  ])('a health reply %s comes back as an unreadable reply', async (_case, body) => {
    fetchMock.mockResolvedValue(jsonResponse(body))

    await expect(checkHealth()).resolves.toEqual({ kind: 'unreadable' })
  })

  test.each([
    ['off', TTS_OFF],
    ['not ready', TTS_NOT_READY],
    ['ready', TTS_READY],
    ['failed', TTS_FAILED],
  ])('a health reply comes back with the reading %s, as it reports it', async (_case, tts) => {
    fetchMock.mockResolvedValue(jsonResponse({ ...HEALTH, tts }))

    const reply = await checkHealth()

    expect(reply.kind === 'health' && reply.health.tts).toEqual(tts)
    expect(reply).toEqual({ kind: 'health', health: { ...HEALTH, tts } })
  })

// The text the page sends, as an answer's words.
const A_TTS_WAV = new Blob([new Uint8Array([1, 0, 2, 0, 3, 0, 4, 0])], { type: 'audio/wav' })

describe('postSpeech', () => {
  test('a 200 as audio/wav comes back as the blob it holds', async () => {
    fetchMock.mockResolvedValue(
      new Response(A_TTS_WAV, { status: 200, headers: { 'Content-Type': 'audio/wav' } }),
    )

    const reply = await postSpeech('the answer', new AbortController().signal)

    expect(reply.kind).toBe('audio')
    if (reply.kind === 'audio') {
      expect(await reply.blob.arrayBuffer()).toEqual(await A_TTS_WAV.arrayBuffer())
    }
  })

  test('an error envelope comes back as its code and its message', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: 'TTS_FAILED', message: 'Reading aloud failed. The server log says why.' } },
        503,
      ),
    )

    await expect(postSpeech('the answer', new AbortController().signal)).resolves.toEqual({
      kind: 'error',
      code: 'TTS_FAILED',
      message: 'Reading aloud failed. The server log says why.',
    })
  })

  test.each([
    ['a 200 that is not audio', jsonResponse(TRANSCRIBED, 200)],
    ['a 200 with no type at all', new Response('ok', { status: 200 })],
    ['a reply that names nothing', jsonResponse({}, 502)],
    ['HTML from a proxy', new Response('<html>Bad gateway</html>', { status: 502 })],
  ])('%s comes back as an unreadable reply', async (_case, response) => {
    fetchMock.mockResolvedValue(response)

    await expect(postSpeech('the answer', new AbortController().signal)).resolves.toEqual({
      kind: 'unreadable',
    })
  })

  test('sends the text as JSON to the speech endpoint, with the token beside it', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    fetchMock.mockResolvedValue(
      new Response(A_TTS_WAV, { status: 200, headers: { 'Content-Type': 'audio/wav' } }),
    )

    await postSpeech('  the answer  ', new AbortController().signal)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [path, init] = fetchMock.mock.calls[0]
    expect(path).toBe('/api/speech')
    expect(init).toMatchObject({
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${TOKEN}`,
      },
    })
    expect(JSON.parse(init?.body as string)).toEqual({ text: '  the answer  ' })
  })

  test('a request that cannot reach the backend comes back as a network failure', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(postSpeech('the answer', new AbortController().signal)).resolves.toEqual({
      kind: 'network',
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

    const pending = postSpeech('the answer', new AbortController().signal)
    await vi.advanceTimersByTimeAsync(150_000)
    await expect(pending).resolves.toEqual({ kind: 'timeout' })
  })

  test('the caller letting go comes back as cancelled', async () => {
    const controller = new AbortController()
    fetchMock.mockImplementation(
      (_path, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
        }),
    )

    const pending = postSpeech('the answer', controller.signal)
    controller.abort()
    await expect(pending).resolves.toEqual({ kind: 'cancelled' })
  })
})
