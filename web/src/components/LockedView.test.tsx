import { render, screen } from '@testing-library/react'
import globalCss from '../styles/global.css?raw'
import { LockedView } from './LockedView'

const SENTENCE = 'This page opens with just open, or with the address that just link prints.'

test('the sentence is in the document as text, and nothing else is', () => {
  const { container } = render(<LockedView />)

  expect(container.children).toHaveLength(1)
  const [only] = container.children
  expect(only.textContent).toBe(SENTENCE)
  expect(only.childNodes).toHaveLength(1)
  expect(only.firstChild?.nodeType).toBe(Node.TEXT_NODE)
  expect(screen.getByText(SENTENCE)).toBe(only)
  expect(only).toBeVisible()
})

test('the query by role finds the sentence, as a status and as nothing else', () => {
  render(<LockedView />)

  expect(screen.getByRole('status')).toHaveTextContent(SENTENCE)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
})

test('it takes its looks from the page: a class the stylesheet defines, and no style of its own', () => {
  const { container } = render(<LockedView />)
  const [only] = container.children

  expect(only.getAttribute('style')).toBeNull()
  expect(only.classList.length).toBeGreaterThan(0)
  for (const name of only.classList) {
    expect(globalCss).toMatch(new RegExp(`^\\.${name}\\s*\\{`, 'm'))
  }
})
