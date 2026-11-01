<template>
    <transition name="reflection-slide">
        <div v-if="report && report.suggested_action !== 'CONTINUE'" class="reflection-banner">
            <div class="rb-icon">🧠</div>
            <div class="rb-body">
                <div class="rb-title">
                    SelfReflection Override
                    <span class="rb-confidence" :class="confidenceClass">{{ (report.confidence * 100).toFixed(0) }}%</span>
                </div>
                <div class="rb-action" :class="'rb-action-' + report.suggested_action">
                    → {{ report.suggested_action }}
                </div>
                <div class="rb-summary">{{ report.summary }}</div>
                <div v-if="report.meta_cognition_score !== undefined" class="rb-meta">
                    MetaCognition: {{ (report.meta_cognition_score * 100).toFixed(0) }}%
                </div>
            </div>
        </div>
    </transition>
</template>

<script setup lang="ts">
import type { SelfReflectionReport } from '../types/manifestV2'

const props = defineProps<{
    report: SelfReflectionReport | null
}>()

const confidenceClass = props.report && props.report.confidence >= 0.8 ? 'rb-high' : 'rb-medium'
</script>

<style scoped>
.reflection-banner {
    background: linear-gradient(135deg, #2c3e50, #34495e);
    border-radius: 8px;
    padding: 10px 14px;
    display: flex;
    gap: 12px;
    align-items: flex-start;
    font-size: 12px;
    color: #ecf0f1;
    border-left: 4px solid #9b59b6;
}
.rb-icon { font-size: 20px; }
.rb-title { font-weight: 600; font-size: 13px; margin-bottom: 4px; display: flex; align-items: center; gap: 8px; }
.rb-confidence { padding: 2px 8px; border-radius: 4px; font-size: 10px; font-weight: 500; }
.rb-high { background: #27ae60; }
.rb-medium { background: #f39c12; }
.rb-action { font-weight: 600; margin-bottom: 4px; font-size: 13px; }
.rb-action-REPLAN { color: #e74c3c; }
.rb-action-ABORT { color: #c0392b; }
.rb-action-RETRY { color: #f39c12; }
.rb-summary { color: #bdc3c7; font-size: 11px; margin-bottom: 4px; }
.rb-meta { font-size: 10px; color: #95a5a6; }
.reflection-slide-enter-active, .reflection-slide-leave-active { transition: all 0.3s ease; }
.reflection-slide-enter-from, .reflection-slide-leave-to { opacity: 0; transform: translateY(-10px); }
</style>