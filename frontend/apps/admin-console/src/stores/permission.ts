import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import {
  iamApi,
  type IamMetaResponse,
  type MyPermissionsResponse,
} from '@agentportcore/shared-lib'

export const usePermissionStore = defineStore('permission', () => {
  const meta = ref<IamMetaResponse | null>(null)
  const mine = ref<MyPermissionsResponse | null>(null)
  const loaded = ref(false)
  const loading = ref(false)

  const systemActions = computed(() => new Set(mine.value?.system_actions ?? []))
  const role = computed(() => mine.value?.role ?? '')

  function canSystemAction(action: string): boolean {
    return systemActions.value.has(action)
  }

  function canManage(): boolean {
    return canSystemAction('system:manage')
  }

  async function load(force = false): Promise<void> {
    if (loaded.value && !force) return
    loading.value = true
    try {
      const [m, p] = await Promise.all([iamApi.getMeta(), iamApi.getMyPermissions()])
      meta.value = m
      mine.value = p
      loaded.value = true
    } finally {
      loading.value = false
    }
  }

  function reset(): void {
    meta.value = null
    mine.value = null
    loaded.value = false
  }

  return {
    meta,
    mine,
    loaded,
    loading,
    systemActions,
    role,
    canSystemAction,
    canManage,
    load,
    reset,
  }
})