import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    port: 5180,
    proxy: {
      '^/admin': {
        target: 'http://localhost:5174',
        changeOrigin: true,
      },
      '^/': {
        target: 'http://localhost:5173',
        changeOrigin: true,
      },
    },
  },
})