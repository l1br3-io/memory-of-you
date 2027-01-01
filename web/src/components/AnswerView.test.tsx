import { render, screen, within } from '@testing-library/react'
import type { AnswerBody, Citation, ModelInfo } from '../types'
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
    source: 'telegram',
    sourceLabel: 'Telegram',
    ...overrides,
  }
}

function answer(text: string, citations: Citation[] = []): AnswerBody {
  return { text, citations }
}

// The model that answered, each way it can be named.
const LOCAL: ModelInfo = { kind: 'local', name: 'deepseek-r1:7b' }
const CLOUD: ModelInfo = { kind: 'cloud', name: 'cloud-model' }

// The first test of this area. The answer is model output written over what
// other people said, and none of it may become markup.
test('an answer of HTML is shown as its text and makes no element', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('<script>alert(1)</script><img src=x onerror=alert(1)>')} />)

  const shown = screen.getByText('<script>alert(1)</script><img src=x onerror=alert(1)>')
  expect(shown).toBeVisible()
  expect(document.querySelector('script')).toBeNull()
  expect(document.querySelector('img')).toBeNull()
})

test('an excerpt holding HTML is shown as its text and makes no element', () => {
  render(
    <AnswerView
      model={LOCAL}
      host={null}
      ttsReady={false}
      onUnauthorized={() => {}}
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
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('She moved in 2019.\n\nThe lease was signed in April.')} />)

  const shown = screen.getByText('She moved in 2019.\n\nThe lease was signed in April.', {
    collapseWhitespace: false,
  })
  expect(shown.textContent).toBe('She moved in 2019.\n\nThe lease was signed in April.')
  expect(shown).toHaveStyle({ whiteSpace: 'pre-wrap' })
})

test('an excerpt keeps its line breaks, in an element that preserves them', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('At night.', [citation({ excerpt: 'See you\nat nine' })])} />)

  const shown = screen.getByText('See you\nat nine', { collapseWhitespace: false })
  expect(shown.textContent).toBe('See you\nat nine')
  expect(shown).toHaveStyle({ whiteSpace: 'pre-wrap' })
})

test('Sources lists one entry per citation, in the order the server sent them', () => {
  render(
    <AnswerView
      model={LOCAL}
      host={null}
      ttsReady={false}
      onUnauthorized={() => {}}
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

// An entry of another source begins with its label: the text the server sends
// for it. A Telegram entry names no source, as it always has.
test('an entry of another source begins with its label, then the name, the sender and the date', () => {
  render(
    <AnswerView
      model={LOCAL}
      host={null}
      ttsReady={false}
      onUnauthorized={() => {}}
      answer={answer('In May.', [
        citation({
          source: 'sample',
          sourceLabel: 'Sample',
          chatName: 'Trip plans',
          messageId: 3,
          sentAt: '2024-05-03T09:00:00Z',
          excerpt: 'Book the train',
        }),
        citation({ source: 'sample', sourceLabel: 'Sample', chatName: 'Notes', sentAt: null }),
      ])}
    />,
  )

  const entries = within(screen.getByRole('list', { name: 'Sources' })).getAllByRole('listitem')
  expect(within(entries[0]).getByText('Sample · Trip plans · you · 3 May 2024')).toBeInTheDocument()
  expect(within(entries[0]).getByText('Book the train')).toBeInTheDocument()
  expect(within(entries[1]).getByText('Sample · Notes · you')).toBeInTheDocument()
})

test('an entry of Telegram is as it was, naming no source', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.', [citation()])} />)

  expect(screen.getByText('Anna · you · 12 April 2019')).toBeInTheDocument()
  expect(screen.queryByText(/Telegram/)).toBeNull()
})

test('a source label holding HTML is shown as its text and makes no element', () => {
  render(
    <AnswerView
      model={LOCAL}
      host={null}
      ttsReady={false}
      onUnauthorized={() => {}}
      answer={answer('In May.', [citation({ source: 'sample', sourceLabel: '<img src=x onerror=alert(1)>', sentAt: null })])}
    />,
  )

  expect(screen.getByText('<img src=x onerror=alert(1)> · Anna · you')).toBeVisible()
  expect(document.querySelector('img')).toBeNull()
})

test("the owner's own messages are shown as you, and another sender by name", () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.', [citation()])} />)

  expect(screen.getByText('Anna · you · 12 April 2019')).toBeInTheDocument()
})

test('a chat without a name is shown by its number', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.', [citation({ chatId: 123, chatName: null })])} />)

  expect(screen.getByText('chat 123 · you · 12 April 2019')).toBeInTheDocument()
})

// A date is shown in the viewer's zone, and the Vitest config fixes that zone
// for every test at Asia/Shanghai, where 23:30 UTC is already the next day.
test("the date is the viewer's: 23:30 UTC on 12 April is 13 April in this zone", () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('At night.', [citation({ sentAt: '2019-04-12T23:30:00Z' })])} />)

  expect(screen.getByText('Anna · you · 13 April 2019')).toBeInTheDocument()
})

test('a message without a time has no date in its entry', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Once.', [citation({ sentAt: null })])} />)

  expect(screen.getByText('Anna · you')).toBeInTheDocument()
})

test('a time the page cannot read is shown as the server sent it', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Once.', [citation({ sentAt: 'yesterday' })])} />)

  expect(screen.getByText('Anna · you · yesterday')).toBeInTheDocument()
})

test('an excerpt longer than 200 characters is cut there', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Long.', [citation({ excerpt: 'x'.repeat(201) })])} />)

  expect(screen.getByText('x'.repeat(200))).toBeInTheDocument()
})

test('an excerpt of exactly 200 characters is shown whole', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Long.', [citation({ excerpt: 'x'.repeat(200) })])} />)

  expect(screen.getByText('x'.repeat(200))).toBeInTheDocument()
})

test('an excerpt is cut by code points, as the server cuts it, so no emoji is lost', () => {
  // 150 emoji are 300 UTF-16 code units and 150 code points.
  const emoji = '\u{1F600}'
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Fun.', [citation({ excerpt: emoji.repeat(150) })])} />)

  expect(screen.getByText(emoji.repeat(150))).toBeInTheDocument()
})

test('no Sources heading when the answer rests on no message', () => {
  render(<AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('Nothing to cite.')} />)

  expect(screen.getByText('Nothing to cite.')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Sources' })).not.toBeInTheDocument()
})

// Who answered is said at the end of the answer, after what it rests on: the
// model on this machine by its name, the cloud model by its name and the host
// it came from.

test('an answer by the model on this machine ends by saying so, with its name', () => {
  const { container } = render(
    <AnswerView model={LOCAL} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.', [citation()])} />,
  )

  const line = screen.getByText('Answered by deepseek-r1:7b on this machine.')
  expect(line).toBeVisible()
  expect(container.querySelector('.answer')?.lastElementChild).toBe(line)
})

test('an answer by the cloud model ends by saying so, with its name and the host it came from', () => {
  const { container } = render(
    <AnswerView model={CLOUD} host="cloud.example" ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.')} />,
  )

  const line = screen.getByText('Answered by the cloud model cloud-model at cloud.example.')
  expect(line).toBeVisible()
  expect(container.querySelector('.answer')?.lastElementChild).toBe(line)
})

test('a cloud answer whose host the page does not know names the model alone', () => {
  render(<AnswerView model={CLOUD} host={null} ttsReady={false} onUnauthorized={() => {}} answer={answer('In 2019.')} />)

  expect(screen.getByText('Answered by the cloud model cloud-model.')).toBeVisible()
})

test('a model name or host holding HTML is shown as its text and makes no element', () => {
  render(
    <AnswerView
      model={{ kind: 'cloud', name: '<img src=x onerror=alert(1)>' }}
      host="<script>alert(1)</script>"
      ttsReady={false}
      onUnauthorized={() => {}}
      answer={answer('In 2019.')}
    />,
  )

  expect(
    screen.getByText('Answered by the cloud model <img src=x onerror=alert(1)> at <script>alert(1)</script>.'),
  ).toBeVisible()
  expect(document.querySelector('img')).toBeNull()
  expect(document.querySelector('script')).toBeNull()
})

// The reading's button is the view's: it shows beside the text when health
// said the reading's files are there, and not otherwise. What a press does
// is the hook's, on fakes of its own in its file.
describe('the reading aloud button', () => {
  test('with ttsReady, Read aloud stands beside the answer text', () => {
    render(
      <AnswerView
        model={LOCAL}
        host={null}
        ttsReady={true}
        onUnauthorized={() => {}}
        answer={answer('She moved in 2019.')}
      />,
    )

    expect(screen.getByRole('button', { name: 'Read aloud' })).toBeInTheDocument()
    expect(screen.getByText('She moved in 2019.')).toBeInTheDocument()
  })

  test('without ttsReady, there is no button', () => {
    render(
      <AnswerView
        model={LOCAL}
        host={null}
        ttsReady={false}
        onUnauthorized={() => {}}
        answer={answer('She moved in 2019.')}
      />,
    )

    expect(screen.queryByRole('button', { name: 'Read aloud' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
  })
})
