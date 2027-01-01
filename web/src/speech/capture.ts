// The one file that touches getUserMedia and AudioContext (decision 13),
// called from the press's handler. The context is made at 16000 frames a
// second, so the browser resamples the microphone in the graph, and resumed
// while the press still counts, for Safari's rule that holds a new context
// until a user action resumes it. The worklet is loaded from the page's own
// origin by address, which the CSP's script-src 'self' admits, and the
// graph is pulled through a gain of zero, so the destination hears nothing
// while the collector takes every block.

import { encodeWav } from './wav'
// The no-inline is the point: a collector small enough to inline arrives as
// a data: address, and the page's script-src 'self' does not admit one. It
// must be a file of this origin.
import workletUrl from './pcm-worklet.js?url&no-inline'

const SAMPLE_RATE = 16_000

export interface Recorder {
  stop(): Promise<Blob>
}

export type CaptureProblem = 'denied' | 'no-device' | 'unsupported' | 'failed'

// The problem a failure is: what the browser named, and failed for no name.
// The plain-HTTP case is said as it is, before anything is asked for.
export function problemOf(error: unknown): CaptureProblem {
  if (error === 'unsupported') return 'unsupported'
  if (error instanceof DOMException) {
    if (error.name === 'NotAllowedError') return 'denied'
    if (error.name === 'NotFoundError') return 'no-device'
  }
  return 'failed'
}

export async function captureMicrophone(): Promise<Recorder> {
  try {
    return await open()
  } catch (error) {
    throw problemOf(error)
  }
}

async function open(): Promise<Recorder> {
  if (navigator.mediaDevices === undefined || globalThis.AudioContext === undefined) {
    // getUserMedia lives in secure contexts alone: over plain HTTP, and not
    // from localhost, navigator.mediaDevices is undefined.
    throw 'unsupported'
  }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  const context = new AudioContext({ sampleRate: SAMPLE_RATE })
  try {
    await context.resume()
    await context.audioWorklet.addModule(workletUrl)
    const collector = new AudioWorkletNode(context, 'pcm-collector', {
      numberOfOutputs: 1,
      outputChannelCount: [1],
    })
    const source = context.createMediaStreamSource(stream)
    const silence = context.createGain()
    silence.gain.value = 0
    source.connect(collector)
    collector.connect(silence)
    silence.connect(context.destination)
    return recorder(stream, context, collector)
  } catch (error) {
    // A failure on the way stops every track it has and closes the context
    // it made: the microphone is closed on every way out.
    for (const track of stream.getTracks()) track.stop()
    await context.close()
    throw error
  }
}

function recorder(
  stream: MediaStream,
  context: AudioContext,
  collector: AudioWorkletNode,
): Recorder {
  // The collector posts its samples when the stop message is answered.
  let answered: ((samples: Float32Array) => void) | null = null
  collector.port.onmessage = (event: MessageEvent) => {
    const samples = event.data as Float32Array
    answered?.(samples)
    answered = null
  }

  return {
    async stop(): Promise<Blob> {
      // The worklet is asked, the tracks are stopped and the context closed
      // only once its samples are in, and the WAV is the caller's to drop
      // after the request.
      const samples = await new Promise<Float32Array>((resolve) => {
        answered = resolve
        collector.port.postMessage('stop')
      })
      for (const track of stream.getTracks()) track.stop()
      await context.close()
      return new Blob([encodeWav(samples)], { type: 'audio/wav' })
    },
  }
}
