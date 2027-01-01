// Premise 7: jsdom neither plays nor throws, and makes no Blob URL the page
// could use. The playback module is built on this: its tests give it an
// element and the two URL functions of their own, and nothing of it runs
// here as a browser would. The report of the unimplemented method lands on
// the run log (the virtual console's forward target is bound before a test
// runs), where it is a reading of this build and not a test's assertion.

import { describe, expect, it } from 'vitest'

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
