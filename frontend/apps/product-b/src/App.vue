<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { engineApi } from '@agentmesh/shared-lib'

const status = ref('loading')
const version = ref('')

onMounted(async () => {
  try {
    const h = await engineApi.health()
    status.value = h.status
    version.value = h.version
  } catch {
    status.value = 'engine-offline'
  }
})
</script>

<template>
  <div class="pb-root">
    <h1>Product B · 子应用演示</h1>
    <p>引擎状态: <code>{{ status }}</code> v{{ version }}</p>
    <p class="hint">这是通过 Monorepo 零改动新增的第三个子应用。<br/>base=/product-b/ 独立路由，独立 build 产物。</p>
  </div>
</template>

<style scoped>
.pb-root { padding: 48px; font-family: -apple-system, sans-serif; }
code { background: #f4f4f5; padding: 2px 8px; border-radius: 4px; }
.hint { color: #6b7280; font-size: 14px; margin-top: 16px; }
</style>