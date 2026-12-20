import { expect, test } from 'vitest'
import config from './vite.config.ts'

// In development Vite serves the page and FastAPI the API, each on its own
// port. The page asks only its own origin, so this is what carries a question
// across. changeOrigin makes the Host header the API's own, which the API
// insists on.
test('in development, /api is forwarded to the API on its own port, with the Host of that address', () => {
  expect(config.server?.proxy?.['/api']).toEqual({
    target: 'http://127.0.0.1:8000',
    changeOrigin: true,
  })
})
