import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// En desarrollo, /api va a la API local (en el contenedor lo hace nginx).
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': { target: 'http://localhost:8000', rewrite: p => p.replace(/^\/api/, '') } } },
})
