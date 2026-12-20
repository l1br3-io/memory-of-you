import { describe, expect, test } from 'vitest'
import tokens from './tokens.css?raw'

// The contrast of the page's colours, computed from the tokens themselves
// and not from numbers copied here. WCAG 2.1 defines it as the ratio of the
// lighter relative luminance to the darker, each with 0.05 added.
// https://www.w3.org/TR/WCAG21/#dfn-contrast-ratio

type Rgb = [red: number, green: number, blue: number]

function channel(hex: string, at: number): number {
  return Number.parseInt(hex.slice(at, at + 2), 16)
}

function token(name: string): Rgb {
  const match = new RegExp(`^\\s*${name}:\\s*#([0-9a-f]{6})\\s*;`, 'm').exec(tokens)
  if (!match?.[1]) throw new Error(`no colour token named ${name} in:\n${tokens}`)
  return [channel(match[1], 0), channel(match[1], 2), channel(match[1], 4)]
}

function linear(value: number): number {
  const srgb = value / 255
  return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4
}

function luminance([red, green, blue]: Rgb): number {
  return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)
}

function contrast(foreground: string, background: string): number {
  const first = luminance(token(foreground))
  const second = luminance(token(background))
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)
}

// Every dark text colour of the page against every light background, then
// the one colour made for the accent. No accent carries both white and one
// of the page's dark text colours at 4.5:1, so the accent takes white alone
// and is never a background for the others.
const TEXT = [
  '--color-text',
  '--color-text-muted',
  '--color-success',
  '--color-warning',
  '--color-error',
] as const
const BACKGROUNDS = [
  '--color-page',
  '--color-surface',
  '--color-success-bg',
  '--color-warning-bg',
  '--color-error-bg',
] as const

describe('text contrast', () => {
  test.each(
    BACKGROUNDS.flatMap((background) => TEXT.map((foreground) => [foreground, background] as const)),
  )('%s on %s clears 4.5:1', (foreground, background) => {
    expect(contrast(foreground, background)).toBeGreaterThanOrEqual(4.5)
  })

  test('the colour made for the accent clears 4.5:1 on it', () => {
    expect(contrast('--color-on-accent', '--color-accent')).toBeGreaterThanOrEqual(4.5)
  })
})

// What marks a control is not text and needs 3:1: the border of the field and
// of a source, and the filled Ask button against the page (WCAG 2.1, 1.4.11).
describe('contrast of what is not text', () => {
  test.each([
    ['--color-border', '--color-page'],
    ['--color-border', '--color-surface'],
    ['--color-accent', '--color-page'],
  ] as const)('%s on %s clears 3:1', (foreground, background) => {
    expect(contrast(foreground, background)).toBeGreaterThanOrEqual(3)
  })
})
