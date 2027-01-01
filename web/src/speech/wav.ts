// The recording as the route takes it: one channel, 16000 frames a second,
// 16 bits a frame, in the plainest container there is. The 44-byte header is
// the one Python's `wave` writes and the server's read_wav reads, pinned on
// both sides by the module's tests. This is the only place the page writes a
// byte of audio, and nothing is written anywhere but this buffer.

const SAMPLE_RATE = 16_000
// Two bytes a frame, one channel: the byte rate and the block align follow.
const BYTES_PER_FRAME = 2

export function encodeWav(samples: Float32Array): ArrayBuffer {
  const dataBytes = samples.length * BYTES_PER_FRAME
  const buffer = new ArrayBuffer(44 + dataBytes)
  const view = new DataView(buffer)

  const text = (at: number, value: string) => {
    for (let offset = 0; offset < value.length; offset += 1) {
      view.setUint8(at + offset, value.charCodeAt(offset))
    }
  }

  text(0, 'RIFF')
  view.setUint32(4, 36 + dataBytes, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  view.setUint32(16, 16, true) // the size of the fmt chunk's own fields
  view.setUint16(20, 1, true) // format 1: PCM, and no extended header
  view.setUint16(22, 1, true) // one channel
  view.setUint32(24, SAMPLE_RATE, true)
  view.setUint32(28, SAMPLE_RATE * BYTES_PER_FRAME, true)
  view.setUint16(32, BYTES_PER_FRAME, true)
  view.setUint16(34, 16, true) // 16 bits a sample
  text(36, 'data')
  view.setUint32(40, dataBytes, true)

  // The server divides by 32768, so the two undo each other; a sample past
  // the range is clipped to it, and half a step rounds as Math.round rounds.
  for (let at = 0; at < samples.length; at += 1) {
    const scaled = Math.round(samples[at] * 32768)
    view.setInt16(44 + at * BYTES_PER_FRAME, Math.min(32767, Math.max(-32768, scaled)), true)
  }
  return buffer
}
