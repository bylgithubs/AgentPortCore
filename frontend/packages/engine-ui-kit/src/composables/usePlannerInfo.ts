import { ref, computed } from 'vue'
import { engineClient, subscribeRunEvents, isDAGEvent, type SSEEvent, type PlanDetailResponse } from '@agentportcore/shared-lib'

export interface PlannerInfo {
  plannerSource: string | null
  plannerReasoning: string | null
  baselinePlanId: string | null
  baselineSimilarity: number | null
  buildStrategy: string | null
  isNativeLLM: boolean
  isBaselineAdaptation: boolean
}

export function usePlannerInfo(planId?: string) {
  const planIdRef = ref(planId ?? '')
  const loading = ref(false)
  const error = ref<string | null>(null)
  const info = ref<PlannerInfo>({
    plannerSource: null,
    plannerReasoning: null,
    baselinePlanId: null,
    baselineSimilarity: null,
    buildStrategy: null,
    isNativeLLM: false,
    isBaselineAdaptation: false,
  })

  async function fetchPlannerInfo(pid?: string) {
    const target = pid ?? planIdRef.value
    if (!target) return
    loading.value = true
    error.value = null
    try {
      const detail = await engineClient.get<PlanDetailResponse>(`/v1/plans/${target}`).then(r => r.data)
      info.value = {
        plannerSource: detail.planner_source ?? null,
        plannerReasoning: detail.planner_reasoning ?? null,
        baselinePlanId: detail.baseline_plan_id ?? null,
        baselineSimilarity: detail.baseline_similarity ?? null,
        buildStrategy: detail.build_strategy ?? null,
        isNativeLLM: detail.planner_source === 'native_planner' || detail.planner_source === 'planner_agent',
        isBaselineAdaptation: detail.planner_source === 'baseline_adaptation',
      }
    } catch (e: any) {
      error.value = e?.message ?? String(e)
    } finally {
      loading.value = false
    }
  }

  const isLegacy = computed(() => !info.value.plannerSource)
  const hasReasoning = computed(() => !!info.value.plannerReasoning)

  let unsubscribe: (() => void) | null = null

  function subscribeFromRun(runId: string) {
    unsubscribe?.()
    const dagUpdateTypes = new Set(['dag_plan', 'dag_plan_updated'])
    unsubscribe = subscribeRunEvents({
      runId,
      onEvent: (evt: SSEEvent) => {
        if (!isDAGEvent(evt) || !dagUpdateTypes.has(evt.event_type)) return
        const payload = evt.payload
        if (payload?.planner_source) {
          info.value.plannerSource = payload.planner_source
          info.value.isNativeLLM = payload.planner_source === 'native_planner'
        }
        if (payload?.planner_reasoning) info.value.plannerReasoning = payload.planner_reasoning
        if (payload?.baseline_plan_id) info.value.baselinePlanId = payload.baseline_plan_id
        if (payload?.baseline_similarity != null) info.value.baselineSimilarity = payload.baseline_similarity
      },
    })
    return unsubscribe
  }

  function cleanup() {
    unsubscribe?.()
    unsubscribe = null
  }

  return {
    info,
    loading,
    error,
    isLegacy,
    hasReasoning,
    fetchPlannerInfo,
    subscribeFromRun,
    cleanup,
  }
}