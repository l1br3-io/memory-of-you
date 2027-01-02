// The page's session: the one module that holds the caller token. A ticket in
// the address is traded once for the token, the token is kept in sessionStorage,
// which lasts as long as the tab, and it is given to api.ts as the header of
// every request. The token is never rendered and never written to the console.

import type { AskResult, HealthResult } from './types'

// Where sessionStorage keeps the token.
export const TOKEN_KEY = 'moy.token'

// What `just open` puts in the address: this, then the ticket.
const TICKET = '#ticket='

// What the page is once its session was opened: holding the token, or locked.
export type Session = { state: 'open' } | { state: 'locked' }

const OPEN: Session = { state: 'open' }
const LOCKED: Session = { state: 'locked' }

// The page with no ticket to trade: open with a token stored, and locked
// without one.
function held(): Session {
  return sessionStorage.getItem(TOKEN_KEY) === null ? LOCKED : OPEN
}

// What the page is as it loads, known at once and without a request: opening,
// while a ticket in the address is traded; and with no ticket, as the stored
// token has it. So the page never shows a form it takes away a moment later.
export function sessionAtLoad(): 'opening' | Session['state'] {
  return location.hash.startsWith(TICKET) ? 'opening' : held().state
}

// The header of every request to the API: the token, when the page holds one.
export function authorization(): Record<string, string> {
  const token = sessionStorage.getItem(TOKEN_KEY)
  return token === null ? {} : { Authorization: `Bearer ${token}` }
}

// Forget the token: a reply that says UNAUTHORIZED has shown it worth nothing.
export function dropToken(): void {
  sessionStorage.removeItem(TOKEN_KEY)
}

// A reply that says UNAUTHORIZED: an error of that code, from a read of health
// or from a question. It has shown the page's token worth nothing, api.ts has
// dropped the stored one, and the page locks.
export function unauthorized(result: AskResult | HealthResult): boolean {
  return result.kind === 'error' && result.code === 'UNAUTHORIZED'
}

// Open the session as the page loads. A ticket in the address is traded, once,
// and the address is left without it whatever the trade answered: the token
// kept and the page open, or nothing kept and the page locked. With no ticket,
// a token stored before is the page's, or the page is locked. Nothing is sent
// without a ticket to trade.
export async function openSession(): Promise<Session> {
  if (!location.hash.startsWith(TICKET)) return held()
  const token = await trade(location.hash.slice(TICKET.length))
  history.replaceState(null, '', location.pathname)
  if (token === null) {
    sessionStorage.removeItem(TOKEN_KEY)
    return LOCKED
  }
  sessionStorage.setItem(TOKEN_KEY, token)
  return OPEN
}

// One request, POST /api/token, made as a caller that holds no token. It gives
// the token of a 200 whose body is {"token": <string>}, and null for anything
// else: another status, another body, or a request that could not be made. The
// answer is a stranger's until it is read.
async function trade(ticket: string): Promise<string | null> {
  try {
    const response = await fetch('/api/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ticket }),
    })
    if (response.status !== 200) return null
    const body: unknown = await response.json()
    if (typeof body !== 'object' || body === null) return null
    const { token } = body as { token?: unknown }
    return typeof token === 'string' && token !== '' ? token : null
  } catch {
    return null
  }
}
