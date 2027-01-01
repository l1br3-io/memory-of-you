// Premise 4: the test environment has no microphone and no audio graph.
// Decision 13 stands on this: `capture.ts` is the one file that touches
// either, and every test of the page runs on a fake passed into the hook.
// If a build of jsdom grows them, the premise is dropped, not the fake.

describe('premises: what jsdom gives the tests', () => {
  test('navigator.mediaDevices is undefined and so is globalThis.AudioContext', () => {
    expect(navigator.mediaDevices).toBeUndefined()
    expect(globalThis.AudioContext).toBeUndefined()
  })
})
