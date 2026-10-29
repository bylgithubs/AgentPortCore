import { defineStore } from 'pinia'
import { ref, reactive } from 'vue'
import type {
  PlanState,
  PlanStateResponse,
  PlanModifierResponse,
  SharedContextResponse,
  ExecutionTraceResponse,
  RollbackResponse,
} from '@agentportcore/shared-lib'
import { portApi } from '@agentportcore/shared-lib'

export const usePortStore = defineStore('port', () => {
  const planStates = reactive<Record<string, PlanState>>({})
  const planLoading = reactive<Record<string, boolean>>({})
  const sharedContexts = reactive<Record<string, SharedContextResponse>>({})
  const traces = reactive<Record<string, ExecutionTraceResponse>>({})
  const rollbackResult = ref<RollbackResponse | null>(null)
  const error = ref<string | null>(null)

  async function getPlanState(planId: string) {
    planLoading[planId] = true
    error.value = null
    try {
      const resp: PlanStateResponse = await portApi.getPlanState(planId)
      planStates[planId] = resp.state
      return resp
    } catch (e: any) {
      error.value = e?.message || `Failed to get plan ${planId} state`
    } finally {
      planLoading[planId] = false
    }
  }

  async function setPlanState(planId: string, state: PlanState) {
    try {
      await portApi.setPlanState(planId, state)
      planStates[planId] = state
    } catch (e: any) {
      error.value = e?.message || `Failed to set plan ${planId} state`
    }
  }

  async function insertStep(planId: string, step: Record<string, any>, afterStepId?: string) {
    try {
      const resp: PlanModifierResponse = await portApi.insertPlanStep(planId, {
        step_id: '',
        step,
        after_step_id: afterStepId ?? null,
      })
      return resp
    } catch (e: any) {
      error.value = e?.message || 'Failed to insert step'
      return null
    }
  }

  async function deleteStep(planId: string, stepId: string) {
    try {
      const resp: PlanModifierResponse = await portApi.deletePlanStep(planId, stepId)
      return resp
    } catch (e: any) {
      error.value = e?.message || `Failed to delete step ${stepId}`
      return null
    }
  }

  async function reorderSteps(planId: string, newOrder: string[]) {
    try {
      await portApi.reorderPlanSteps(planId, newOrder)
    } catch (e: any) {
      error.value = e?.message || 'Failed to reorder steps'
    }
  }

  async function replaceStep(planId: string, stepId: string, step: Record<string, any>) {
    try {
      const resp: PlanModifierResponse = await portApi.replacePlanStep(planId, stepId, {
        step_id: stepId,
        step,
      })
      return resp
    } catch (e: any) {
      error.value = e?.message || `Failed to replace step ${stepId}`
      return null
    }
  }

  async function readSharedContext(runId: string, key?: string) {
    try {
      const resp: SharedContextResponse = await portApi.readSharedContext(runId, key)
      sharedContexts[runId] = resp
      return resp
    } catch (e: any) {
      error.value = e?.message || `Failed to read shared context ${runId}`
    }
  }

  async function writeSharedContext(runId: string, key: string, value: any, writer: string) {
    try {
      await portApi.writeSharedContext(runId, { key, value, writer })
    } catch (e: any) {
      error.value = e?.message || 'Failed to write shared context'
    }
  }

  async function fetchTrace(sessionId: string) {
    try {
      const resp: ExecutionTraceResponse = await portApi.getExecutionTrace(sessionId)
      traces[sessionId] = resp
      return resp
    } catch (e: any) {
      error.value = e?.message || `Failed to fetch execution trace ${sessionId}`
    }
  }

  async function rollback(planId: string, checkpoint: string): Promise<RollbackResponse | null> {
    try {
      rollbackResult.value = await portApi.rollback({ plan_id: planId, checkpoint })
      return rollbackResult.value
    } catch (e: any) {
      error.value = e?.message || `Failed to rollback plan ${planId}`
      return null
    }
  }

  function clearError() {
    error.value = null
  }

  return {
    planStates,
    planLoading,
    sharedContexts,
    traces,
    rollbackResult,
    error,
    getPlanState,
    setPlanState,
    insertStep,
    deleteStep,
    reorderSteps,
    replaceStep,
    readSharedContext,
    writeSharedContext,
    fetchTrace,
    rollback,
    clearError,
  }
})