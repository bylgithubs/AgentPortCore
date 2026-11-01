<template>
    <div class="plan-compiler-panel" v-if="compiled">
        <div class="pc-header">
            <span class="pc-title">PlanCompiler</span>
            <span v-if="compiled.strict_mode" class="pc-badge pc-badge-strict">STRICT</span>
            <span v-else class="pc-badge pc-badge-relaxed">RELAXED</span>
            <span v-if="compiled.validation.validated" class="pc-badge pc-badge-pass">PASS</span>
            <span v-else class="pc-badge pc-badge-fail">FAIL</span>
        </div>

        <div class="pc-validators">
            <div class="pc-validator" :class="validatorClass('topology')">
                <span class="pc-v-icon">{{ compiled.validation.topology_valid ? '✓' : '✗' }}</span>
                <span class="pc-v-label">Topology</span>
            </div>
            <div class="pc-validator" :class="validatorClass('causal')">
                <span class="pc-v-icon">{{ compiled.validation.causal_order_valid ? '✓' : '✗' }}</span>
                <span class="pc-v-label">Causal</span>
            </div>
            <div class="pc-validator" :class="validatorClass('capability')">
                <span class="pc-v-icon">{{ compiled.validation.capability_match_valid ? '✓' : '✗' }}</span>
                <span class="pc-v-label">Capability</span>
            </div>
            <div class="pc-validator" :class="validatorClass('security')">
                <span class="pc-v-icon">{{ compiled.validation.security_valid ? '✓' : '✗' }}</span>
                <span class="pc-v-label">Security</span>
            </div>
        </div>

        <div class="pc-metrics">
            <div class="pc-metric">
                <span class="pc-m-value">{{ compiled.validation.total_errors }}</span>
                <span class="pc-m-label">Errors</span>
            </div>
            <div class="pc-metric">
                <span class="pc-m-value">{{ compiled.validation.total_warnings }}</span>
                <span class="pc-m-label">Warnings</span>
            </div>
            <div class="pc-metric">
                <span class="pc-m-value">{{ compiled.optimization.optimized_waves ?? '-' }}</span>
                <span class="pc-m-label">Waves</span>
            </div>
            <div class="pc-metric">
                <span class="pc-m-value">${{ compiled.optimization.estimated_cost_usd?.toFixed(4) ?? '-' }}</span>
                <span class="pc-m-label">Est. Cost</span>
            </div>
            <div class="pc-metric">
                <span class="pc-m-value">{{ compiled.optimization.estimated_total_latency_ms ?? '-' }}ms</span>
                <span class="pc-m-label">Latency</span>
            </div>
            <div class="pc-metric" v-if="compiled.optimization.latency_reduction_pct">
                <span class="pc-m-value pc-m-positive">-{{ compiled.optimization.latency_reduction_pct }}%</span>
                <span class="pc-m-label">Latency↓</span>
            </div>
        </div>

        <div v-if="compiled.waves && compiled.waves.length" class="pc-waves">
            <div v-for="w in compiled.waves" :key="w.wave_index" class="pc-wave">
                <span class="pc-w-idx">W{{ w.wave_index }}</span>
                <span class="pc-w-par">⚡{{ w.parallelism }}</span>
                <span class="pc-w-cnt">{{ w.node_count }} nodes</span>
                <span v-if="w.cost_estimate" class="pc-w-cost">${{ w.cost_estimate.toFixed(4) }}</span>
            </div>
        </div>
    </div>
</template>

<script setup lang="ts">
import type { CompiledPlan } from '../types/manifestV2'

defineProps<{
    compiled: CompiledPlan | null
}>()

function validatorClass(key: string): string {
    return 'pc-validator'
}
</script>

<style scoped>
.plan-compiler-panel { background: #1a1a2e; border-radius: 8px; padding: 12px 16px; font-size: 12px; color: #e0e0e0; }
.pc-header { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.pc-title { font-weight: 600; font-size: 13px; }
.pc-badge { padding: 2px 8px; border-radius: 4px; font-size: 10px; font-weight: 500; }
.pc-badge-strict { background: #c0392b; }
.pc-badge-relaxed { background: #7f8c8d; }
.pc-badge-pass { background: #27ae60; }
.pc-badge-fail { background: #c0392b; }
.pc-validators { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; margin-bottom: 10px; }
.pc-validator { display: flex; align-items: center; gap: 4px; padding: 4px 8px; background: #2d2d44; border-radius: 4px; }
.pc-v-icon { font-size: 11px; }
.pc-metrics { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; margin-bottom: 8px; }
.pc-metric { display: flex; flex-direction: column; align-items: center; padding: 4px; }
.pc-m-value { font-weight: 600; font-size: 12px; }
.pc-m-label { font-size: 9px; color: #888; margin-top: 2px; }
.pc-m-positive { color: #2ecc71; }
.pc-waves { display: flex; flex-wrap: wrap; gap: 4px; }
.pc-wave { display: flex; gap: 6px; padding: 3px 8px; background: #2d2d44; border-radius: 4px; font-size: 10px; }
</style>