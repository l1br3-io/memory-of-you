// The page's session over each shape of the address and of the server's answer,
// and the premises it stands on in this build's jsdom.
import { checkHealth, postQuestion } from './api'
import { TOKEN_KEY, authorization, openSession, sessionAtLoad, unauthorized } from './session'

const TICKET = 'a-ticket-just-open-asked-for_7f3a'
const TOKEN = 'the-caller-token-5d1e-as-a-trade-hands-it'
const TOKEN_GRANTED = { token: TOKEN }
const INVALID_TICKET = {
  error: { code: 'INVALID_TICKET', message: 'The ticket is not valid.' },
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const fetchMock = vi.fn<typeof fetch>()

// Each request the page made: its path, and what it sent.
function requests(): [string, RequestInit | undefined][] {
  return fetchMock.mock.calls.map(([path, init]) => [String(path), init])
}

// Each value sessionStorage holds.
function stored(): (string | null)[] {
  const values: (string | null)[] = []
  for (let at = 0; at < sessionStorage.length; at += 1) {
    values.push(sessionStorage.getItem(sessionStorage.key(at) ?? ''))
  }
  return values
}

// The address this document has, checked wherever a test stands on it. Which
// address Vitest gives its jsdom is known by assertion only.
function address(fragment = ''): string {
  expect(location.origin).toBe('http://localhost:3000')
  expect(location.pathname).toBe('/')
  return `http://localhost:3000/${fragment}`
}

// The address as `just open` leaves it: the page's, with the fragment.
function openedWith(hash: string): void {
  location.hash = hash
  expect(location.hash).toBe(hash)
}

// Every method of the console, replaced for one test by ones that write
// nothing and keep what they were given. `written()` is that, as text.
function recordTheConsole() {
  const calls: unknown[][] = []
  const names = Object.getOwnPropertyNames(Object.getPrototypeOf(console)).filter(
    (name) => name !== 'constructor',
  )
  for (const name of names) {
    vi.spyOn(console, name as keyof Console).mockImplementation((...args: unknown[]) => {
      calls.push(args)
    })
  }
  return { written: () => JSON.stringify(calls) }
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
  history.replaceState(null, '', '/')
})

describe('premises: what this build gives the tests', () => {
  test('a value in sessionStorage is still there to a document mounted again, as a reload finds it', () => {
    sessionStorage.setItem('a-key', 'kept')
    expect(stored()).toEqual(['kept'])

    document.open()
    document.write('<!doctype html><html><body><div id="root"></div></body></html>')
    document.close()

    expect(document.body.innerHTML).toBe('<div id="root"></div>')
    expect(window.sessionStorage).toBe(sessionStorage)
    expect(sessionStorage.getItem('a-key')).toBe('kept')
  })

  test('a fragment is set and read back', () => {
    expect(location.hash).toBe('')
    expect(location.href).toBe(address())

    location.hash = `#ticket=${TICKET}`

    expect(location.hash).toBe(`#ticket=${TICKET}`)
    expect(location.href).toBe(address(`#ticket=${TICKET}`))
  })

  test('history.replaceState(null, "", location.pathname) empties location.hash and pushes no entry', () => {
    location.hash = `#ticket=${TICKET}`
    expect(location.hash).toBe(`#ticket=${TICKET}`)
    const entries = history.length

    history.replaceState(null, '', location.pathname)

    expect(location.hash).toBe('')
    expect(location.href).toBe(address())
    expect(history.length).toBe(entries)

    // Cleared by assignment instead, the address keeps a bare "#": which is why
    // the page drops the fragment the other way.
    location.hash = `#ticket=${TICKET}`
    location.hash = ''
    expect(location.hash).toBe('')
    expect(location.href).toBe(address('#'))
  })
})

describe('the session on load', () => {
  test('with neither a ticket nor a stored token the page is locked and sends nothing', async () => {
    expect(location.hash).toBe('')
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))

    await expect(openSession()).resolves.toEqual({ state: 'locked' })

    expect(requests()).toEqual([])
    expect(stored()).toEqual([])
    expect(authorization()).toEqual({})
  })

  test('with a ticket in the address, one request trades it at POST /api/token', async () => {
    openedWith(`#ticket=${TICKET}`)
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))

    await openSession()

    expect(requests()).toEqual([
      [
        '/api/token',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ticket: TICKET }),
        },
      ],
    ])
  })

  test('a 200 whose body is a token keeps it, drops the fragment, and opens the page', async () => {
    openedWith(`#ticket=${TICKET}`)
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))
    const replaceState = vi.spyOn(history, 'replaceState')

    await expect(openSession()).resolves.toEqual({ state: 'open' })

    expect(stored()).toEqual([TOKEN])
    expect(replaceState.mock.calls).toEqual([[null, '', location.pathname]])
    expect(location.hash).toBe('')
    expect(location.href).toBe(address())
    expect(authorization()).toEqual({ Authorization: `Bearer ${TOKEN}` })
  })

  test('a token stored before is replaced by the one traded', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'a-token-from-an-earlier-open')
    openedWith(`#ticket=${TICKET}`)
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))

    await expect(openSession()).resolves.toEqual({ state: 'open' })

    expect(stored()).toEqual([TOKEN])
  })

  test('with a stored token and no ticket, the token is used and nothing is traded', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    expect(location.hash).toBe('')
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))

    await expect(openSession()).resolves.toEqual({ state: 'open' })

    expect(requests()).toEqual([])
    expect(stored()).toEqual([TOKEN])
    expect(authorization()).toEqual({ Authorization: `Bearer ${TOKEN}` })
  })

  test('loaded again in the tab, the page holds the token still and trades nothing', async () => {
    openedWith(`#ticket=${TICKET}`)
    fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))
    await openSession()

    // The page's code runs again from the start, on the address the first load
    // left: no fragment, and the token in sessionStorage.
    await expect(openSession()).resolves.toEqual({ state: 'open' })

    expect(requests()).toHaveLength(1) // the first load's trade, and none after
    expect(authorization()).toEqual({ Authorization: `Bearer ${TOKEN}` })
  })

  test.each(['#ticket', '#tick=x', '#tickets=x', `#token=${TOKEN}`])(
    'the fragment "%s" carries no ticket',
    async (hash) => {
      openedWith(hash)
      fetchMock.mockResolvedValue(jsonResponse(TOKEN_GRANTED))

      await expect(openSession()).resolves.toEqual({ state: 'locked' })

      expect(requests()).toEqual([])
      expect(stored()).toEqual([])
    },
  )

  test('"#ticket=" with nothing after it is traded as it is, and the page is locked when it is refused', async () => {
    openedWith('#ticket=')
    fetchMock.mockResolvedValue(jsonResponse(INVALID_TICKET, 401))

    await expect(openSession()).resolves.toEqual({ state: 'locked' })

    const [[path, init]] = requests()
    expect([path, init?.body]).toEqual(['/api/token', JSON.stringify({ ticket: '' })])
    expect(location.href).toBe(address())
  })
})

describe('the session as the page loads, known at once', () => {
  test('with neither a ticket nor a stored token the page is locked', () => {
    expect(location.hash).toBe('')

    expect(sessionAtLoad()).toBe('locked')
    expect(requests()).toEqual([])
  })

  test('with a stored token and no ticket, the page is open', () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    expect(location.hash).toBe('')

    expect(sessionAtLoad()).toBe('open')
    expect(requests()).toEqual([])
  })

  test('with a ticket in the address, the page is opening, with a token stored before or without one', () => {
    openedWith(`#ticket=${TICKET}`)
    expect(sessionAtLoad()).toBe('opening')

    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    expect(sessionAtLoad()).toBe('opening')
    expect(requests()).toEqual([])
  })

  test('a fragment that is no ticket leaves the page as the stored token has it', () => {
    openedWith(`#token=${TOKEN}`)
    expect(sessionAtLoad()).toBe('locked')

    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    expect(sessionAtLoad()).toBe('open')
    expect(requests()).toEqual([])
  })
})

const REFUSED_TRADES: [string, () => Response | Promise<Response>][] = [
  ['a 401 for a ticket that was used or has expired', () => jsonResponse(INVALID_TICKET, 401)],
  [
    'a 422 for a ticket the server will not read',
    () => jsonResponse({ error: { code: 'INVALID_REQUEST', message: 'No.' } }, 422),
  ],
  ['a 500', () => new Response('Internal Server Error', { status: 500 })],
  ['a 302', () => new Response(null, { status: 302 })],
  ['a body that is not JSON', () => new Response('<html>a page of another app</html>')],
  ['an empty body', () => new Response('')],
  ['JSON that is not an object', () => jsonResponse([TOKEN])],
  ['JSON without a token', () => jsonResponse({ ticket: TICKET })],
  ['a token that is not text', () => jsonResponse({ token: 7 })],
  ['an empty token', () => jsonResponse({ token: '' })],
  [
    'a request that cannot reach the server',
    () => Promise.reject(new TypeError('Failed to fetch')),
  ],
]

describe('a trade that fails', () => {
  test.each(REFUSED_TRADES)(
    'by %s it stores nothing, drops the fragment, is not tried again, and locks the page',
    async (_case, reply) => {
      openedWith(`#ticket=${TICKET}`)
      fetchMock.mockImplementation(async () => reply())

      await expect(openSession()).resolves.toEqual({ state: 'locked' })

      expect(requests()).toHaveLength(1) // the one that failed, and no second
      expect(stored()).toEqual([])
      expect(location.hash).toBe('')
      expect(location.href).toBe(address())
      expect(authorization()).toEqual({})
    },
  )

  test('it takes the token stored before with it', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    openedWith(`#ticket=${TICKET}`)
    fetchMock.mockResolvedValue(jsonResponse(INVALID_TICKET, 401))

    await expect(openSession()).resolves.toEqual({ state: 'locked' })

    expect(stored()).toEqual([])
    expect(authorization()).toEqual({})
  })
})

describe('the console', () => {
  test.each([
    ['a token granted', () => jsonResponse(TOKEN_GRANTED), 'open'],
    ['a ticket refused', () => jsonResponse(INVALID_TICKET, 401), 'locked'],
  ] as const)(
    'over a trade that ends in %s, no argument of any console method holds the token or the ticket',
    async (_case, reply, state) => {
      const recorded = recordTheConsole()
      openedWith(`#ticket=${TICKET}`)
      fetchMock.mockResolvedValue(reply())

      await expect(openSession()).resolves.toEqual({ state })

      expect(recorded.written()).not.toContain(TOKEN)
      expect(recorded.written()).not.toContain(TICKET)
    },
  )

  test('over a request made with the token, no argument of any console method holds the token', async () => {
    const recorded = recordTheConsole()
    sessionStorage.setItem(TOKEN_KEY, TOKEN)
    fetchMock.mockResolvedValue(jsonResponse({ status: 'ANSWERED', answer: { text: 'A text.', citations: [] } }))

    await checkHealth()
    await postQuestion('When did Anna move to Lisbon?', false)

    expect(requests()).toHaveLength(2)
    expect(recorded.written()).not.toContain(TOKEN)
  })
})

describe('a reply that says UNAUTHORIZED', () => {
  test('is an error of that code, from a read of health or from a question, and nothing else is', () => {
    expect(unauthorized({ kind: 'error', code: 'UNAUTHORIZED', message: '' })).toBe(true)
    expect(unauthorized({ kind: 'error', code: 'INTERNAL', message: '' })).toBe(false)
    expect(unauthorized({ kind: 'network' })).toBe(false)
    expect(unauthorized({ kind: 'timeout' })).toBe(false)
    expect(unauthorized({ kind: 'unreadable' })).toBe(false)
    expect(unauthorized({ kind: 'refused', refusal: { reason: 'NOT_IN_HISTORY', text: '' } })).toBe(false)
    expect(
      unauthorized({
        kind: 'answered',
        model: { kind: 'local', name: 'a-model' },
        answer: { text: 'A text.', citations: [] },
      }),
    ).toBe(false)
    expect(
      unauthorized({
        kind: 'health',
        health: {
          status: 'OK',
          version: '0.1.0',
          ollama: { state: 'REACHABLE', missingModels: [] },
          graph: { state: 'READY', storageForm: 'file' },
          cloud: { state: 'OFF', model: null, host: null, missing: [] },
        },
      }),
    ).toBe(false)
  })
})
