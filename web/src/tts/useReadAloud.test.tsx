// The hook on a post and a play the tests pass in, as useDictation runs on
// a fake capture: nothing here touches the network or an audio element,
// and nothing is written to storage.

import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { useReadAloud } from './useReadAloud'
import type { Player } from './playback'
import type { SpeechResult } from '../types'

const TEXT = 'the answer as it is shown'
const REFUSED = 'The browser did not let the page play. Press again.'
const FAILED = 'The answer could not be read aloud. Try again.'
const TOO_LONG = 'This answer is too long to read aloud.'
const UNAUTHORIZED_RESULT: SpeechResult = {
  kind: 'error',
  code: 'UNAUTHORIZED',
  message: 'The request carries no valid caller token.',
}
const A_BLOB = new Blob(['frames'], { type: 'audio/wav' })
const AUDIO_RESULT: SpeechResult = { kind: 'audio', blob: A_BLOB }

// The microtasks of one hop: a settled promise continuation.
async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
  })
}

class FakePlayer implements Player {
  started: Promise<void>
  done: Promise<void>
  stopped = 0
  private refuseStarted: ((reason: unknown) => void) | null = null
  private resolveStarted: (() => void) | null = null
  private settleDone: (() => void) | null = null

  constructor() {
    // Held: neither started nor done settles until the test moves them.
    this.started = new Promise((resolve, reject) => {
      this.resolveStarted = () => resolve()
      this.refuseStarted = () => reject(new Error('the browser refused'))
    })
    this.done = new Promise((resolve) => {
      this.settleDone = resolve
    })
  }

  startSucceeds(): void {
    this.resolveStarted?.()
  }

  startFails(): void {
    this.refuseStarted?.(new Error('the browser refused'))
  }

  end(): void {
    this.settleDone?.()
  }

  stop(): void {
    this.stopped += 1
    this.settleDone?.()
  }
}

// A post the test releases by hand, so a result can arrive after a newer
// press.
function heldPost(): {
  post: ReturnType<typeof vi.fn>
  resolve: (result: SpeechResult) => void
  signals: AbortSignal[]
} {
  const signals: AbortSignal[] = []
  const held: { resolve: (result: SpeechResult) => void } = { resolve: () => {} }
  const post = vi.fn(
    (_text: string, signal: AbortSignal) =>
      new Promise<SpeechResult>((resolve) => {
        signals.push(signal)
        held.resolve = resolve
      }),
  )
  return { post, resolve: (result: SpeechResult) => held.resolve(result), signals }
}

function aHook({
  post,
  play = vi.fn(() => new FakePlayer()),
  onUnauthorized = vi.fn(),
}: {
  post: ReturnType<typeof vi.fn>
  play?: ReturnType<typeof vi.fn>
  onUnauthorized?: ReturnType<typeof vi.fn>
}) {
  return renderHook(() =>
    useReadAloud({
      post: post as unknown as typeof import('../api').postSpeech,
      play: play as unknown as typeof import('./playback').playBlob,
      onUnauthorized: onUnauthorized as () => void,
    }),
  )
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useReadAloud', () => {
  test('a press from idle makes it loading and posts the text with its own signal', async () => {
    const { post } = heldPost()
    const hook = aHook({ post })

    act(() => {
      hook.result.current.toggle(TEXT)
    })

    expect(hook.result.current.state).toBe('loading')
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0][0]).toBe(TEXT)
  })

  test('an audio result plays the blob, and the state is playing when started settles', async () => {
    const { post, resolve } = heldPost()
    const player = new FakePlayer()
    const play = vi.fn((_blob: Blob) => player)
    const hook = aHook({ post, play })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()

    act(() => {
      resolve(AUDIO_RESULT)
    })
    await settle()
    expect(play).toHaveBeenCalledTimes(1)
    expect(play.mock.calls[0][0]).toBe(A_BLOB)
    expect(hook.result.current.state).toBe('loading') // not yet begun

    act(() => {
      player.startSucceeds()
    })
    await settle()
    expect(hook.result.current.state).toBe('playing')
    expect(hook.result.current.problem).toBeNull()
  })

  test('a started that rejects says refused and returns to idle', async () => {
    const { post, resolve } = heldPost()
    const player = new FakePlayer()
    const play = vi.fn(() => player)
    const hook = aHook({ post, play })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()
    act(() => {
      resolve(AUDIO_RESULT)
    })
    await settle()

    act(() => {
      player.startFails()
    })
    await settle()

    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBe(REFUSED)
  })

  test('the end of the audio returns it to idle with no problem', async () => {
    const { post, resolve } = heldPost()
    const player = new FakePlayer()
    const play = vi.fn(() => player)
    const hook = aHook({ post, play })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()
    act(() => {
      resolve(AUDIO_RESULT)
    })
    await settle()
    act(() => {
      player.startSucceeds()
    })
    await settle()
    expect(hook.result.current.state).toBe('playing')

    act(() => {
      player.end()
    })
    await settle()

    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBeNull()
  })

  test('a press while loading lets the request go and returns to idle, and what follows changes nothing', async () => {
    const { post, resolve, signals } = heldPost()
    const hook = aHook({ post })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    expect(hook.result.current.state).toBe('loading')

    act(() => {
      hook.result.current.toggle('another answer')
    })

    expect(hook.result.current.state).toBe('idle')
    expect(signals[0].aborted).toBe(true)
    expect(post).toHaveBeenCalledTimes(1) // the second press is not a request

    act(() => {
      resolve(AUDIO_RESULT) // what follows its cancellation
    })
    await settle()

    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBeNull()
  })

  test('a press while playing stops the audio and returns to idle', async () => {
    const { post, resolve } = heldPost()
    const player = new FakePlayer()
    const play = vi.fn(() => player)
    const hook = aHook({ post, play })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()
    act(() => {
      resolve(AUDIO_RESULT)
    })
    await settle()
    act(() => {
      player.startSucceeds()
    })
    await settle()
    expect(hook.result.current.state).toBe('playing')

    act(() => {
      hook.result.current.toggle(TEXT)
    })

    expect(player.stopped).toBe(1)
    expect(hook.result.current.state).toBe('idle')
  })

  test.each([
    ['a VALIDATION_ERROR envelope', { kind: 'error', code: 'VALIDATION_ERROR', message: 'The request is not valid.' } as SpeechResult, TOO_LONG],
    ['another envelope', { kind: 'error', code: 'TTS_FAILED', message: 'Reading aloud failed. The server log says why.' } as SpeechResult, FAILED],
    ['a network failure', { kind: 'network' } as SpeechResult, FAILED],
    ['a timeout', { kind: 'timeout' } as SpeechResult, FAILED],
    ['an unreadable reply', { kind: 'unreadable' } as SpeechResult, FAILED],
  ])('%s is said in its sentence and stays until the next press', async (_case, result, sentence) => {
    const post = vi.fn(() => Promise.resolve(result))
    const hook = aHook({ post })

    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()

    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBe(sentence)

    // The next press is a new one: the problem goes, and the state is
    // loading again.
    const { post: nextPost } = heldPost()
    hook.rerender({
      post: nextPost as unknown as typeof import('../api').postSpeech,
      play: vi.fn(() => new FakePlayer()) as unknown as typeof import('./playback').playBlob,
      onUnauthorized: () => {},
    })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    expect(hook.result.current.problem).toBeNull()
    expect(hook.result.current.state).toBe('loading')
  })

  test('a reply that says UNAUTHORIZED is no problem: idle, nothing shown, and the page told once', async () => {
    const onUnauthorized = vi.fn()
    const post = vi.fn(() => Promise.resolve(UNAUTHORIZED_RESULT))
    const hook = aHook({ post, onUnauthorized })

    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()

    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBeNull()
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
  })

  test('a result that arrives after a newer press is ignored', async () => {
    const { post, resolve } = heldPost()
    const onUnauthorized = vi.fn()
    const hook = aHook({ post, onUnauthorized })
    act(() => {
      hook.result.current.toggle(TEXT)
    })

    act(() => {
      hook.result.current.toggle(TEXT) // a newer press: loading to idle
    })
    act(() => {
      resolve(UNAUTHORIZED_RESULT) // the older request settling last
    })
    await settle()

    expect(onUnauthorized).not.toHaveBeenCalled()
    expect(hook.result.current.state).toBe('idle')
    expect(hook.result.current.problem).toBeNull()
  })

  test('the hook going away while the request runs aborts it, and writes nothing to storage', async () => {
    const { post, signals } = heldPost()
    const hook = aHook({ post })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()

    hook.unmount()

    expect(signals[0].aborted).toBe(true)
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })

  test('the hook going away while the play is in flight stops the audio', async () => {
    const { post, resolve } = heldPost()
    const player = new FakePlayer()
    const play = vi.fn(() => player)
    const hook = aHook({ post, play })
    act(() => {
      hook.result.current.toggle(TEXT)
    })
    await settle()
    act(() => {
      resolve(AUDIO_RESULT) // the play is held: neither started nor done
    })
    await settle()

    hook.unmount()

    expect(player.stopped).toBe(1)
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })
})
