// Everything the page knows about the server. Each call resolves to a value
// for every outcome, a reply that cannot be read included, and never throws.
import { authorization, dropToken } from './session'
import type {
  AnswerReply,
  ApiError,
  AskResult,
  Citation,
  CloudHealth,
  CloudState,
  Failure,
  GraphState,
  HealthReply,
  HealthResult,
  ModelInfo,
  OllamaState,
  RefusalReason,
  SpeechHealth,
  SpeechResult,
  SpeechState,
  TtsState,
  TranscribeResult,
} from './types'

// The server gives up at 120 seconds. The client waits longer, then lets go,
// so a reply is never waited on forever.
const TIMEOUT_MS = 150_000

const REFUSAL_REASONS: readonly RefusalReason[] = [
  'NOT_IN_HISTORY',
  'NOTHING_RETRIEVED',
  'INVALID_MODEL_OUTPUT',
]

const UNREADABLE: Failure = { kind: 'unreadable' }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isText(value: unknown): value is string {
  return typeof value === 'string'
}

function isTextOrNull(value: unknown): value is string | null {
  return value === null || isText(value)
}

function isId(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

function isOneOf<T extends string>(value: unknown, values: readonly T[]): value is T {
  return isText(value) && values.includes(value as T)
}

// What a call brings to a request: its headers as a record, so that the one
// holding the token is set beside them.
interface Init extends Omit<RequestInit, 'headers'> {
  headers?: Record<string, string>
}

// One request, carrying the token the page holds. It resolves to the JSON
// body, or to the failure that stopped it. A reply that says UNAUTHORIZED has
// shown the stored token worth nothing: the page stops holding it, and the
// call resolves to that error, whichever call it was.
async function request(path: string, { headers, ...init }: Init): Promise<{ body: unknown } | Failure> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS)
  try {
    const response = await fetch(path, {
      ...init,
      headers: { ...authorization(), ...headers },
      signal: controller.signal,
    })
    let body: unknown
    try {
      body = await response.json()
    } catch {
      return controller.signal.aborted ? { kind: 'timeout' } : UNREADABLE
    }
    const refusal = unauthorized(body)
    if (refusal !== null) {
      dropToken()
      return refusal
    }
    return { body }
  } catch {
    return controller.signal.aborted ? { kind: 'timeout' } : { kind: 'network' }
  } finally {
    clearTimeout(timer)
  }
}

// A reply that says UNAUTHORIZED, as the failure the call resolves to. The code
// is what is stood on: a message that is not text comes back as none.
function unauthorized(body: unknown): Failure | null {
  if (!isRecord(body) || !isRecord(body.error) || body.error.code !== 'UNAUTHORIZED') return null
  return { kind: 'error', code: 'UNAUTHORIZED', message: isText(body.error.message) ? body.error.message : '' }
}

function citation(value: unknown): Citation | null {
  if (!isRecord(value)) return null
  const { chatId, chatName, messageId, sentAt, sender, excerpt, source, sourceLabel } = value
  if (!isId(chatId) || !isId(messageId)) return null
  if (!isTextOrNull(chatName) || !isTextOrNull(sentAt)) return null
  if (!isText(sender) || !isText(excerpt)) return null
  if (!isText(source) || !isText(sourceLabel)) return null
  return { chatId, chatName, messageId, sentAt, sender, excerpt, source, sourceLabel }
}

function modelInfo(value: unknown): ModelInfo | null {
  if (!isRecord(value)) return null
  const { kind, name } = value
  if (!isOneOf<ModelInfo['kind']>(kind, ['local', 'cloud']) || !isText(name)) return null
  return { kind, name }
}

// The cloud as health reports it. A reply that says READY and does not name
// the model and the host cannot be read: the page has nothing to call it.
function cloudHealth(value: unknown): CloudHealth | null {
  if (!isRecord(value)) return null
  const { state, model, host, missing } = value
  if (!isOneOf<CloudState>(state, ['OFF', 'NOT_READY', 'READY'])) return null
  if (!isTextOrNull(model) || !isTextOrNull(host)) return null
  if (!Array.isArray(missing) || !missing.every(isText)) return null
  if (state === 'READY') {
    return isText(model) && isText(host) ? { state, model, host, missing: [...missing] } : null
  }
  return { state, model, host, missing: [...missing] }
}

// The speech as health reports it: set up or not, and the language in force.
function speechHealth(value: unknown): SpeechHealth | null {
  if (!isRecord(value)) return null
  const { state, language } = value
  if (!isOneOf<SpeechState>(state, ['OFF', 'NOT_READY', 'READY'])) return null
  if (!isTextOrNull(language)) return null
  return { state, language }
}

// The reading as health reports it: set up or not, said by the state alone.
function ttsHealth(value: unknown): { state: TtsState } | null {
  if (!isRecord(value)) return null
  const { state } = value
  if (!isOneOf<TtsState>(state, ['OFF', 'NOT_READY', 'READY', 'FAILED'])) return null
  if (Object.keys(value).length !== 1) return null
  return { state }
}

function answerReply(body: unknown): AnswerReply | ApiError | null {
  if (!isRecord(body)) return null
  const { error, status, model, answer, refusal } = body
  if (isRecord(error)) {
    const { code, message } = error
    return isText(code) && isText(message) ? { error: { code, message } } : null
  }
  if (status === 'ANSWERED') {
    const checkedModel = modelInfo(model)
    if (!isRecord(answer) || !isText(answer.text) || !Array.isArray(answer.citations)) return null
    if (checkedModel === null) return null
    const citations: Citation[] = []
    for (const item of answer.citations) {
      const checked = citation(item)
      if (checked === null) return null
      citations.push(checked)
    }
    return { status, model: checkedModel, answer: { text: answer.text, citations } }
  }
  if (status === 'REFUSED') {
    if (!isRecord(refusal)) return null
    const { reason, text } = refusal
    if (!isOneOf(reason, REFUSAL_REASONS)) return null
    if (!isText(text)) return null
    return { status, refusal: { reason, text } }
  }
  return null
}

function healthReply(body: unknown): HealthReply | null {
  if (!isRecord(body) || !isRecord(body.ollama) || !isRecord(body.graph)) return null
  const cloud = cloudHealth(body.cloud)
  if (cloud === null) return null
  // A reply of an older server carries no speech, which is read as none; one
  // that carries a speech the page does not know cannot be read at all. The
  // reading is the same: none is no button, and a shape unknown is no reply.
  let speech: SpeechHealth | undefined
  if (body.speech !== undefined) {
    const checked = speechHealth(body.speech)
    if (checked === null) return null
    speech = checked
  }
  let tts: { state: TtsState } | undefined
  if (body.tts !== undefined) {
    const checked = ttsHealth(body.tts)
    if (checked === null) return null
    tts = checked
  }
  const { status, version } = body
  const { state, missingModels } = body.ollama
  const { state: graphState, storageForm } = body.graph
  if (status !== 'OK' && status !== 'DEGRADED') return null
  if (!isText(version)) return null
  if (!isOneOf<OllamaState>(state, ['REACHABLE', 'UNREACHABLE', 'MISSING_MODELS'])) return null
  if (!Array.isArray(missingModels) || !missingModels.every(isText)) return null
  if (!isOneOf<GraphState>(graphState, ['READY', 'UNAVAILABLE'])) return null
  if (!isTextOrNull(storageForm)) return null
  return {
    status,
    version,
    ollama: { state, missingModels: [...missingModels] },
    graph: { state: graphState, storageForm },
    cloud,
    speech,
    tts,
  }
}

// A question for the server, with the owner's tick on the cloud's box as it
// was: sent as `useCloud`, true or false, and kept nowhere.
export async function postQuestion(question: string, useCloud: boolean): Promise<AskResult> {
  const reply = await request('/api/answers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, useCloud }),
  })
  if (!('body' in reply)) return reply
  const checked = answerReply(reply.body)
  if (checked === null) return UNREADABLE
  if ('error' in checked) return { kind: 'error', code: checked.error.code, message: checked.error.message }
  if (checked.status === 'ANSWERED') return { kind: 'answered', model: checked.model, answer: checked.answer }
  return { kind: 'refused', refusal: checked.refusal }
}

// A recording goes to the one route that takes audio, as WAV and nothing
// else. The answer is the draft the owner reads in the field, or the failure
// that stopped it: never a throw, and the blob is the caller's to drop once
// the request is made.
export async function postAudio(audio: Blob): Promise<TranscribeResult> {
  const reply = await request('/api/transcriptions', {
    method: 'POST',
    headers: { 'Content-Type': 'audio/wav' },
    body: audio,
  })
  if (!('body' in reply)) return reply
  const { body } = reply
  if (isRecord(body) && isText(body.text)) return { kind: 'text', text: body.text }
  if (isRecord(body) && isRecord(body.error)) {
    const { code, message } = body.error
    if (isText(code) && isText(message)) return { kind: 'error', code, message }
  }
  return UNREADABLE
}

export async function checkHealth(): Promise<HealthResult> {
  const reply = await request('/api/health', { method: 'GET' })
  if (!('body' in reply)) return reply
  const health = healthReply(reply.body)
  return health === null ? UNREADABLE : { kind: 'health', health }
}

// An answer's text goes to the route that reads it aloud, and comes back as
// the audio the page holds in memory: one Blob, made from the reply's bytes,
// the caller's to drop once the playback is over. It is the page's own
// request, because the one the page shares reads JSON and gives no bytes
// away. The caller's signal is its press: letting go is a value, and the
// wait stops with it. A reply that says UNAUTHORIZED has shown the stored
// token worth nothing, and the page stops holding it, as on every call.
export async function postSpeech(text: string, signal: AbortSignal): Promise<SpeechResult> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS)
  const onAbort = () => controller.abort()
  signal.addEventListener('abort', onAbort)
  const cancelled = (): SpeechResult => (signal.aborted ? { kind: 'cancelled' } : UNREADABLE)
  try {
    const response = await fetch('/api/speech', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authorization() },
      body: JSON.stringify({ text }),
      signal: controller.signal,
    })
    const type = response.headers.get('content-type')?.split(';')[0]?.trim().toLowerCase()
    if (response.status === 200) {
      if (type !== 'audio/wav') return UNREADABLE
      const blob = await response.blob()
      return { kind: 'audio', blob }
    }
    let body: unknown
    try {
      body = await response.json()
    } catch {
      return cancelled()
    }
    const refusal = unauthorized(body)
    if (refusal !== null) {
      dropToken()
      return refusal
    }
    if (isRecord(body) && isRecord(body.error) && isText(body.error.code) && isText(body.error.message)) {
      return { kind: 'error', code: body.error.code, message: body.error.message }
    }
    return UNREADABLE
  } catch {
    if (signal.aborted) return { kind: 'cancelled' }
    return controller.signal.aborted ? { kind: 'timeout' } : { kind: 'network' }
  } finally {
    signal.removeEventListener('abort', onAbort)
    clearTimeout(timer)
  }
}
