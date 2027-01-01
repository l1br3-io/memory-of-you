// Driving the page in its tests: what it shows by name, how a question is
// asked of it, and what can be read back from what it did.

import { fireEvent, screen, waitFor } from '@testing-library/react'
import { TOKEN_KEY } from '../session'
import { QUESTION, TOKEN, type stubFetch } from './server'

export const HEADING = 'Memory of you'
export const LEDE = 'Ask a question about your past, answered from your Telegram history.'
export const LABEL = 'Your question'
export const PENDING = 'Searching your history...'
export const LOCKED = 'This page opens with just open, or with the address that just link prints.'
// The cloud's box: what it is called, and the one line under it.
export const CLOUD_LABEL = 'Answer with the cloud model (cloud-model at cloud.example)'
export const CLOUD_LINE =
  'The question and the matching messages go to that address. Leave it unchecked and nothing leaves this machine.'
// The cloud's six failures: the code the server answers with, and the page's
// own line for it. The server's message is shown for none of them.
export const CLOUD_ROWS = [
  ['CLOUD_NOT_CONFIGURED', 'The cloud model is not set up.'],
  ['CLOUD_KEY_REFUSED', 'The cloud model did not accept the key in data/cloud-llm-key.'],
  ['CLOUD_BUSY', 'The cloud model is busy. Try again in a moment.'],
  ['CLOUD_BAD_REQUEST', 'The cloud model did not take the request. Its settings may not fit it.'],
  ['CLOUD_UNREACHABLE', 'The cloud model could not be reached.'],
  ['CLOUD_FAILED', 'The cloud model could not answer.'],
] as const

// The page holds a token unless a test says otherwise: with one in the tab and
// no ticket in the address, it is the page that was built.
export function holdAToken(): void {
  sessionStorage.setItem(TOKEN_KEY, TOKEN)
}

// What a test leaves behind goes: the fetch it stubbed, its clock, the tab's
// storage and its address.
export function resetTheTab(): void {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  sessionStorage.clear()
  history.replaceState(null, '', '/')
}

// A promise the test resolves when it chooses.
export function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve: (value: T) => void resolve(value) }
}

// Where an answer, a refusal or an error arrives.
export function resultRegion(): HTMLElement {
  const region = document.querySelector<HTMLElement>('[aria-live="polite"]')
  if (!region) throw new Error('the page has no result region')
  return region
}

// Focus follows a result once the page's effect for it has run, which is a
// moment after the result is on screen.
export async function expectFocusOnResult(): Promise<void> {
  await waitFor(() => expect(resultRegion()).toHaveFocus())
}

// The microphone button, by the three names a press can give it.
export const DICTATE = 'Dictate'
export const CANCEL = 'Cancel'
export const STOP_DICTATING = 'Stop dictating'
export const MICROPHONE_NAMES = [DICTATE, CANCEL, STOP_DICTATING]

// The microphone button, whatever a press has named it just now.
export function theMicrophone(): HTMLButtonElement {
  return screen.getByRole('button', { name: (name) => MICROPHONE_NAMES.includes(name) })
}

// One press of the microphone: the test reads the name back to see what the
// page says the press will do.
export function pressTheMicrophone(): string {
  const button = theMicrophone()
  const name = button.textContent ?? button.getAttribute('aria-label') ?? ''
  fireEvent.click(button)
  return name
}

export function ask(question = QUESTION): void {
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  fireEvent.change(field, { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

// A second submission that arrives while the page is still asking. The form's
// controls are disabled by then, and a click does nothing, so the submit event
// is sent to the form itself.
export function askAgainWhileAsking(question: string): void {
  const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
  if (!field.form) throw new Error('the field is not inside a form')
  fireEvent.change(field, { target: { value: question } })
  fireEvent.submit(field.form)
}

// Each request the page made, by its path.
export function askedPaths(fetchMock: ReturnType<typeof stubFetch>): string[] {
  return fetchMock.mock.calls.map(([path]) => String(path))
}

// Everything the document holds where a value could be left: its text, every
// attribute, and what its forms hold.
export function everythingTheDocumentHolds(): string {
  const held = [document.documentElement.outerHTML]
  for (const form of document.forms) {
    for (const control of form.elements) held.push((control as HTMLInputElement).value)
  }
  return held.join('\n')
}
