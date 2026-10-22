import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const engineProxy = env.VITE_ENGINE_PROXY_TARGET || 'http://localhost:5050'

  return {
    plugins: [vue()],
    base: '/admin/',
    resolve: {
      alias: { '@': path.resolve(__dirname, 'src') },
    },
    server: {
      port: 5174,
      proxy: {
        '/api/engine': {
          target: engineProxy,
          changeOrigin: true,
          rewrite: (p) => p.replace(/^\/api\/engine/, ''),
        },
      },
    },
    build: {
      outDir: path.resolve(__dirname, '../../deploy/dist/admin-console'),
      emptyOutDir: true,
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules')) {
              if (id.includes('element-plus') || id.includes('@element-plus')) return 'element-plus'
              if (id.includes('vue-') || id.includes('/pinia')) return 'vue-vendor'
              if (id.includes('@agentportcore')) return 'shared-lib'
              return 'vendor'
            }
          },
        },
      },
    },
  }
})