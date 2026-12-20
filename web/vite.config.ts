import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // In development Vite serves the page and FastAPI the API, each on its own
  // port. The page asks only its own origin, so this is what carries a
  // question across. changeOrigin makes the Host header the API's own, which
  // the API insists on.
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './vitest-setup.ts',
    // Vitest hands a test an empty string for a stylesheet, unless it is listed
    // here. Listed, a test can read one as text with `?raw`. jsdom still does
    // not apply it: a test that needs a rule puts the text into the document.
    css: { include: [/\/styles\/[^/]+\.css\?raw$/] },
    // A date is shown in the viewer's zone, so every test runs in one fixed
    // zone and none depends on the machine's.
    env: { TZ: 'Asia/Shanghai' },
  },
})
