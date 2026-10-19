<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useEngineStore } from '@/stores/engine'

const store = useEngineStore()
let timer: ReturnType<typeof setInterval> | null = null

const statusColor = (s?: string) =>
  s === 'ok' ? 'success' : s === 'degraded' ? 'warning' : 'danger'

onMounted(() => {
  store.fetchHealth()
  timer = setInterval(() => store.fetchHealth(), 15000)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="dashboard">
    <el-row :gutter="20">
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic
            title="引擎状态"
            :value="store.health?.status ?? 'unknown'"
          >
            <template #value>
              <el-tag :type="statusColor(store.health?.status)" effect="dark">
                {{ store.health?.status ?? 'unknown' }}
              </el-tag>
            </template>
          </el-statistic>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic
            title="调度器"
            :value="store.health?.scheduler_running ? '运行中' : '已停止'"
          />
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="Worker 数" :value="store.health?.active_workers ?? 0" />
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="DB 连通" :value="store.health?.db_ok ? '正常' : '异常'" />
        </el-card>
      </el-col>
    </el-row>

    <el-card v-if="store.error" class="error-card" type="error">
      <template #header>连接错误</template>
      <p>{{ store.error }}</p>
      <p class="hint">请确认引擎服务已启动: <code>docker compose up -d lg-pg-api</code></p>
    </el-card>

    <el-card class="detail-card">
      <template #header>引擎详情</template>
      <el-descriptions v-if="store.health" :column="2" border>
        <el-descriptions-item label="引擎标识">{{ store.health.engine_slug }}</el-descriptions-item>
        <el-descriptions-item label="版本">{{ store.health.version }}</el-descriptions-item>
        <el-descriptions-item label="排队 Run">{{ store.health.queued_runs }}</el-descriptions-item>
        <el-descriptions-item label="执行中 Run">{{ store.health.active_runs }}</el-descriptions-item>
      </el-descriptions>
      <el-empty v-else description="暂无数据" />
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.stat-card {
  margin-bottom: 20px;
}

.error-card {
  margin-bottom: 20px;
}

.hint {
  margin-top: 12px;
  color: #909399;

  code {
    background: #f4f4f5;
    padding: 2px 6px;
    border-radius: 4px;
  }
}
</style>