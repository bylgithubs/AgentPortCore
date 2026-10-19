<script setup lang="ts">
import { ref, onErrorCaptured } from 'vue'

interface Props {
  title?: string
  message?: string
}

const props = withDefaults(defineProps<Props>(), {
  title: '组件渲染异常',
  message: '该组件发生了未预期的错误，已被边界捕获。',
})

const error = ref<Error | null>(null)

onErrorCaptured((err) => {
  error.value = err as Error
  console.error('[ErrorBoundary] captured:', err)
  return false
})

function reset() {
  error.value = null
}
</script>

<template>
  <div v-if="error" class="error-boundary">
    <h4>{{ title }}</h4>
    <p>{{ message }}</p>
    <pre class="stack">{{ error.message }}</pre>
    <el-button size="small" @click="reset">重置组件</el-button>
  </div>
  <slot v-else />
</template>

<style scoped>
.error-boundary {
  padding: 16px 20px;
  border: 1px solid #fca5a5;
  border-radius: 8px;
  background: #fef2f2;
  color: #991b1b;
  font-family: -apple-system, sans-serif;
}
.error-boundary h4 { margin: 0 0 8px; }
.error-boundary pre.stack {
  background: #1f2937;
  color: #fde68a;
  padding: 8px 12px;
  border-radius: 4px;
  overflow-x: auto;
  font-size: 12px;
  white-space: pre-wrap;
}
</style>