<script setup lang="ts">
import { computed, ref } from 'vue'

const props = defineProps<{
  reasoning: string | null | undefined
  source?: string | null | undefined
  complexityLevel?: string | null | undefined
  compact?: boolean
}>()

const expanded = ref(false)
const MAX_COMPACT_LEN = 200

const displayText = computed(() => {
  if (!props.reasoning) return ''
  if (props.compact && !expanded.value && props.reasoning.length > MAX_COMPACT_LEN) {
    return props.reasoning.slice(0, MAX_COMPACT_LEN) + '…'
  }
  return props.reasoning
})

const hasMore = computed(() => {
  return props.compact && props.reasoning && props.reasoning.length > MAX_COMPACT_LEN
})
</script>

<template>
  <div v-if="reasoning" class="planner-reasoning">
    <div v-if="source || complexityLevel" class="reasoning-meta">
      <PlannerSourceBadge v-if="source" :source="source" size="small" />
      <el-tag v-if="complexityLevel" size="small" effect="plain" type="info">
        {{ complexityLevel }}
      </el-tag>
    </div>
    <div class="reasoning-text">{{ displayText }}</div>
    <el-button
      v-if="hasMore"
      link
      size="small"
      @click="expanded = !expanded"
    >
      {{ expanded ? '收起' : '展开全部' }}
    </el-button>
  </div>
</template>

<script lang="ts">
import PlannerSourceBadge from './PlannerSourceBadge.vue'
export default { components: { PlannerSourceBadge } }
</script>

<style scoped>
.planner-reasoning {
  background: var(--el-fill-color-light);
  border-radius: 6px;
  padding: 10px 12px;
  border-left: 3px solid var(--el-color-primary);
}
.reasoning-meta {
  display: flex;
  gap: 6px;
  margin-bottom: 6px;
}
.reasoning-text {
  font-size: 12px;
  line-height: 1.6;
  color: var(--el-text-color-regular);
  white-space: pre-wrap;
}
</style>