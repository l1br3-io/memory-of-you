import { render, screen } from '@testing-library/react'
import App from './App'

test('the page renders with its heading', () => {
  render(<App />)

  expect(screen.getByRole('heading', { level: 1, name: 'Memory of you' })).toBeInTheDocument()
})
