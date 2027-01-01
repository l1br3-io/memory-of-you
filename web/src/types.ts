// The shapes the API sends, as its contract has them, and the outcomes the
// client resolves to. A reply from the wire is untrusted until api.ts has
// checked it; what these types name is a checked reply.

export type RefusalReason = 'NOT_IN_HISTORY' | 'NOTHING_RETRIEVED' | 'INVALID_MODEL_OUTPUT'

// One message an answer rests on. `chatName` and `sentAt` are null when the
// message has neither. The text fields hold what other people wrote.
// `source` is the id of the source the message came from, and `sourceLabel`
// what a person reads for it; the page keeps no table of its own.
export interface Citation {
  chatId: number
  chatName: string | null
  messageId: number
  sentAt: string | null
  sender: string
  excerpt: string
  source: string
  sourceLabel: string
}

export interface AnswerBody {
  // Model output. Text, never markup.
  text: string
  citations: Citation[]
}

export interface Refusal {
  reason: RefusalReason
  // The server's own sentence. Nothing of the model's is shown.
  text: string
}

// Which model answered: the one on this machine, or the cloud model the owner
// ticked for this question.
export interface ModelInfo {
  kind: 'local' | 'cloud'
  name: string
}

// The two success shapes of POST /api/answers, told apart by `status`.
export interface Answered {
  status: 'ANSWERED'
  model: ModelInfo
  answer: AnswerBody
}

export interface Refused {
  status: 'REFUSED'
  refusal: Refusal
}

export type AnswerReply = Answered | Refused

// The one shape of every failure the API answers with.
export interface ApiError {
  error: { code: string; message: string }
}

export type OllamaState = 'REACHABLE' | 'UNREACHABLE' | 'MISSING_MODELS'
export type GraphState = 'READY' | 'UNAVAILABLE'
export type CloudState = 'OFF' | 'NOT_READY' | 'READY'

// The cloud as health reports it. READY names the model and the host a ticked
// question goes to; the other two may not, and NOT_READY says what is missing.
export type CloudHealth =
  | { state: 'OFF' | 'NOT_READY'; model: string | null; host: string | null; missing: string[] }
  | { state: 'READY'; model: string; host: string; missing: string[] }

// The cloud a tick can have: health said it is ready, and named it.
export interface ReadyCloud {
  model: string
  host: string
}

export type SpeechState = 'OFF' | 'NOT_READY' | 'READY'

// Speech as health reports it: set up or not, and the language in force.
// language is null while the model detects. The field is missing from the
// reply of an older server, which the page reads as no microphone.
export interface SpeechHealth {
  state: SpeechState
  language: string | null
}

// The reading as health reports it: set up or not, said by the state alone.
// FAILED says the files are there and the last run did not; the page keeps
// its button, whose next press tries again. The field is missing from the
// reply of an older server, which the page reads as no button.
export type TtsState = 'OFF' | 'NOT_READY' | 'READY' | 'FAILED'

interface HealthBody {
  version: string
  ollama: { state: OllamaState; missingModels: string[] }
  // storageForm is null when the graph did not open.
  graph: { state: GraphState; storageForm: string | null }
  // Reported as it is, and never part of what decides status.
  cloud: CloudHealth
  speech?: SpeechHealth
  tts?: { state: TtsState }
}

// GET /api/health, always 200. DEGRADED when Ollama is not REACHABLE or the
// graph is not READY.
export interface Healthy extends HealthBody {
  status: 'OK'
}

export interface Degraded extends HealthBody {
  status: 'DEGRADED'
}

export type HealthReply = Healthy | Degraded

// What the client resolves to. It never throws and never rejects: a failure
// is a value too, so the page can show every outcome.
//   error       the server's envelope
//   network     the request never reached the server
//   timeout     no reply within the client's limit
//   unreadable  a reply that is not a shape the page knows
export type Failure =
  | { kind: 'error'; code: string; message: string }
  | { kind: 'network' }
  | { kind: 'timeout' }
  | { kind: 'unreadable' }

export type AskResult =
  | { kind: 'answered'; model: ModelInfo; answer: AnswerBody }
  | { kind: 'refused'; refusal: Refusal }
  | Failure

// What a transcription resolves to: the draft, or the failure that stopped it.
export type TranscribeResult = { kind: 'text'; text: string } | Failure

// What a reading resolves to: the answer's words as audio the page holds in
// memory, the press taken back while the request ran, or the failure that
// stopped it. The blob is the caller's to drop once the playback is over.
export type SpeechResult =
  | { kind: 'audio'; blob: Blob }
  | { kind: 'cancelled' }
  | Failure

export type HealthResult = { kind: 'health'; health: HealthReply } | Failure
