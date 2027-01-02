// The hook on a check the tests pass in, as useReadAloud runs on a fake post:
// nothing here touches the network. What one read of health leaves on the page
// is read from the hook's own result; the page's tests show each of these on
// the page.

import { act, renderHook } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'

import { checkHealth } from './api'
import { dependenciesOf, useHealth } from './health'
import type { CloudHealth, Degraded, HealthReply, HealthResult, Healthy } from './types'

// The dependencies as a healthy reply reports them, nothing offered.
const HEALTHY: Healthy = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
  cloud: { state: 'OFF', model: null, host: null, missing: [] },
  speech: { state: 'OFF', language: null },
  tts: { state: 'OFF' },
}

// A reply of an older server: no speech and no tts in it.
const OLDER_SERVER: HealthReply = {
  status: 'OK',
  version: '0.1.0',
  ollama: { state: 'REACHABLE', missingModels: [] },
  graph: { state: 'READY', storageForm: 'file' },
  cloud: { state: 'OFF', model: null, host: null, missing: [] },
}

// The cloud as health reports it, the two ways a test needs.
const CLOUD_READY: CloudHealth = { state: 'READY', model: 'cloud-model', host: 'cloud.example', missing: [] }
const CLOUD_NOT_READY: CloudHealth = {
  state: 'NOT_READY',
  model: 'cloud-model',
  host: 'cloud.example',
  missing: ['key'],
}

// A healthy reply with the parts a test changes.
function health(parts: Partial<Healthy>): HealthResult {
  return { kind: 'health', health: { ...HEALTHY, ...parts } }
}

// A reply that says the page's token is worth nothing.
const UNAUTHORIZED: HealthResult = {
  kind: 'error',
  code: 'UNAUTHORIZED',
  message: 'The request carries no valid caller token.',
}

// The microtasks of one hop: a settled promise continuation.
async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
  })
}

// The hook as the page holds it, on a check the test answers; unanswered, it
// gives a healthy reply, as the real one always gives a promise.
function mount(open: boolean, check = vi.fn<typeof checkHealth>().mockResolvedValue(health({}))) {
  const onUnauthorized = vi.fn()
  const view = renderHook(({ open }: { open: boolean }) => useHealth({ open, check, onUnauthorized }), {
    initialProps: { open },
  })
  return { check, onUnauthorized, ...view }
}

describe('what one read of health leaves on the page', () => {
  test('a healthy reply leaves no banner and offers nothing', () => {
    expect(dependenciesOf(health({}))).toEqual({ banner: null, cloud: null, speechReady: false, ttsReady: false })
  })

  test("a degraded reply is the banner's, and the rest is read as it says", () => {
    const degraded: Degraded = { ...HEALTHY, status: 'DEGRADED', ollama: { state: 'UNREACHABLE', missingModels: [] } }

    expect(dependenciesOf({ kind: 'health', health: degraded })).toEqual({
      banner: { kind: 'degraded', health: degraded },
      cloud: null,
      speechReady: false,
      ttsReady: false,
    })
  })

  test.each([
    ["the server's envelope", { kind: 'error', code: 'INTERNAL', message: 'The server failed.' }],
    ['a request that never reached the server', { kind: 'network' }],
    ['a reply that did not come in time', { kind: 'timeout' }],
    ['a reply of no shape the page knows', { kind: 'unreadable' }],
  ] as const)("a read that failed, %s, is the banner's failure and says nothing of the rest", (_case, failure) => {
    expect(dependenciesOf(failure)).toEqual({
      banner: { kind: 'failed', failure },
      cloud: null,
      speechReady: false,
      ttsReady: false,
    })
  })

  test('the cloud READY leaves the box, with the model and the host it names', () => {
    expect(dependenciesOf(health({ cloud: CLOUD_READY }))).toEqual({
      banner: null,
      cloud: { model: 'cloud-model', host: 'cloud.example' },
      speechReady: false,
      ttsReady: false,
    })
  })

  test('the cloud NOT_READY leaves no box', () => {
    expect(dependenciesOf(health({ cloud: CLOUD_NOT_READY })).cloud).toBeNull()
  })

  test.each([
    ['OFF', false],
    ['NOT_READY', false],
    ['READY', true],
  ] as const)('speech %s leaves the microphone %s', (state, speechReady) => {
    expect(dependenciesOf(health({ speech: { state, language: null } })).speechReady).toBe(speechReady)
  })

  test.each([
    ['OFF', false],
    ['NOT_READY', false],
    ['READY', true],
    ['FAILED', true],
  ] as const)('the reading %s leaves Read Aloud %s', (state, ttsReady) => {
    expect(dependenciesOf(health({ tts: { state } })).ttsReady).toBe(ttsReady)
  })

  test('a reply of an older server, with neither speech nor tts in it, offers neither', () => {
    const dependencies = dependenciesOf({ kind: 'health', health: OLDER_SERVER })

    expect(dependencies.speechReady).toBe(false)
    expect(dependencies.ttsReady).toBe(false)
  })
})

describe('useHealth', () => {
  test('nothing is read while the page is not open, and nothing is offered', async () => {
    const { check, result } = mount(false)
    await settle()

    expect(check).not.toHaveBeenCalled()
    expect(result.current).toMatchObject({ banner: null, cloud: null, speechReady: false, ttsReady: false })
  })

  test('the page open from the start is read once', async () => {
    const { check } = mount(true)
    await settle()

    expect(check).toHaveBeenCalledTimes(1)
  })

  test('the page opening later is read then, once', async () => {
    const { check, rerender } = mount(false)
    await settle()
    expect(check).not.toHaveBeenCalled()

    rerender({ open: true })
    await settle()

    expect(check).toHaveBeenCalledTimes(1)
  })

  test('one read leaves on the page what the reply says', async () => {
    const check = vi.fn<typeof checkHealth>()
    check.mockResolvedValue(
      health({ cloud: CLOUD_READY, speech: { state: 'READY', language: null }, tts: { state: 'READY' } }),
    )
    const { result } = mount(true, check)
    await settle()

    expect(result.current).toMatchObject({
      banner: null,
      cloud: { model: 'cloud-model', host: 'cloud.example' },
      speechReady: true,
      ttsReady: true,
    })
  })

  test('a new read replaces what the last one said, and offers nothing where the reply no longer does', async () => {
    const check = vi.fn<typeof checkHealth>()
    check.mockResolvedValueOnce(
      health({ cloud: CLOUD_READY, speech: { state: 'READY', language: null }, tts: { state: 'READY' } }),
    )
    const { result } = mount(true, check)
    await settle()
    expect(result.current).toMatchObject({
      cloud: { model: 'cloud-model', host: 'cloud.example' },
      speechReady: true,
      ttsReady: true,
    })

    check.mockResolvedValueOnce({ kind: 'network' })
    act(() => result.current.read())
    await settle()

    expect(check).toHaveBeenCalledTimes(2)
    expect(result.current).toMatchObject({
      banner: { kind: 'failed', failure: { kind: 'network' } },
      cloud: null,
      speechReady: false,
      ttsReady: false,
    })
  })

  test('a read that says UNAUTHORIZED tells the page once and leaves what was there', async () => {
    const check = vi.fn<typeof checkHealth>()
    check.mockResolvedValueOnce(health({ tts: { state: 'READY' } }))
    const { result, onUnauthorized } = mount(true, check)
    await settle()
    expect(result.current.ttsReady).toBe(true)
    expect(onUnauthorized).not.toHaveBeenCalled()

    check.mockResolvedValueOnce(UNAUTHORIZED)
    act(() => result.current.read())
    await settle()

    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(result.current.banner).toBeNull()
    expect(result.current.ttsReady).toBe(true)
  })
})
