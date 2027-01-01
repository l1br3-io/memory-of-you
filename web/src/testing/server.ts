// The server as the page's tests stand in for it: the bodies it answers with,
// and the fetch the page is given, answering each path as the test says. A
// reply here is as untrusted as one from the wire: the page reads it with
// api.ts as it reads any other.

export const TOKEN = 'the-caller-token-5d1e-as-a-trade-hands-it'
export const TOKEN_GRANTED = { token: TOKEN }
export const QUESTION = 'When did Anna move to Lisbon?'
export const UNAUTHORIZED = {
  error: { code: 'UNAUTHORIZED', message: 'The request carries no valid caller token.' },
}
// The model that answered, each way it can be named.
export const LOCAL = { kind: 'local', name: 'deepseek-r1:7b' }
export const CLOUD = { kind: 'cloud', name: 'cloud-model' }
// The cloud as health reports it, each way it can be.
export const CLOUD_OFF = { state: 'OFF', model: null, host: null, missing: [] }
export const CLOUD_NOT_READY = {
  state: 'NOT_READY',
  model: 'cloud-model',
  host: 'cloud.example',
  missing: ['key'],
}
export const CLOUD_READY = { state: 'READY', model: 'cloud-model', host: 'cloud.example', missing: [] }
// Speech as health reports it, the two shapes the tests use.
export const SPEECH_OFF = { state: 'OFF', language: null }
export const SPEECH_READY = { state: 'READY', language: null }
export const HEALTH_OK = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
  cloud: CLOUD_OFF,
  speech: SPEECH_OFF,
}
export const REFUSALS = [
  ['NOT_IN_HISTORY', 'Your history does not contain an answer to this.'],
  ['NOTHING_RETRIEVED', 'Nothing in your history matches this question.'],
  [
    'INVALID_MODEL_OUTPUT',
    'No reply from the model could be checked against your messages, so no answer is shown.',
  ],
] as const

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// An answer by the model on this machine, resting on no message.
export function answered(text: string) {
  return { status: 'ANSWERED', model: LOCAL, answer: { text, citations: [] } }
}

export function refused(reason: string) {
  const text = REFUSALS.find(([name]) => name === reason)?.[1] ?? ''
  return { status: 'REFUSED', refusal: { reason, text } }
}

// Each test gives the page its own fetch, with a mock of its own, answering
// each path as `reply` says.
export function stubFetch(reply: (path: string, init?: RequestInit) => Response | Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => reply(String(input), init))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

// The API healthy unless a test says otherwise; the reply to the question is
// the test's.
export function apiFor(reply: () => Response | Promise<Response>) {
  return (path: string) => (path === '/api/health' ? jsonResponse(HEALTH_OK) : reply())
}
