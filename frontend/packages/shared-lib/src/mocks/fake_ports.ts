// @ts-nocheck
/**
 * Port 协议 Fake 实现 — 让前端在无后端时独立开发/测试
 *
 * 所有方法返回预定义值或简单模拟，不发起任何网络请求。
 * 可在单元测试中通过 vi.mock('@agentportcore/shared-lib/mocks') 注入。
 */

import type {
  PermissionPort,
  QuotaPort,
  ConsistencyPort,
  DataModelPort,
  EngineServicePort,
  ToolRiskPort,
  CoreFacadePort,
  PlanningPort,
  DynamicCollaborationPort,
  SemanticPort,
  InterventionPort,
  DynamicPortBundlePort,
} from '../types/ports'

// ============================================================================
// Stable Core Fake Ports
// ============================================================================

export class FakePermissionPort implements PermissionPort {
  check(_subject: string, _action: string, _resource: string): boolean {
    return true
  }
  setRole(_subject: string, _role: string): void {}
}

export class FakeQuotaPort implements QuotaPort {
  async check(_agentSlug: string, _cost?: number): Promise<boolean> {
    return true
  }
  async consume(_agentSlug: string, _cost?: number): Promise<void> {}
  async checkMultiDimension(
    _agentSlug: string,
    _opts?: { tokens?: number; calls?: number; durationS?: number; concurrency?: number }
  ): Promise<Record<string, boolean>> {
    return { tokens: true, calls: true, duration: true, concurrency: true }
  }
  async getStatus(agentSlug: string): Promise<Record<string, unknown>> {
    return { agent_slug: agentSlug, tokens_used: 0, calls_used: 0, remaining: 10000 }
  }
}

export class FakeConsistencyPort implements ConsistencyPort {
  async acquireLease(_resource: string, _holder: string, _ttl: number): Promise<boolean> {
    return true
  }
  async releaseLease(_resource: string, _holder: string): Promise<void> {}
}

const _fakeStore: Map<string, Map<string, unknown>> = new Map()

export class FakeDataModelPort implements DataModelPort {
  private _bucket(model: string): Map<string, unknown> {
    if (!_fakeStore.has(model)) _fakeStore.set(model, new Map())
    return _fakeStore.get(model)!
  }
  async get(model: string, key: string): Promise<unknown | null> {
    return this._bucket(model).get(key) ?? null
  }
  async save(model: string, key: string, data: unknown): Promise<void> {
    this._bucket(model).set(key, data)
  }
  async delete(model: string, key: string): Promise<boolean> {
    return this._bucket(model).delete(key)
  }
  async list(model: string, limit = 50): Promise<unknown[]> {
    return [...this._bucket(model).values()].slice(0, limit)
  }
  async query(model: string, _filterExpr?: Record<string, unknown>): Promise<unknown[]> {
    return this.list(model)
  }
}

export class FakeEngineServicePort implements EngineServicePort {
  async route(_engineType: string, _kwargs?: Record<string, unknown>): Promise<unknown | null> {
    return { engine: _engineType, status: "ok" }
  }
}

export class FakeToolRiskPort implements ToolRiskPort {
  assessTool(_toolName: string, _toolArgs?: Record<string, unknown> | null): unknown {
    return { risk_level: "low", reason: "fake — no real assessment" }
  }
}

export class FakeCoreFacadePort implements CoreFacadePort {
  readonly permission = new FakePermissionPort()
  readonly quota = new FakeQuotaPort()
  readonly consistency = new FakeConsistencyPort()
  readonly dataModel = new FakeDataModelPort()
  readonly engineService = new FakeEngineServicePort()
  readonly toolRisk = new FakeToolRiskPort()
}

// ============================================================================
// Dynamic Core Fake Ports
// ============================================================================

export class FakePlanningPort implements PlanningPort {
  async buildGraph(intent: string, availableAgents: Array<Record<string, unknown>>): Promise<unknown> {
    return {
      plan_id: `fake-plan-${Date.now()}`,
      intent,
      waves: [[{ node_id: "n1", agent: availableAgents[0]?.slug ?? "agent", task: intent }]],
      total_nodes: 1,
    }
  }
  async executePlan(_plan: unknown, _context: Record<string, unknown>): Promise<Record<string, unknown>> {
    return { status: "completed", results: [], latency_ms: 42 }
  }
  async replan(_sessionId: string, _failedNodeId: string, _reason: string): Promise<unknown | null> {
    return null
  }
}

export class FakeDynamicCollaborationPort implements DynamicCollaborationPort {
  async routeFederation(_task: string, _engineType?: string | null): Promise<unknown> {
    return { engine_id: "fake-local", engine_type: _engineType ?? "general" }
  }
  async waveExecute(_dagPlan: unknown, _context: Record<string, unknown>): Promise<unknown[]> {
    return [{ node_id: "n1", status: "completed" }]
  }
  async weightedConsensus(proposals: Array<Record<string, unknown>>, _weights: Record<string, number>): Promise<number> {
    return proposals.length > 0 ? 1 : 0
  }
  async executeViaDeepagents(
    user_input: string,
    subtasks: Array<Record<string, unknown>>,
    agents: Array<Record<string, unknown>>,
    _maxDepth?: number,
    _timeoutS?: number
  ): Promise<unknown> {
    return {
      user_input,
      subtasks_count: subtasks.length,
      agents_count: agents.length,
      final_answer: `Fake DeepAgents response to: ${user_input}`,
      tool_calls: [],
      reasoning_traces: [],
    }
  }
}

export class FakeSemanticPort implements SemanticPort {
  async classifyIntent(userInput: string): Promise<string> {
    if (/代码|重构|实现/.test(userInput)) return "code"
    if (/分析|报告|总结/.test(userInput)) return "analysis"
    return "general"
  }
  async decompose(userInput: string): Promise<Array<Record<string, unknown>>> {
    return [{ step_id: "s1", description: userInput, depth: 1 }]
  }
  async matchAgents(_subtask: Record<string, unknown>, agents: Array<Record<string, unknown>>): Promise<Array<Record<string, unknown>>> {
    return agents.slice(0, 3)
  }
}

export class FakeInterventionPort implements InterventionPort {
  async requestHuman(nodeId: string, reason: string): Promise<Record<string, unknown>> {
    return { node_id: nodeId, reason, approved: true, decision: "approved" }
  }
  async requestClarification(_question: string, _context: Record<string, unknown>): Promise<string> {
    return "Auto-approved clarification"
  }
  async evaluate(output: unknown, level: 'l1' | 'l2' | 'l3' = 'l1'): Promise<Record<string, unknown>> {
    return { level, score: 0.9, passed: true, feedback: "fake evaluation" }
  }
}

export class FakeDynamicPortBundlePort implements DynamicPortBundlePort {
  readonly planning = new FakePlanningPort()
  readonly collaboration = new FakeDynamicCollaborationPort()
  readonly semantic = new FakeSemanticPort()
  readonly intervention = new FakeInterventionPort()
}

// ============================================================================
// 便捷单例（让前端代码像 get_core_facade() 一样使用）
// ============================================================================

let _coreFacade: FakeCoreFacadePort | null = null
let _bundle: FakeDynamicPortBundlePort | null = null

export function getFakeCoreFacade(): CoreFacadePort {
  if (!_coreFacade) _coreFacade = new FakeCoreFacadePort()
  return _coreFacade
}

export function getFakeDynamicBundle(): DynamicPortBundlePort {
  if (!_bundle) _bundle = new FakeDynamicPortBundlePort()
  return _bundle
}

// ============================================================================
// Vue3 provide/inject — 让前端组件通过 provide/inject 获取 Port
// ============================================================================

export const CORE_FACADE_KEY = Symbol('CoreFacadePort')
export const DYNAMIC_BUNDLE_KEY = Symbol('DynamicPortBundlePort')

export function setupFakePorts(app: any) {
  app.provide(CORE_FACADE_KEY, getFakeCoreFacade())
  app.provide(DYNAMIC_BUNDLE_KEY, getFakeDynamicBundle())
}

export function injectCoreFacade(): CoreFacadePort {
  try {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { inject } = require('vue') as typeof import('vue')
    const facade = inject?.(CORE_FACADE_KEY, null) as CoreFacadePort | null
    if (!facade) {
      if (typeof process !== 'undefined' && process.env?.NODE_ENV !== 'production') {
        // eslint-disable-next-line no-console
        console.warn(
          '[AgentPortCore] CoreFacadePort not provided. Call setupFakePorts(app) in your app entry, or injectCoreFacade() will return a default single instance.'
        )
      }
      return getFakeCoreFacade()
    }
    return facade
  } catch {
    return getFakeCoreFacade()
  }
}

export function injectDynamicBundle(): DynamicPortBundlePort {
  try {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { inject } = require('vue') as typeof import('vue')
    const bundle = inject?.(DYNAMIC_BUNDLE_KEY, null) as DynamicPortBundlePort | null
    if (!bundle) {
      if (typeof process !== 'undefined' && process.env?.NODE_ENV !== 'production') {
        // eslint-disable-next-line no-console
        console.warn(
          '[AgentPortCore] DynamicPortBundlePort not provided. Call setupFakePorts(app) in your app entry, or injectDynamicBundle() will return a default single instance.'
        )
      }
      return getFakeDynamicBundle()
    }
    return bundle
  } catch {
    return getFakeDynamicBundle()
  }
}
