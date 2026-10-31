import { ref, computed } from 'vue'
import { subscribeRunEvents, isDAGEvent, type SSEEvent } from '@agentportcore/shared-lib'

export interface DynamicNodeEvent {
  nodeId: string
  agentSlug: string
  description: string
  operation: 'append' | 'insert_before' | 'insert_after' | 'remove'
  waveAfter: number | null
  ts: number
}

export interface DynamicNodeState {
  totalAdded: number
  totalRemoved: number
  events: DynamicNodeEvent[]
  isEnabled: boolean
}

export function useDynamicNodeState() {
  const state = ref<DynamicNodeState>({
    totalAdded: 0,
    totalRemoved: 0,
    events: [],
    isEnabled: false,
  })

  const latestEvent = computed(() =>
    state.value.events.length > 0 ? state.value.events[state.value.events.length - 1] : null,
  )
  const addedNodeIds = computed(() =>
    state.value.events.filter(e => e.operation !== 'remove').map(e => e.nodeId),
  )

  let unsubscribe: (() => void) | null = null

  function subscribe(runId: string) {
    unsubscribe?.()
    const dynTypes = new Set(['dag_node_appended', 'dag_node_inserted', 'dag_node_removed', 'dag_plan_updated'])
    unsubscribe = subscribeRunEvents({
      runId,
      onEvent: (evt: SSEEvent) => {
        if (!isDAGEvent(evt) && !dynTypes.has(evt.event_type)) return

        const op: DynamicNodeEvent['operation'] | null =
          evt.event_type === 'dag_node_appended' ? 'append' :
          evt.event_type === 'dag_node_inserted' ? 'insert_after' :
          evt.event_type === 'dag_node_removed' ? 'remove' : null

        if (!op) return

        const payload = evt.payload
        const nodeId = payload.node_id ?? payload.nodeId
        if (!nodeId) return

        const event: DynamicNodeEvent = {
          nodeId,
          agentSlug: payload.agent_slug ?? payload.agentSlug ?? '',
          description: payload.description ?? '',
          operation: op,
          waveAfter: payload.wave_after ?? payload.waveAfter ?? null,
          ts: evt.ts,
        }

        state.value.events.push(event)
        if (op === 'remove') {
          state.value.totalRemoved += 1
        } else {
          state.value.totalAdded += 1
        }
        state.value.isEnabled = true
      },
    })
    return unsubscribe
  }

  function reset() {
    state.value = {
      totalAdded: 0,
      totalRemoved: 0,
      events: [],
      isEnabled: false,
    }
  }

  function cleanup() {
    unsubscribe?.()
    unsubscribe = null
  }

  return {
    state,
    latestEvent,
    addedNodeIds,
    subscribe,
    reset,
    cleanup,
  }
}