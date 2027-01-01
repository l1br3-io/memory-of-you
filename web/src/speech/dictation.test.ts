// The dictation hook on a capture the tests pass in (decision 13): a fake
// recorder the test holds, and the fetch the page's client makes, stubbed as
// api.test.ts stubs it. Nothing here touches a microphone, and nothing of a
// recording is kept after its request.

import { renderHook, act } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

import { RECORD_MS, useDictation } from './dictation'
import type { Recorder } from './dictation'

const A_WAV = new Blob([new Uint8Array(46)], { type: 'audio/wav' }) // a frame in it
const EMPTY_WAV = new Blob([new Uint8Array(44)], { type: 'audio/wav' }) // the header and no frame

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const fetchMock = vi.fn<typeof fetch>()

class FakeRecorder implements Recorder {
  stopped = 0
  readonly recording: Blob
  readonly error: unknown

  constructor(recording: Blob = A_WAV, error: unknown = null) {
    this.recording = recording
    this.error = error
  }

  stop(): Promise<Blob> {
    this.stopped += 1
    if (this.error !== null) return Promise.reject(this.error)
    return Promise.resolve(this.recording)
  }
}

// A capture the test releases by hand: the browser prompt held open. The
// release is read at call time, so the one the executor binds is the one
// the test calls.
function heldCapture(): {
  capture: () => Promise<Recorder>
  release: (recorder: Recorder) => void
} {
  const held: { release: (recorder: Recorder) => void } = { release: () => {} }
  const capture = vi.fn(
    () =>
      new Promise<Recorder>((resolve) => {
        held.release = resolve
      }),
  )
  return { capture, release: (recorder: Recorder) => held.release(recorder) }
}

// The microtasks of one hop: a settled promise continuation.
async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
  })
}

// A hook already recording, on a recorder the test holds.
async function recording(capture: () => Promise<Recorder>) {
  const { result } = renderHook(() => useDictation({ capture }))
  act(() => {
    result.current.toggle()
  })
  await settle()
  return { result }
}

beforeEach(() => {
  fetchMock.mockResolvedValue(jsonResponse({ text: 'a spoken question' }))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  sessionStorage.clear()
  localStorage.clear()
})

describe('useDictation', () => {
  test('idle at first, and a press from idle calls the capture in that same call', () => {
    const capture = vi.fn(() => Promise.resolve(new FakeRecorder()))
    const { result } = renderHook(() => useDictation({ capture }))

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBeNull()
    expect(result.current.text).toBeNull()

    act(() => {
      result.current.toggle()
    })

    expect(capture).toHaveBeenCalledTimes(1)
    expect(result.current.state).toBe('starting')
  })

  test('settled with a recorder, the state is recording', async () => {
    const capture = vi.fn(() => Promise.resolve(new FakeRecorder()))
    const { result } = await recording(capture)

    expect(result.current.state).toBe('recording')
  })

  test('a press on a recording stops it, and the state is transcribing until the reply settles', async () => {
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })

    expect(recorder.stopped).toBe(1)
    expect(result.current.state).toBe('transcribing')

    await settle()

    expect(result.current.state).toBe('idle')
    expect(result.current.text).toBe('a spoken question')
    expect(result.current.problem).toBeNull()
  })

  test('an envelope is a problem in the words of the server, and the state is idle again', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: 'SPEECH_NOT_CONFIGURED', message: 'Speech recognition is not set up.' } },
        503,
      ),
    )
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBe('Speech recognition is not set up.')
  })

  test('a request that cannot reach the server is a problem in the words of the page', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBe('The server could not be reached. Try again.')
  })

  test('a reply of no shape the page knows is a problem in the words of the page', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ no: 'text' }))
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBe('The server said something the page could not read. Try again.')
  })

  test('a reply that never comes is the timeout in the words of the page', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(
      (_path, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
        }),
    )
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150_000)
    })

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBe('The server took too long. Try again.')
  })

  test('a press while the prompt is open returns to idle, and a recorder that arrives after it is stopped at once and dropped', async () => {
    const { capture, release } = heldCapture()
    const recorder = new FakeRecorder()
    const { result } = renderHook(() => useDictation({ capture }))

    act(() => {
      result.current.toggle()
    })
    expect(result.current.state).toBe('starting')

    act(() => {
      result.current.toggle()
    })
    expect(result.current.state).toBe('idle')

    await act(async () => {
      release(recorder)
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(recorder.stopped).toBe(1) // stopped at once, what it holds dropped
    expect(fetchMock).not.toHaveBeenCalled()
    expect(result.current.state).toBe('idle')
  })

  test('a press while transcribing does nothing', async () => {
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })

    expect(result.current.state).toBe('transcribing')
    expect(recorder.stopped).toBe(1)

    await settle()
    expect(result.current.state).toBe('idle')
  })

  test('a recording stops itself at the 60th second, as a press would', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(() => new Promise(() => {})) // the request held
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = renderHook(() => useDictation({ capture }))
    act(() => {
      result.current.toggle()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(result.current.state).toBe('recording')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(RECORD_MS - 1)
    })
    expect(recorder.stopped).toBe(0) // a second early, nothing yet

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(recorder.stopped).toBe(1)
    expect(result.current.state).toBe('transcribing') // the reply never comes
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  test.each([
    ['denied', 'The browser did not allow the microphone. Allow it for this page and try again.'],
    ['no-device', 'No microphone was found.'],
    ['unsupported', 'This page cannot reach a microphone over plain HTTP. Open it through localhost or HTTPS.'],
    ['failed', 'The microphone could not be used. Try again.'],
  ] as const)('a capture that refuses with %s says it in words and sends nothing', async (name, sentence) => {
    const capture = vi.fn(() => Promise.reject(name))
    const { result } = renderHook(() => useDictation({ capture }))

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(result.current.state).toBe('idle')
    expect(result.current.problem).toBe(sentence)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  test('a problem stays until the next press', async () => {
    const capture = vi.fn(() => Promise.reject('denied'))
    const { result } = renderHook(() => useDictation({ capture }))
    act(() => {
      result.current.toggle()
    })
    await settle()
    const refused = result.current.problem
    expect(refused).not.toBeNull()

    const { release } = heldCapture()
    vi.mocked(capture).mockImplementation(() => new Promise<Recorder>(() => {}))
    act(() => {
      result.current.toggle()
    })

    expect(result.current.problem).toBeNull() // the press cleared it
    expect(result.current.state).toBe('starting')

    act(() => {
      result.current.toggle() // back to idle for the teardown
    })
    void release
  })

  test('a recording of no frame is dropped and not sent', async () => {
    const recorder = new FakeRecorder(EMPTY_WAV)
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(result.current.state).toBe('idle')
    expect(recorder.stopped).toBe(1)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(result.current.text).toBeNull()
  })

  test('nothing of the speech is in storage once the request is made', async () => {
    sessionStorage.setItem('moy-token', 'the token api-auth put there')
    const recorder = new FakeRecorder()
    const capture = vi.fn(() => Promise.resolve(recorder))
    const { result } = await recording(capture)

    act(() => {
      result.current.toggle()
    })
    await settle()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][1]?.body).toBe(recorder.recording) // sent once, and only there
    expect(sessionStorage.length).toBe(1) // the token alone, as api-auth left it
    expect(localStorage.length).toBe(0)
    expect(result.current.text).toBe('a spoken question')
  })
})
