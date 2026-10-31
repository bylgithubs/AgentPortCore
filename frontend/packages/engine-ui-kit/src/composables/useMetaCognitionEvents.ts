import { ref, computed } from 'vue'
import { subscribeRunEvents, type SSEEvent } from '@agentportcore/shared-lib'

export interface MetaCognitionWaveResult {
  waveIndex: number
  action: 'continue' | 'replan' | 'expand' | 'finish_early' | 'hitl'
  confidence: number
  reason: string
  suggestion: string
  ts: number
}

export function useMetaCognitionEvents() {
  const waves = ref<MetaCognitionWaveResult[]>([])
  const latest = ref<MetaCognitionWaveResult | null>(null)
  const lastAction = ref<string | null>(null)
  const confidenceAvg = computed(() => {
    if (waves.value.length === 0) return 0
    const sum = waves.value.reduce((s, w) => s + w.confidence, 0)
    return Math.round((sum / waves.value.length) * 1000) / 1000
  })
  const actionCounts = computed(() => {
    const counts: Record<string, number> = {}
    for (const w of waves.value) counts[w.action] = (counts[w.action] ?? 0) + 1
    return counts
  })

  let unsubscribe: (() => void) | null = null

  function subscribe(runId: string) {
    unsubscribe?.()
    const mcTypes = new Set(['meta_cognition_wave', 'dag_meta_cognition'])
    unsubscribe = subscribeRunEvents({
      runId,
      onEvent: (evt: SSEEvent) => {
        if (!mcTypes.has(evt.event_type)) return
        const payload = evt.payload
        if (!payload) return
        const result: MetaCognitionWaveResult = {
          waveIndex: payload.wave_index ?? payload.waveIndex ?? waves.value.length,
          action: payload.action ?? 'continue',
          confidence: payload.confidence ?? 0,
          reason: payload.reason ?? '',
          suggestion: payload.suggestion ?? '',
          ts: evt.ts,
        }
        waves.value.push(result)
        latest.value = result
        lastAction.value = result.action
      },
    })
    return unsubscribe
  }

  function reset() {
    waves.value = []
    latest.value = null
    lastAction.value = null
  }

  function cleanup() {
    unsubscribe?.()
    unsubscribe = null
  }

  return {
    waves,
    latest,
    lastAction,
    confidenceAvg,
    actionCounts,
    subscribe,
    reset,
    cleanup,
  }
}