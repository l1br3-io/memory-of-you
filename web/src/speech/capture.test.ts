// Premise 4: the test environment has no microphone and no audio graph.
// Decision 13 stands on this: `capture.ts` is the one file that touches
// either, and every test of the page runs on a fake passed into the hook.
// If a build of jsdom grows them, the premise is dropped, not the fake.
//
// What a real browser does with capture.ts is not proven here and is a note
// for the owner. Tested is the mapping of a failure to a problem, which the
// hook says in words.

import { problemOf } from './capture'

describe('premises: what jsdom gives the tests', () => {
  test('navigator.mediaDevices is undefined and so is globalThis.AudioContext', () => {
    expect(navigator.mediaDevices).toBeUndefined()
    expect(globalThis.AudioContext).toBeUndefined()
  })
})

describe('the problems of a capture', () => {
  test.each([
    ['NotAllowedError', 'denied'],
    ['NotFoundError', 'no-device'],
    ['AbortError', 'failed'],
  ] as const)('a DOMException named %s is %s', (name, expected) => {
    expect(problemOf(new DOMException('the browser said', name))).toBe(expected)
  })

  test('a failure the browser did not name is failed', () => {
    expect(problemOf(new Error('anything at all'))).toBe('failed')
    expect(problemOf(undefined)).toBe('failed')
  })

  test('the plain-HTTP case is said as it is', () => {
    expect(problemOf('unsupported')).toBe('unsupported')
  })
})
