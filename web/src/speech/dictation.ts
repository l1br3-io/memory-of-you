// Dictation as its own state machine, owned by the field (decision 12):
// idle, starting while the browser prompt is open, recording, transcribing,
// and back to idle. The capture is passed in (decision 13), so every test
// runs on a fake; the one file that touches getUserMedia and AudioContext is
// capture.ts. Nothing a recording holds outlives its request, and nothing of
// it is written to storage.

import { useEffect, useRef, useState } from 'react'

import { postAudio } from '../api'

// The recording stops itself after a minute, as the owner press would
// (decision 14). No silence detection in this module.
export const RECORD_MS = 60_000

// A WAV of the contract with no frame in it is the 44-byte header and
// nothing else: such a recording is dropped, and not sent.
const HEADER_BYTES = 44

export type DictationState = 'idle' | 'starting' | 'recording' | 'transcribing'

// What the capture hands back: the one thing the hook asks of it, the WAV of
// the recording when it stops. capture.ts is what makes a real one.
export interface Recorder {
  stop(): Promise<Blob>
}

export type Capture = () => Promise<Recorder>

// The sentences of Behaviour 15: a refusal to speak is said in words, and
// nothing is sent in any of them.
const SENTENCES: Record<string, string> = {
  denied: 'The browser did not allow the microphone. Allow it for this page and try again.',
  'no-device': 'No microphone was found.',
  unsupported: 'This page cannot reach a microphone over plain HTTP. Open it through localhost or HTTPS.',
  failed: 'The microphone could not be used. Try again.',
}

// The page own sentences for a request that did not end in a draft. The
// message of an envelope is shown as the server said it.
const NETWORK = 'The server could not be reached. Try again.'
const TIMEOUT = 'The server took too long. Try again.'
const UNREADABLE = 'The server said something the page could not read. Try again.'

export interface Dictation {
  state: DictationState
  // In words, whatever the source: the capture refusal, the envelope, or the
  // page own sentence. It stays until the next press.
  problem: string | null
  // The draft of the latest reply, for the field to hold. Rendered nowhere
  // here.
  text: string | null
  toggle: () => void
}

export function useDictation({ capture }: { capture: Capture }): Dictation {
  const [state, setState] = useState<DictationState>('idle')
  const [problem, setProblem] = useState<string | null>(null)
  const [text, setText] = useState<string | null>(null)
  // Each press takes a number. What arrives after a later press belongs to
  // nobody: a recorder is stopped at once, a reply is ignored.
  const press = useRef(0)
  const held = useRef<Recorder | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  function clearTimer(): void {
    if (timer.current !== null) {
      clearTimeout(timer.current)
      timer.current = null
    }
  }

  // The recording leaves through here on every way out: the press, the 60th
  // second, or the page going away. The tracks and the context are capture
  // stop() own to close.
  async function stopTheRecording(): Promise<void> {
    const recorder = held.current
    if (recorder === null) return
    held.current = null
    clearTimer()
    setState('transcribing')
    const recording = await recorder.stop()
    if (recording.size <= HEADER_BYTES) {
      setState('idle')
      return
    }
    const reply = await postAudio(recording)
    // The recording is dropped once the request is made: it lives in this
    // scope, which ends here, and nowhere else.
    if (reply.kind === 'text') {
      setText(reply.text)
      setState('idle')
      return
    }
    setState('idle')
    setProblem(
      reply.kind === 'error'
        ? reply.message
        : reply.kind === 'network'
          ? NETWORK
          : reply.kind === 'timeout'
            ? TIMEOUT
            : UNREADABLE,
    )
  }

  async function arrived(at: number, pending: Promise<Recorder>): Promise<void> {
    let recorder: Recorder
    try {
      recorder = await pending
    } catch (refused) {
      if (press.current !== at) return
      setState('idle')
      setProblem(SENTENCES[String(refused)] ?? SENTENCES.failed)
      return
    }
    if (press.current !== at) {
      // The prompt was cancelled while it was open: the recorder is stopped
      // at once and what it holds is dropped.
      await recorder.stop()
      return
    }
    held.current = recorder
    setState('recording')
    timer.current = setTimeout(() => {
      void stopTheRecording()
    }, RECORD_MS)
  }

  // The page going away is a way out: nothing keeps recording after it.
  useEffect(
    () => () => {
      clearTimer()
      const recorder = held.current
      held.current = null
      if (recorder !== null) void recorder.stop()
    },
    [],
  )

  function toggle(): void {
    if (state === 'transcribing') return
    setProblem(null) // a problem goes at the next press
    if (state === 'idle') {
      press.current += 1
      setState('starting')
      void arrived(press.current, capture())
      return
    }
    if (state === 'starting') {
      // The prompt is cancelled; a recorder that arrives later is dropped.
      press.current += 1
      setState('idle')
      return
    }
    void stopTheRecording()
  }

  return { state, problem, text, toggle }
}
