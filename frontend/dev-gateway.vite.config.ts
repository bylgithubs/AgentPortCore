import { defineConfig } from 'vite'
import http from 'node:http'

const ENGINE_TARGET = process.env.AGENTHEXCORE_ENGINE_URL || 'http://localhost:5050'

async function fetchJson(url: string): Promise<any> {
  return new Promise((resolve) => {
    http.get(url, (res) => {
      let data = ''
      res.on('data', (chunk) => (data += chunk))
      res.on('end', () => {
        try { resolve(data ? JSON.parse(data) : null) } catch { resolve(null) }
      })
    }).on('error', () => resolve(null))
  })
}

export default defineConfig({
  server: {
    port: 5180,
    proxy: {
      '^/api/engine': {
        target: ENGINE_TARGET,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api\/engine/, ''),
      },
      '^/api/product': {
        target: 'http://localhost:5060',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api\/product/, ''),
      },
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

  configureServer(server) {
    server.middlewares.use('/api/bff/runs-summary', async (req, res) => {
      const url = new URL(req.url || '/', `http://${req.headers.host}`)
      const runId = url.searchParams.get('run_id') || url.pathname.split('/').pop()

      if (!runId) {
        res.statusCode = 400
        res.setHeader('Content-Type', 'application/json')
        res.end(JSON.stringify({ error: 'run_id required' }))
        return
      }

      const [health, planState, execTrace] = await Promise.all([
        fetchJson(`${ENGINE_TARGET}/v1/health`),
        fetchJson(`${ENGINE_TARGET}/v1/plans/${encodeURIComponent(runId)}/state`),
        fetchJson(`${ENGINE_TARGET}/v1/execution-trace/${encodeURIComponent(runId)}`),
      ])

      res.statusCode = 200
      res.setHeader('Content-Type', 'application/json')
      res.end(JSON.stringify({
        run_id: runId,
        timestamp: new Date().toISOString(),
        engine: health?.engine_slug ?? 'unknown',
        engine_version: health?.version,
        plan_state: planState,
        execution_trace: execTrace?.trace ?? {},
        run_available: Boolean(planState),
      }, null, 2))
    })
  },
})