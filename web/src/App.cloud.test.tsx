// The page with the cloud: its box, what answered and each cloud failure. The
// rest of the page's tests are in App.test.tsx.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'
import {
  CLOUD_LABEL,
  CLOUD_LINE,
  CLOUD_ROWS,
  LABEL,
  LOCKED,
  askedPaths,
  ask,
  deferred,
  expectFocusOnResult,
  holdAToken,
  resetTheTab,
  resultRegion,
} from './testing/page'
import {
  CLOUD,
  CLOUD_NOT_READY,
  CLOUD_OFF,
  CLOUD_READY,
  HEALTH_OK,
  QUESTION,
  TOKEN_GRANTED,
  answered,
  jsonResponse,
  refused,
  stubFetch,
} from './testing/server'

beforeEach(holdAToken)

afterEach(resetTheTab)

// The API with the cloud ready, healthy otherwise.
const READY = { ...HEALTH_OK, cloud: CLOUD_READY }
// The server's message for a cloud code, to see that none of it reaches the page.
const CLOUD_MESSAGE = 'MARKER-the-server-s-message-for-a-cloud-code-9f3b'

// The API with the cloud as the test says it, healthy otherwise; a question
// is answered.
function apiWithCloud(cloud: object, reply: () => Response = () => jsonResponse(answered('Answered.'))) {
  return (path: string) => (path === '/api/health' ? jsonResponse({ ...HEALTH_OK, cloud }) : reply())
}

function box(): HTMLInputElement | null {
  return screen.queryByRole<HTMLInputElement>('checkbox', { name: CLOUD_LABEL })
}

function tick(): HTMLInputElement {
  const found = box()
  if (found === null) throw new Error('the box is not on the page')
  return found
}

function bodies(fetchMock: ReturnType<typeof stubFetch>): unknown[] {
  return fetchMock.mock.calls
    .filter(([path]) => path === '/api/answers')
    .map(([, init]) => JSON.parse(init?.body as string))
}

// The page with the cloud ready, and its box ticked.
async function openReadyAndTick(): Promise<void> {
  render(<App />)
  await waitFor(() => expect(box()).not.toBeNull())
  fireEvent.click(tick())
}

describe("the cloud's box", () => {
  test.each([
    ['off', CLOUD_OFF],
    ['not ready', CLOUD_NOT_READY],
  ])('the box is absent when the cloud is %s', async (_case, cloud) => {
    stubFetch(apiWithCloud(cloud))
    render(<App />)

    expect(await screen.findByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(box()).not.toBeInTheDocument()
    expect(screen.queryByText(CLOUD_LINE)).not.toBeInTheDocument()
  })

  test('the box is absent until health says the cloud is ready, and then it is there, unchecked, with its line', async () => {
    const health = deferred<Response>()
    stubFetch((path) => (path === '/api/health' ? health.promise : jsonResponse(answered('Answered.'))))
    render(<App />)

    expect(screen.getByRole('textbox', { name: LABEL })).toBeEnabled()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await act(async () => {
      health.resolve(jsonResponse(READY))
    })

    expect(tick()).not.toBeChecked()
    expect(tick().closest('form')).not.toBeNull()
    expect(screen.getByText(CLOUD_LINE)).toBeVisible()
  })

  test('ticked, the question is posted with useCloud true, and unticked again with false', async () => {
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    fireEvent.click(tick())
    ask('First question.')
    expect(await screen.findByText('Answered.')).toBeVisible()

    fireEvent.click(tick())
    ask('Second question.')
    expect(await screen.findByText('Answered.')).toBeVisible()

    expect(bodies(fetchMock)).toEqual([
      { question: 'First question.', useCloud: true },
      { question: 'Second question.', useCloud: false },
    ])
  })

  test('Try again, after a refusal, asks again with the tick as it was', async () => {
    let asks = 0
    const fetchMock = stubFetch(
      apiWithCloud(CLOUD_READY, () => jsonResponse(asks++ === 0 ? refused('INVALID_MODEL_OUTPUT') : answered('Answered.'))),
    )
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    fireEvent.click(tick())
    ask()
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    expect(bodies(fetchMock)).toEqual([
      { question: QUESTION, useCloud: true },
      { question: QUESTION, useCloud: true },
    ])
    expect(tick()).toBeChecked()
  })

  test('the choice is kept by the page alone: no store holds a trace of it', async () => {
    stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())
    expect(localStorage.length).toBe(0)

    fireEvent.click(tick())
    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    // The token is the one thing stored, as before, and nothing beside it.
    expect(sessionStorage.length).toBe(1)
    expect(localStorage.length).toBe(0)
    const stored = Object.keys(sessionStorage).map((key) => `${key}=${sessionStorage.getItem(key)}`).join('\n')
    for (const trace of ['cloud', 'useCloud', 'cloud-model', 'cloud.example']) {
      expect(stored).not.toContain(trace)
      expect(JSON.stringify(Object.keys(localStorage))).not.toContain(trace)
    }
  })

  test('the page makes no request to the provider: every request is to the API', async () => {
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    await openReadyAndTick()

    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

    expect(askedPaths(fetchMock)).toEqual(['/api/health', '/api/answers'])
  })

  test('a locked page never shows the box, and asks nothing', async () => {
    sessionStorage.clear()
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await act(async () => {})

    expect(screen.getByText(LOCKED)).toBeVisible()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  test('while the ticket is traded there is no box; the box comes with the page open and its health', async () => {
    sessionStorage.clear()
    location.hash = '#ticket=a-ticket-for-the-box_3c7d'
    const trade = deferred<Response>()
    const fetchMock = stubFetch((path) => (path === '/api/token' ? trade.promise : jsonResponse(READY)))
    render(<App />)

    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await act(async () => {
      trade.resolve(jsonResponse(TOKEN_GRANTED))
    })
    await waitFor(() => expect(box()).not.toBeNull())

    expect(askedPaths(fetchMock)).toEqual(['/api/token', '/api/health'])
  })

  test('a later read of health that no longer says ready takes the box away, and a tick left on it is not sent', async () => {
    let ready = true
    const fetchMock = stubFetch((path) => {
      if (path !== '/api/health') return jsonResponse(answered('Answered.'))
      return ready
        ? jsonResponse({ ...READY, status: 'DEGRADED', ollama: { state: 'UNREACHABLE', missingModels: [] } })
        : jsonResponse({ ...HEALTH_OK, cloud: CLOUD_NOT_READY })
    })
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())
    fireEvent.click(tick())
    expect(tick()).toBeChecked()

    ready = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(screen.queryByRole('checkbox')).not.toBeInTheDocument())

    ask()
    await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())
    expect(bodies(fetchMock)).toEqual([{ question: QUESTION, useCloud: false }])
  })
})

describe('what answered', () => {
  const ON_THIS_MACHINE = 'Answered by deepseek-r1:7b on this machine.'
  const BY_THE_CLOUD = 'Answered by the cloud model cloud-model at cloud.example.'

  test('an answer by the model on this machine ends by saying so, with its name', async () => {
    stubFetch(apiWithCloud(CLOUD_OFF))
    render(<App />)

    ask()
    expect(await screen.findByText(ON_THIS_MACHINE)).toBeVisible()
    expect(screen.queryByText(/^Answered by the cloud model/)).not.toBeInTheDocument()
  })

  test('an answer to a question left unticked ends the same way, with the box on the page', async () => {
    stubFetch(apiWithCloud(CLOUD_READY))
    render(<App />)
    await waitFor(() => expect(box()).not.toBeNull())

    ask()
    expect(await screen.findByText(ON_THIS_MACHINE)).toBeVisible()
    expect(screen.queryByText(/^Answered by the cloud model/)).not.toBeInTheDocument()
  })

  test('an answer to a ticked question ends by naming the cloud model and the host it came from', async () => {
    const fetchMock = stubFetch(apiWithCloud(CLOUD_READY, () => jsonResponse({ ...answered('Answered.'), model: CLOUD })))
    await openReadyAndTick()

    ask()
    expect(await screen.findByText(BY_THE_CLOUD)).toBeVisible()
    expect(bodies(fetchMock)).toEqual([{ question: QUESTION, useCloud: true }])
  })
})

describe('a question that failed on the cloud', () => {
  test.each(CLOUD_ROWS)(
    '%s is shown as the other failures are: in the live region, reached by the keyboard, with no Retry',
    async (code, line) => {
      stubFetch(apiWithCloud(CLOUD_READY, () => jsonResponse({ error: { code, message: CLOUD_MESSAGE } }, 503)))
      await openReadyAndTick()

      ask()
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent(line)
      expect(within(resultRegion()).getByRole('alert')).toBe(alert)
      await expectFocusOnResult()
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
      expect(document.body).not.toHaveTextContent(CLOUD_MESSAGE)
    },
  )

  test.each([
    ['ticked', true, 'CLOUD_BUSY'],
    ['unticked', false, 'ANSWER_TIMEOUT'],
  ])(
    'after a failure the question is still in the form and the box, %s, keeps it: Ask posts the question again with the choice kept',
    async (_case, useCloud, code) => {
      let asks = 0
      const fetchMock = stubFetch(
        apiWithCloud(CLOUD_READY, () =>
          jsonResponse(asks++ === 0 ? { error: { code, message: CLOUD_MESSAGE } } : answered('Answered.'), asks === 1 ? 503 : 200),
        ),
      )
      await openReadyAndTick()
      if (!useCloud) fireEvent.click(tick())

      ask()
      await screen.findByRole('alert')
      const field = screen.getByRole<HTMLInputElement>('textbox', { name: LABEL })
      expect(field).toHaveValue(QUESTION)
      expect(field).toBeEnabled()
      if (useCloud) expect(tick()).toBeChecked()
      else expect(tick()).not.toBeChecked()

      fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
      await waitFor(() => expect(screen.getByText('Answered.')).toBeVisible())

      expect(bodies(fetchMock)).toEqual([
        { question: QUESTION, useCloud },
        { question: QUESTION, useCloud },
      ])
    },
  )
})
