import { render, screen, within } from '@testing-library/react'
import type { AnswerBody, Citation } from '../types'
import { AnswerView } from './AnswerView'
import globalCss from '../styles/global.css?raw'

// jsdom does not apply a stylesheet on its own, so the page's stylesheet is
// put into the document once for this file.
beforeAll(() => {
  const style = document.createElement('style')
  style.textContent = globalCss
  document.head.append(style)
})

function citation(overrides: Partial<Citation> = {}): Citation {
  return {
    chatId: 1,
    chatName: 'Anna',
    messageId: 9,
    sentAt: '2019-04-12T06:00:00Z',
    sender: 'me',
    excerpt: 'I signed the lease today.',
    ...overrides,
  }
}

function answer(text: string, citations: Citation[] = []): AnswerBody {
  return { text, citations }
}

// The first test of this area. The answer is model output written over what
// other people said, and none of it may become markup.
test('an answer of HTML is shown as its text and makes no element', () => {
  render(<AnswerView answer={answer('<script>alert(1)</script><img src=x onerror=alert(1)>')} />)

  const shown = screen.getByText('<script>alert(1)</script><img src=x onerror=alert(1)>')
  expect(shown).toBeVisible()
  expect(document.querySelector('script')).toBeNull()
  expect(document.querySelector('img')).toBeNull()
})

test('an excerpt holding HTML is shown as its text and makes no element', () => {
  render(
    <AnswerView
      answer={answer('She moved in 2019.', [
        citation({ excerpt: '<a href="javascript:alert(1)">open me</a>' }),
      ])}
    />,
  )

  expect(screen.getByText('<a href="javascript:alert(1)">open me</a>')).toBeVisible()
  expect(document.querySelector('a')).toBeNull()
})

// Testing Library collapses the whitespace of an element's text before it
// compares, so these two tests turn that off: the breaks must be there.
test('the answer keeps its line breaks, in an element that preserves them', () => {
  render(<AnswerView answer={answer('She moved in 2019.\n\nThe lease was signed in April.')} />)

  const shown = screen.getByText('She moved in 2019.\n\nThe lease was signed in April.', {
    collapseWhitespace: false,
  })
  expect(shown.textContent).toBe('She moved in 2019.\n\nThe lease was signed in April.')
  expect(shown).toHaveStyle({ whiteSpace: 'pre-wrap' })
})

test('an excerpt keeps its line breaks, in an element that preserves them', () => {
  render(<AnswerView answer={answer('At night.', [citation({ excerpt: 'See you\nat nine' })])} />)

  const shown = screen.getByText('See you\nat nine', { collapseWhitespace: false })
  expect(shown.textContent).toBe('See you\nat nine')
  expect(shown).toHaveStyle({ whiteSpace: 'pre-wrap' })
})

test('Sources lists one entry per citation, in the order the server sent them', () => {
  render(
    <AnswerView
      answer={answer('In 2019.', [
        citation({ chatId: 1, chatName: 'Anna', messageId: 9, excerpt: 'I signed the lease today.' }),
        citation({
          chatId: 2,
          chatName: 'Mum',
          messageId: 4,
          sentAt: '2019-04-13T06:00:00Z',
          sender: 'Mum',
          excerpt: 'So when do you go?',
        }),
        citation({
          chatId: 3,
          chatName: 'Work chat',
          messageId: 7,
          sentAt: '2019-04-20T06:00:00Z',
          sender: 'me',
          excerpt: 'Handing in my notice.',
        }),
      ])}
    />,
  )

  const entries = within(screen.getByRole('list', { name: 'Sources' })).getAllByRole('listitem')
  expect(entries).toHaveLength(3)
  expect(within(entries[0]).getByText('Anna · you · 12 April 2019')).toBeInTheDocument()
  expect(within(entries[0]).getByText('I signed the lease today.')).toBeInTheDocument()
  expect(within(entries[1]).getByText('Mum · Mum · 13 April 2019')).toBeInTheDocument()
  expect(within(entries[1]).getByText('So when do you go?')).toBeInTheDocument()
  expect(within(entries[2]).getByText('Work chat · you · 20 April 2019')).toBeInTheDocument()
  expect(within(entries[2]).getByText('Handing in my notice.')).toBeInTheDocument()
})

test("the owner's own messages are shown as you, and another sender by name", () => {
  render(<AnswerView answer={answer('In 2019.', [citation()])} />)

  expect(screen.getByText('Anna · you · 12 April 2019')).toBeInTheDocument()
})

test('a chat without a name is shown by its number', () => {
  render(<AnswerView answer={answer('In 2019.', [citation({ chatId: 123, chatName: null })])} />)

  expect(screen.getByText('chat 123 · you · 12 April 2019')).toBeInTheDocument()
})

// A date is shown in the viewer's zone, and the Vitest config fixes that zone
// for every test at Asia/Shanghai, where 23:30 UTC is already the next day.
test("the date is the viewer's: 23:30 UTC on 12 April is 13 April in this zone", () => {
  render(<AnswerView answer={answer('At night.', [citation({ sentAt: '2019-04-12T23:30:00Z' })])} />)

  expect(screen.getByText('Anna · you · 13 April 2019')).toBeInTheDocument()
})

test('a message without a time has no date in its entry', () => {
  render(<AnswerView answer={answer('Once.', [citation({ sentAt: null })])} />)

  expect(screen.getByText('Anna · you')).toBeInTheDocument()
})

test('a time the page cannot read is shown as the server sent it', () => {
  render(<AnswerView answer={answer('Once.', [citation({ sentAt: 'yesterday' })])} />)

  expect(screen.getByText('Anna · you · yesterday')).toBeInTheDocument()
})

test('an excerpt longer than 200 characters is cut there', () => {
  render(<AnswerView answer={answer('Long.', [citation({ excerpt: 'x'.repeat(201) })])} />)

  expect(screen.getByText('x'.repeat(200))).toBeInTheDocument()
})

test('an excerpt of exactly 200 characters is shown whole', () => {
  render(<AnswerView answer={answer('Long.', [citation({ excerpt: 'x'.repeat(200) })])} />)

  expect(screen.getByText('x'.repeat(200))).toBeInTheDocument()
})

test('an excerpt is cut by code points, as the server cuts it, so no emoji is lost', () => {
  // 150 emoji are 300 UTF-16 code units and 150 code points.
  const emoji = '\u{1F600}'
  render(<AnswerView answer={answer('Fun.', [citation({ excerpt: emoji.repeat(150) })])} />)

  expect(screen.getByText(emoji.repeat(150))).toBeInTheDocument()
})

test('no Sources heading when the answer rests on no message', () => {
  render(<AnswerView answer={answer('Nothing to cite.')} />)

  expect(screen.getByText('Nothing to cite.')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Sources' })).not.toBeInTheDocument()
})
