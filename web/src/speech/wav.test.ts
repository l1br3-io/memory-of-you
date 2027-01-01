// The bytes the page sends: the 44-byte header Task 1 pinned, the one
// Python's `wave` writes and the server's read_wav reads, and the samples
// as 16-bit little-endian frames. The encoder is pure, so the tests stand
// on the bytes and on nothing else.

import { encodeWav } from './wav'

// The 44 bytes of two frames: RIFF, 40, WAVE, fmt , 16, 1, 1, 16000, 32000,
// 2, 16, data, 4, every number little-endian.
const HEADER_44 = [
  0x52, 0x49, 0x46, 0x46, 40, 0, 0, 0, 0x57, 0x41, 0x56, 0x45, 0x66, 0x6d, 0x74, 0x20, 16, 0, 0,
  0, 1, 0, 1, 0, 0x80, 0x3e, 0, 0, 0, 0x7d, 0, 0, 2, 0, 16, 0, 0x64, 0x61, 0x74, 0x61, 4, 0, 0, 0,
]

function bytes(buffer: ArrayBuffer): number[] {
  return Array.from(new Uint8Array(buffer))
}

function sampleAt(buffer: ArrayBuffer, at: number): number {
  return new DataView(buffer).getInt16(44 + at * 2, true)
}

describe('encodeWav', () => {
  test('two samples are the 44 bytes and the two little-endian frames', () => {
    const encoded = encodeWav(Float32Array.of(0, -1))

    expect(bytes(encoded).slice(0, 44)).toEqual(HEADER_44)
    expect(bytes(encoded).slice(44)).toEqual([0, 0, 0, 0x80]) // 0 and -32768
  })

  test('a sample is scaled by 32768, the range the server divides away', () => {
    const encoded = encodeWav(Float32Array.of(1234 / 32768, -5678 / 32768))

    expect(sampleAt(encoded, 0)).toBe(1234)
    expect(sampleAt(encoded, 1)).toBe(-5678)
  })

  test('a sample past the range is clipped to it', () => {
    const encoded = encodeWav(Float32Array.of(2, -2))

    expect(sampleAt(encoded, 0)).toBe(32767)
    expect(sampleAt(encoded, 1)).toBe(-32768)
  })

  test('a sample of half a step is rounded as Math.round rounds it', () => {
    const encoded = encodeWav(Float32Array.of(0.5 / 32768, 1.5 / 32768))

    expect(sampleAt(encoded, 0)).toBe(1) // half up
    expect(sampleAt(encoded, 1)).toBe(2)
  })

  test('no samples are the 44 bytes with a data size of zero', () => {
    const encoded = encodeWav(Float32Array.of())

    const written = bytes(encoded)
    expect(written).toHaveLength(44)
    expect(written.slice(4, 8)).toEqual([36, 0, 0, 0]) // RIFF size: 36 and nothing
    expect(written.slice(40, 44)).toEqual([0, 0, 0, 0]) // data size: none
  })
})
