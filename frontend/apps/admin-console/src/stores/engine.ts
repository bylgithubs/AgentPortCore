import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { EngineHealth } from '@agentportcore/shared-lib'
import { engineApi } from '@agentportcore/shared-lib'

export const useEngineStore = defineStore('engine', () => {
  const health = ref<EngineHealth | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)

  async function fetchHealth() {
    loading.value = true
    error.value = null
    try {
      health.value = await engineApi.health()
    } catch (e: any) {
      error.value = e?.message || 'Failed to connect engine'
    } finally {
      loading.value = false
    }
  }

  return { health, loading, error, fetchHealth }
})