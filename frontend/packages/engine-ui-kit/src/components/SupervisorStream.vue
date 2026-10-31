<template>
  <div class="supervisor-stream" :class="{ connected, error: !!error }">
    <div class="stream-header">
      <h4>Supervisor Loop</h4>
      <span class="status" :class="statusClass">
        {{ connected ? "Streaming..." : error ? "Error" : "Idle" }}
      </span>
    </div>

    <div v-if="!connected && !error" class="stream-idle">
      <el-button type="primary" @click="start">
        Start Supervisor Loop
      </el-button>
      <p class="hint">Query: {{ truncate(query, 60) }}</p>
    </div>

    <div v-if="error" class="stream-error">
      <el-alert :title="error" type="error" show-icon :closable="false" />
      <el-button size="small" @click="start" style="margin-top: 8px">Retry</el-button>
    </div>

    <div v-if="connected" class="stream-events">
      <el-button size="small" type="danger" @click="stop">Stop</el-button>
      <div class="events-list">
        <div
          v-for="(evt, i) in events"
          :key="i"
          class="event-item"
          :class="evt.event"
        >
          <span class="event-name">{{ evt.event }}</span>
          <span class="event-time">{{ formatTime(evt.timestamp) }}</span>
          <pre class="event-data">{{ JSON.stringify(evt.data, null, 2).slice(0, 300) }}</pre>
        </div>
      </div>
    </div>

    <div v-if="events.length > 0 && !connected" class="stream-summary">
      <strong>Completed</strong> — {{ events.length }} events received
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount } from "vue";
import { useSupervisorStream } from "../composables/useSupervisorSSE";

interface Props {
  query: string;
  maxIterations?: number;
  availableAgents?: string[];
  baseUrl?: string;
  autoStart?: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  maxIterations: 5,
  availableAgents: () => [],
  baseUrl: "/v1/supervisor",
  autoStart: false,
});

const { events, connected, error, start, stop } = useSupervisorStream({
  query: props.query,
  maxIterations: props.maxIterations,
  availableAgents: props.availableAgents,
  baseUrl: props.baseUrl,
});

const statusClass = computed(() =>
  connected.value ? "streaming" : error.value ? "error" : "idle"
);

function truncate(s: string, n: number) {
  return s.length > n ? s.slice(0, n) + "..." : s;
}

function formatTime(ts: number) {
  return new Date(ts).toLocaleTimeString();
}

if (props.autoStart) {
  start();
}

onBeforeUnmount(() => stop());
</script>

<style scoped>
.supervisor-stream {
  border: 1px solid var(--el-border-color, #e4e7ed);
  border-radius: 8px;
  padding: 16px;
  background: var(--el-bg-color, #fff);
}
.supervisor-stream.connected { border-color: var(--el-color-primary, #409eff); }
.supervisor-stream.error { border-color: var(--el-color-danger, #f56c6c); }

.stream-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.stream-header h4 { margin: 0; font-size: 14px; }

.status {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 4px;
}
.status.streaming { background: #ecf5ff; color: #409eff; }
.status.error { background: #fef0f0; color: #f56c6c; }
.status.idle { background: #f4f4f5; color: #909399; }

.hint { font-size: 12px; color: #909399; margin: 8px 0 0; }

.events-list {
  max-height: 300px;
  overflow-y: auto;
  margin-top: 12px;
}
.event-item {
  border-left: 3px solid var(--el-color-primary, #409eff);
  padding: 6px 10px;
  margin-bottom: 6px;
  background: #fafafa;
  border-radius: 0 4px 4px 0;
  font-size: 12px;
}
.event-item.supervisor_error { border-left-color: var(--el-color-danger, #f56c6c); }
.event-item.supervisor_decision { border-left-color: var(--el-color-success, #67c23a); }
.event-item.supervisor_final_plan { border-left-color: #e6a23c; }

.event-name { font-weight: 600; margin-right: 8px; }
.event-time { color: #909399; }
.event-data {
  margin: 4px 0 0;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 11px;
  color: #606266;
}

.stream-summary {
  margin-top: 8px;
  font-size: 12px;
  color: var(--el-color-success, #67c23a);
}
</style>
