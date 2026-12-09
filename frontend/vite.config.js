// Vite is the tool that runs our React code in development and bundles it for production.
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // During development (npm run dev) the page runs on port 5173 and forwards /api calls
  // to our FastAPI backend on port 8001. After "npm run build", FastAPI serves the page itself.
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8001' } },
})
