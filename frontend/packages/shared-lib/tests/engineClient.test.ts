import { describe, it, expect, vi, beforeEach } from 'vitest'

describe('engineClient (axios instance)', () => {
  it('has correct baseURL', async () => {
    const { engineClient } = await import('../src/utils/request')
    expect(engineClient.defaults.baseURL).toBe('/api/engine')
    expect(engineClient.defaults.timeout).toBe(30000)
  })
})

describe('engineApi shape', () => {
  it('exports all expected methods', async () => {
    const { engineApi } = await import('../src/api/engineClient')
    expect(typeof engineApi.health).toBe('function')
    expect(typeof engineApi.createRun).toBe('function')
    expect(typeof engineApi.getRun).toBe('function')
    expect(typeof engineApi.listRuns).toBe('function')
    expect(typeof engineApi.cancelRun).toBe('function')
    expect(typeof engineApi.listRunEvents).toBe('function')
    expect(typeof engineApi.listAgents).toBe('function')
    expect(typeof engineApi.getAgent).toBe('function')
    expect(typeof engineApi.streamRun).toBe('function')
  })
})
