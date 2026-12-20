import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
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
