// Reading aloud as its own state machine, owned by the view (decisions 5
// and 6): idle, loading while the WAV is fetched, playing, and back to
// idle. The request and the playback are passed in, so every test runs on
// fakes; the one file that touches an audio element and a Blob URL is
// playback.ts. The answer's words stay in memory and go nowhere else, and
// nothing here is written to storage.

import { useEffect, useRef, useState } from 'react'

import { postSpeech } from '../api'
import type { SpeechResult } from '../types'
import { playBlob, type Player } from './playback'

export type ReadAloudState = 'idle' | 'loading' | 'playing'

// The sentences of Behaviour 13, each said in words: a refusal to play, a
// failure on the way, and a text too long to read. One stays until the
// next press.
const SENTENCES = {
  refused: 'The browser did not let the page play. Press again.',
  failed: 'The answer could not be read aloud. Try again.',
  'too-long': 'This answer is too long to read aloud.',
} as const

// What a failure is called in words: the too-long sentence for the code the
// server answers on a text that cannot be read, and the failure sentence
// for everything else, the server's own message shown for none of them.
function problemOf(result: Exclude<SpeechResult, { kind: 'audio' } | { kind: 'cancelled' }>): string {
  if (result.kind === 'error' && result.code === 'VALIDATION_ERROR') return SENTENCES['too-long']
  return SENTENCES.failed
}

interface UseReadAloudArgs {
  post?: typeof postSpeech
  play?: typeof playBlob
  onUnauthorized: () => void
}

export function useReadAloud({ post = postSpeech, play = playBlob, onUnauthorized }: UseReadAloudArgs) {
  const [state, setState] = useState<ReadAloudState>('idle')
  const [problem, setProblem] = useState<string | null>(null)
  // Each press takes a number. What arrives after a later press belongs to
  // the past, and is ignored; the unmount aborts the request and stops the
  // audio, and nothing is kept of either.
  const latest = useRef(0)
  const controller = useRef<AbortController | null>(null)
  const player = useRef<Player | null>(null)

  useEffect(
    () => () => {
      controller.current?.abort()
      player.current?.stop()
    },
    [],
  )

  function forgetRequest(): void {
    controller.current = null
  }

  function toggle(text: string): void {
    latest.current += 1
    if (state === 'loading') {
      // The press takes the request back: it is aborted, and what follows
      // is ignored.
      controller.current?.abort()
      forgetRequest()
      setState('idle')
      return
    }
    if (state === 'playing') {
      player.current?.stop()
      player.current = null
      setState('idle')
      return
    }
    const number = latest.current
    const aborter = new AbortController()
    controller.current = aborter
    setProblem(null)
    setState('loading')
    void post(text, aborter.signal).then((result: SpeechResult) => {
      if (number !== latest.current) return // its press took it back already
      forgetRequest()
      if (result.kind === 'cancelled') return // idle, and nothing changes
      if (result.kind === 'audio') {
        const playing = play(result.blob)
        player.current = playing
        void playing.started.then(
          () => {
            if (number !== latest.current) return
            setState('playing')
          },
          () => {
            if (number !== latest.current) return
            setState('idle')
            setProblem(SENTENCES.refused)
          },
        )
        void playing.done.then(() => {
          if (number !== latest.current) return
          player.current = null
          setState('idle')
          setProblem(null)
        })
        return
      }
      if (result.kind === 'error' && result.code === 'UNAUTHORIZED') {
        // postSpeech has dropped the stored token already; the page is told,
        // and no sentence of this hook's is shown.
        setState('idle')
        onUnauthorized()
        return
      }
      setState('idle')
      setProblem(problemOf(result))
    })
  }

  return { state, problem, toggle }
}
