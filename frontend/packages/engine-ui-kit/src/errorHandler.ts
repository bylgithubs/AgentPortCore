import type { App } from 'vue'

type ReportFn = (err: unknown, instance?: unknown, info?: string) => void

export function installErrorHandler(app: App, options?: { report?: ReportFn }): void {
  const original = app.config.errorHandler
  app.config.errorHandler = (err: unknown, instance: any, info: string) => {
    console.error('[AgentHexCore UI Error]', err, info)
    try {
      options?.report?.(err, instance, info)
    } catch {
      console.error('[AgentHexCore Error] report handler threw:', err)
    }
    original?.(err, instance, info)
  }

  window.addEventListener('unhandledrejection', (event) => {
    console.error('[AgentHexCore Unhandled Promise]', event.reason)
    options?.report?.(event.reason)
  })
}