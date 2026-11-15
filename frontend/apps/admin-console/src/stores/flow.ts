import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { components } from '@agentportcore/engine-ui-kit/api/generated'
import { flowApi } from '@agentportcore/shared-lib'

type FlowCreateRequest = components["schemas"]["FlowCreateRequest"]
type FlowCreateResponse = components["schemas"]["FlowCreateResponse"]
type FlowDetailResponse = components["schemas"]["FlowDetailResponse"]
type FlowListResponse = components["schemas"]["FlowListResponse"]

export const useFlowStore = defineStore('flow', () => {
  const flows = ref<FlowListResponse['flows']>([])
  const currentFlow = ref<FlowDetailResponse | null>(null)
  const loading = ref(false)
  const creating = ref(false)
  const error = ref<string | null>(null)

  const isEmpty = computed(() => flows.value.length === 0)

  async function fetchAll() {
    loading.value = true
    error.value = null
    try {
      const resp = await flowApi.list()
      flows.value = resp?.flows ?? []
    } catch (e: any) {
      error.value = e?.message || 'Failed to list flows'
    } finally {
      loading.value = false
    }
  }

  async function fetchById(flowId: string, version?: string) {
    loading.value = true
    error.value = null
    try {
      currentFlow.value = await flowApi.get(flowId, version)
    } catch (e: any) {
      error.value = e?.message || `Failed to get flow ${flowId}`
      currentFlow.value = null
    } finally {
      loading.value = false
    }
  }

  async function create(req: any): Promise<any> {
    creating.value = true
    error.value = null
    try {
      const resp = await flowApi.create(req)
      await fetchAll()
      return resp
    } catch (e: any) {
      error.value = e?.message || 'Failed to create flow'
      return null
    } finally {
      creating.value = false
    }
  }

  async function remove(flowId: string, version?: string) {
    try {
      await flowApi.delete(flowId, version)
      flows.value = flows.value.filter(f => f.flow_id !== flowId)
      if (currentFlow.value?.flow_id === flowId) {
        currentFlow.value = null
      }
    } catch (e: any) {
      error.value = e?.message || `Failed to delete flow ${flowId}`
    }
  }

  async function publish(flowId: string, version?: string): Promise<boolean> {
    try {
      const resp = await flowApi.publish(flowId, version)
      await fetchAll()
      return resp?.published ?? false
    } catch (e: any) {
      error.value = e?.message || `Failed to publish flow ${flowId}`
      return false
    }
  }

  async function run(flowId: string, req: any = {}): Promise<any> {
    try {
      return await flowApi.run(flowId, req)
    } catch (e: any) {
      error.value = e?.message || `Failed to run flow ${flowId}`
      return null
    }
  }

  return { flows, currentFlow, loading, creating, error, isEmpty, fetchAll, fetchById, create, remove, publish, run }
})