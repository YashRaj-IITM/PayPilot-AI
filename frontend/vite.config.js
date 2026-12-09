import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development the API calls go to Flask through this proxy, so the page
// and the API share one origin, exactly like the one-service deployment.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:5000' },
  },
})
