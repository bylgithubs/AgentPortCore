<template>
    <span v-if="result" class="cm-badge" :class="'cm-type-' + result.match_type">
        <span class="cm-type-icon">{{ matchIcon }}</span>
        <span class="cm-type-label">{{ matchLabel }}</span>
        <span v-if="result.combined_score" class="cm-score">{{ (result.combined_score * 100).toFixed(0) }}%</span>
    </span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { CapabilityMatchResult } from '../types/manifestV2'

const props = defineProps<{
    result: CapabilityMatchResult | null
}>()

const matchIcon = computed(() => {
    if (!props.result) return ''
    switch (props.result.match_type) {
        case 'exact_spec': return '🎯'
        case 'fuzzy_spec': return '🔍'
        case 'semantic_fallback': return '💡'
        default: return '❓'
    }
})

const matchLabel = computed(() => {
    if (!props.result) return ''
    switch (props.result.match_type) {
        case 'exact_spec': return 'Exact'
        case 'fuzzy_spec': return 'Fuzzy'
        case 'semantic_fallback': return 'Semantic'
        default: return props.result.match_type
    }
})
</script>

<style scoped>
.cm-badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 12px; font-size: 10px; font-weight: 500; }
.cm-type-exact_spec { background: #1e8449; color: white; }
.cm-type-fuzzy_spec { background: #b7950b; color: white; }
.cm-type-semantic_fallback { background: #7b241c; color: white; }
.cm-type-icon { font-size: 9px; }
.cm-score { margin-left: 4px; opacity: 0.9; }
</style>