// Premise 7: jsdom neither plays nor throws, and makes no Blob URL the page
// could use. The playback module is built on this: its tests give it an
// element and the two URL functions of their own, and nothing of it runs
// here as a browser would. The report of the unimplemented method lands on
// the run log (the virtual console's forward target is bound before a test
// runs), where it is a reading of this build and not a test's assertion.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

describe('the audio element as the test environment gives it', () => {
  it('is defined', () => {
    expect(typeof Audio).toBe('function')
  })

  it('play() returns undefined and throws nothing', () => {
    const audio = new Audio()
    let played: unknown = 'not called'
    expect(() => {
      played = audio.play()
    }).not.toThrow()
    expect(played).toBeUndefined()
  })

  it('pause() returns undefined and throws nothing', () => {
    const audio = new Audio()
    let paused: unknown = 'not called'
    expect(() => {
      paused = audio.pause()
    }).not.toThrow()
    expect(paused).toBeUndefined()
  })

  it('makes no Blob URL of a Blob of this environment', () => {
    // The environment carries a createObjectURL of its own, but it cannot
    // read the bytes of a jsdom Blob and throws instead. Nothing here makes
    // a usable Blob URL, so the playback tests define their own pair.
    const blob = new Blob(['one frame'], { type: 'text/plain' })
    expect(() => URL.createObjectURL(blob)).toThrow()
  })
})

// The playback on a Blob the test holds, with the two URL functions of the
// test's own and an element it holds: what the environment gives is
// unusable here, as the premise above shows.

import { playBlob } from './playback'

class FakeAudio {
  src = ''
  played = 0
  paused = 0
  playResult: Promise<void> | undefined = Promise.resolve()
  private listeners: Record<string, (() => void)[]> = {}

  addEventListener(name: string, listener: () => void): void {
    ;(this.listeners[name] ??= []).push(listener)
  }

  emit(name: string): void {
    for (const listener of this.listeners[name] ?? []) listener()
  }

  play(): Promise<void> | undefined {
    this.played += 1
    return this.playResult
  }

  pause(): void {
    this.paused += 1
  }
}

describe('playBlob', () => {
  const made: string[] = []
  const revoked: string[] = []
  let nextUrl = 1

  beforeEach(() => {
    URL.createObjectURL = vi.fn((blob: Blob) => {
      made.push(String(blob.size))
      return `blob:test-${nextUrl}`
    }) as typeof URL.createObjectURL
    URL.revokeObjectURL = vi.fn((url: string) => {
      revoked.push(url)
    }) as typeof URL.revokeObjectURL
    nextUrl = 1
    made.length = 0
    revoked.length = 0
  })

  afterEach(() => {
    const url = URL as unknown as Record<string, unknown>
    delete url.createObjectURL
    delete url.revokeObjectURL
  })

  function anElement(): FakeAudio {
    return new FakeAudio()
  }

  it('makes one URL for the Blob, sets it as the source, and calls play()', async () => {
    const element = anElement()
    const blob = new Blob(['one frame'], { type: 'audio/wav' })

    const player = playBlob(blob, () => element as unknown as HTMLAudioElement)
    await player.started

    expect(made).toEqual(['9']) // the Blob's size, once
    expect(element.src).toBe('blob:test-1')
    expect(element.played).toBe(1)
    expect(revoked).toEqual([]) // never while the audio plays
  })

  it('revokes the URL once at the end of the audio, and done is resolved', async () => {
    const element = anElement()
    const player = playBlob(new Blob(['x']), () => element as unknown as HTMLAudioElement)
    await player.started

    element.emit('ended')
    await expect(player.done).resolves.toBeUndefined()
    expect(revoked).toEqual(['blob:test-1'])

    element.emit('ended') // a second end changes nothing
    expect(revoked).toEqual(['blob:test-1'])
  })

  it('a stop pauses the element, drops its source, revokes once, and resolves done', async () => {
    const element = anElement()
    const player = playBlob(new Blob(['x']), () => element as unknown as HTMLAudioElement)
    await player.started

    player.stop()

    expect(element.paused).toBe(1)
    expect(element.src).toBe('')
    expect(revoked).toEqual(['blob:test-1'])
    await expect(player.done).resolves.toBeUndefined()

    element.emit('ended') // an end after the stop changes nothing
    expect(revoked).toEqual(['blob:test-1'])
    expect(element.paused).toBe(1)
  })

  it('a play that rejects is reported by started, revokes the URL, and resolves done', async () => {
    const element = anElement()
    element.playResult = Promise.reject(new Error('the browser refused'))
    const player = playBlob(new Blob(['x']), () => element as unknown as HTMLAudioElement)

    await expect(player.started).rejects.toThrow('the browser refused')
    await expect(player.done).resolves.toBeUndefined()
    expect(revoked).toEqual(['blob:test-1'])
    expect(element.played).toBe(1)
  })

  it('a play that returns nothing is taken as started', async () => {
    const element = anElement()
    element.playResult = undefined
    const player = playBlob(new Blob(['x']), () => element as unknown as HTMLAudioElement)

    await expect(player.started).resolves.toBeUndefined()
    expect(element.played).toBe(1)
    expect(revoked).toEqual([])
  })
})
