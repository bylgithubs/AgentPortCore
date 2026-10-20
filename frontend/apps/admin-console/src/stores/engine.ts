import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { EngineHealth } from '@agenthexcore/shared-lib'
import { engineApi } from '@agenthexcore/shared-lib'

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
      error.value = e?.message || '无法连接引擎'
    } finally {
      loading.value = false
    }
  }

  return { health, loading, error, fetchHealth }
})