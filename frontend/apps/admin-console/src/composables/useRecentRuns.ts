import { ref, onMounted } from 'vue'
import { engineApi, type RunSummary } from '@agentportcore/shared-lib'

interface Options {
  initial?: string
  autoSelectLatest?: boolean
  limit?: number
}

export function useRecentRuns(opts: Options = {}) {
  const runs = ref<RunSummary[]>([])
  const loading = ref(false)
  const selectedRunId = ref<string>(opts.initial || '')
  const autoSelect = opts.autoSelectLatest ?? true
  const limit = opts.limit ?? 50

  async function refresh() {
    loading.value = true
    try {
      const data = await engineApi.listAllRuns({ limit })
      runs.value = data.runs || []
      if (autoSelect && !selectedRunId.value && runs.value.length) {
        selectedRunId.value = runs.value[0].id
      }
    } catch {
      runs.value = []
    } finally {
      loading.value = false
    }
  }

  onMounted(refresh)

  return { runs, loading, selectedRunId, refresh }
}