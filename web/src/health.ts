// The dependencies as the page knows them, from its reads of health: the
// banner above the form, the cloud's box, and whether the microphone and the
// reading are offered. The page reads once it is open and again on Retry. A
// read that says UNAUTHORIZED has shown the page's token worth nothing: api.ts
// has dropped the stored one, and the page is told, and locks. The request is
// passed in, so every test runs on a fake.

import { useEffect, useState } from 'react'

import { checkHealth } from './api'
import type { Status } from './components/StatusBanner'
import { unauthorized } from './session'
import type { HealthResult, ReadyCloud } from './types'

// What one read of health leaves on the page.
export interface Dependencies {
  // The banner of the dependencies: nothing when they are ready.
  banner: Status | null
  // The cloud a tick can have: ready, and then the form shows its box, or
  // nothing. A read that failed says nothing, and then there is no box.
  cloud: ReadyCloud | null
  // Speech as the read said it: true only for READY.
  speechReady: boolean
  // The reading: its files are there, or they were and the last run failed,
  // whose next press tries again; anything else leaves it out.
  ttsReady: boolean
}

const NOTHING: Dependencies = { banner: null, cloud: null, speechReady: false, ttsReady: false }

// What one read of health leaves on the page. A read that failed says the
// banner's failure and nothing of the rest.
export function dependenciesOf(result: HealthResult): Dependencies {
  if (result.kind !== 'health') {
    return { ...NOTHING, banner: { kind: 'failed', failure: result } }
  }
  const { health } = result
  return {
    banner: health.status === 'DEGRADED' ? { kind: 'degraded', health } : null,
    cloud: health.cloud.state === 'READY' ? { model: health.cloud.model, host: health.cloud.host } : null,
    speechReady: health.speech?.state === 'READY',
    ttsReady: health.tts?.state === 'READY' || health.tts?.state === 'FAILED',
  }
}

interface UseHealthArgs {
  // The page reads once it is open: nothing is sent before.
  open: boolean
  check?: typeof checkHealth
  onUnauthorized: () => void
}

export function useHealth({ open, check = checkHealth, onUnauthorized }: UseHealthArgs) {
  const [dependencies, setDependencies] = useState<Dependencies>(NOTHING)

  // A read of the dependencies, and what it does to the page: UNAUTHORIZED
  // locks it, and otherwise the banner is the reply's and so is the rest.
  function read(): void {
    void check().then((health) => {
      if (unauthorized(health)) onUnauthorized()
      else setDependencies(dependenciesOf(health))
    })
  }

  // The dependencies are read once the page is open, and again on Retry.
  useEffect(() => {
    if (open) read()
  }, [open])

  return { ...dependencies, read }
}
