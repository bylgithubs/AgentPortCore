<template>
  <div class="supervisor-panel">
    <el-row :gutter="16">
      <el-col :span="8">
        <el-card class="config-card">
          <template #header>
            <span>Supervisor Loop Configuration</span>
          </template>
          <el-form :model="form" label-width="120px" label-position="top">
            <el-form-item label="Query">
              <el-input
                v-model="form.query"
                type="textarea"
                :rows="3"
                placeholder="Enter a complex task for supervisor planning..."
              />
            </el-form-item>
            <el-form-item label="Max Iterations">
              <el-input-number v-model="form.maxIterations" :min="1" :max="10" />
            </el-form-item>
            <el-form-item label="Available Agents">
              <el-select v-model="form.availableAgents" multiple placeholder="Select agents">
                <el-option
                  v-for="a in availableAgentsList"
                  :key="a"
                  :label="a"
                  :value="a"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="Complexity Level">
              <el-select v-model="form.complexityLevel">
                <el-option label="Simple" value="simple" />
                <el-option label="Medium" value="medium" />
                <el-option label="Complex" value="complex" />
              </el-select>
            </el-form-item>
          </el-form>
          <div class="actions">
            <el-button
              type="primary"
              :disabled="!form.query || connected"
              @click="startSupervisor"
            >
              Start Supervisor Loop
            </el-button>
            <el-button
              type="danger"
              :disabled="!connected"
              @click="stopSupervisor"
            >
              Stop
            </el-button>
          </div>
        </el-card>
      </el-col>

      <el-col :span="16">
        <el-card>
          <template #header>
            <div class="card-header">
              <span>Supervisor Stream Events</span>
              <span class="badge" :class="statusClass">
                {{ statusText }}
              </span>
            </div>
          </template>

          <div v-if="error" class="error-banner">
            <el-alert :title="error" type="error" show-icon :closable="false" />
          </div>

          <div v-if="events.length === 0 && !connected" class="empty-state">
            <el-empty description="No supervisor events yet — configure query and start" />
          </div>

          <div v-else class="event-timeline">
            <el-timeline>
              <el-timeline-item
                v-for="(evt, i) in events"
                :key="i"
                :timestamp="formatTime(evt.timestamp)"
                placement="top"
                :type="timelineType(evt.event)"
                :hollow="false"
              >
                <div class="event-card" :class="evt.event">
                  <el-tag :type="tagType(evt.event)" effect="dark">
                    {{ evt.event }}
                  </el-tag>
                  <pre class="event-body">{{ formatEventData(evt.data) }}</pre>
                </div>
              </el-timeline-item>
            </el-timeline>
          </div>
        </el-card>

        <el-card style="margin-top: 16px">
          <template #header>
            <span>Phase 11-17 Settings Switches</span>
          </template>
          <PhaseSwitchPanel />
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, onBeforeUnmount } from "vue";
import { useSupervisorStream } from "@agentportcore/engine-ui-kit";
import { PhaseSwitchPanel } from "@agentportcore/engine-ui-kit";
import { SupervisorStream } from "@agentportcore/engine-ui-kit";

const availableAgentsList = [
  "ChatbotAgent",
  "SubAgent",
  "DeepResearcherAgent",
  "LegalReviewerAgent",
  "RiskAssessorAgent",
  "CriticAgent",
];

const form = reactive({
  query: "Research competitive landscape for AI agent frameworks in 2026, compare LangGraph vs AutoGen vs CrewAI, produce a structured report with citations.",
  maxIterations: 5,
  availableAgents: ["DeepResearcherAgent", "CriticAgent"] as string[],
  complexityLevel: "complex",
});

const { events, connected, error, start, stop } = useSupervisorStream({
  query: form.query,
  maxIterations: form.maxIterations,
  availableAgents: form.availableAgents,
});

const statusClass = computed(() =>
  connected.value ? "streaming" : error.value ? "error" : "idle"
);
const statusText = computed(() =>
  connected.value ? "Streaming..." : error.value ? "Error" : `Idle (${events.value.length} events)`
);

function startSupervisor() {
  start();
}
function stopSupervisor() {
  stop();
}
function formatTime(ts: number) {
  return new Date(ts).toLocaleTimeString();
}
function timelineType(evtName: string) {
  const map: Record<string, string> = {
    supervisor_error: "danger",
    supervisor_decision: "success",
    supervisor_final_plan: "warning",
  };
  return map[evtName] || "primary";
}
function tagType(evtName: string) {
  const map: Record<string, string> = {
    supervisor_error: "danger",
    supervisor_decision: "success",
    supervisor_final_plan: "warning",
    supervisor_iteration: "info",
  };
  return map[evtName] || "";
}
function formatEventData(data: unknown) {
  if (typeof data === "string") return data;
  return JSON.stringify(data, null, 2).slice(0, 500);
}

import { watch } from "vue";

watch(
  () => events.value.length,
  () => {
    const latest = events.value[events.value.length - 1];
    if (latest?.run_id) {
      sessionStorage.setItem("agentportcore:active-run", latest.run_id);
      window.dispatchEvent(new CustomEvent("agentportcore:run-changed", { detail: latest.run_id }));
    }
  }
);

watch(connected, (isConnected, wasConnected) => {
  // Loop just finished (connected went true → false)
  if (wasConnected && !isConnected && events.value.length > 0) {
    const latest = events.value[events.value.length - 1];
    const runId = latest?.run_id || sessionStorage.getItem("agentportcore:active-run");
    window.dispatchEvent(new CustomEvent("agentportcore:loop-complete", { detail: runId }));
  }
});

onBeforeUnmount(() => stop());
</script>

<style scoped>
.supervisor-panel { padding: 16px; height: 100%; overflow: auto; }
.config-card :deep(.el-form-item) { margin-bottom: 14px; }
.actions { margin-top: 16px; display: flex; gap: 8px; }

.card-header { display: flex; justify-content: space-between; align-items: center; }
.badge {
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 10px;
  font-weight: 600;
}
.badge.streaming { background: #ecf5ff; color: #409eff; }
.badge.error { background: #fef0f0; color: #f56c6c; }
.badge.idle { background: #f4f4f5; color: #909399; }

.empty-state { padding: 40px 0; text-align: center; }

.event-card {
  background: #fafafa;
  border-radius: 6px;
  padding: 10px;
}
.event-card.supervisor_error { border-left: 3px solid #f56c6c; }
.event-card.supervisor_decision { border-left: 3px solid #67c23a; }
.event-card.supervisor_final_plan { border-left: 3px solid #e6a23c; }

.event-body {
  margin: 8px 0 0;
  white-space: pre-wrap;
  font-size: 12px;
  color: #606266;
  max-height: 200px;
  overflow-y: auto;
}

.error-banner { margin-bottom: 12px; }
</style>