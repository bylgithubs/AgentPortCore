<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'

const metricsText = ref('')
const loading = ref(false)
const endpoint = '/api/engine/v1/metrics'
let timer: ReturnType<typeof setInterval> | null = null

async function loadMetrics() {
  loading.value = true
  try {
    const resp = await fetch(endpoint)
    metricsText.value = await resp.text()
  } catch (e: any) {
    metricsText.value = `无法连接到 ${endpoint} — ${e?.message || '服务未启动'}\n\n提示: 需要引擎服务暴露 /metrics 端点。`
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadMetrics()
  timer = setInterval(loadMetrics, 15000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="metrics-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <span>Prometheus Metrics</span>
          <el-button size="small" @click="loadMetrics" :loading="loading">刷新</el-button>
        </div>
      </template>
      <pre class="metrics-output"><code>{{ metricsText }}</code></pre>
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.metrics-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.metrics-output {
  background: #1e1e1e; color: #d4d4d4; padding: 16px; border-radius: 8px;
  max-height: 500px; overflow: auto; font-size: 12px; line-height: 1.5;
  margin: 0; white-space: pre-wrap; word-break: break-all;
}
</style>