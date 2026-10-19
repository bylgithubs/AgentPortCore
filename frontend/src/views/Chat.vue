<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { engineApi } from '@/api/engine'

const agentSlug = ref('')
const threadId = ref(`chat-${Date.now()}`)
const uid = ref('user-1')
const inputText = ref('你好')
const running = ref(false)
const currentRun = ref<any>(null)
const messages = ref<{ role: string; content: string }[]>([])

async function startRun() {
  if (!agentSlug.value) {
    ElMessage.warning('请填写 agent_slug')
    return
  }
  running.value = true
  messages.value = []
  try {
    const resp = await engineApi.createRun({
      agent_slug: agentSlug.value,
      conversation_thread_id: threadId.value,
      uid: uid.value,
      input: { messages: [{ role: 'user', content: inputText.value }] },
    })
    currentRun.value = resp
    messages.value.push({ role: 'assistant', content: `Run ${resp.id} 已提交，状态：${resp.status}` })
  } catch (e: any) {
    ElMessage.error(e?.message || '创建 Run 失败')
  } finally {
    running.value = false
  }
}
</script>

<template>
  <el-row :gutter="20">
    <el-col :span="8">
      <el-card>
        <template #header>运行参数</template>

        <el-form label-width="100px">
          <el-form-item label="Agent Slug">
            <el-input v-model="agentSlug" placeholder="例如: assistant" />
          </el-form-item>
          <el-form-item label="Thread ID">
            <el-input v-model="threadId" />
          </el-form-item>
          <el-form-item label="用户 UID">
            <el-input v-model="uid" />
          </el-form-item>
          <el-form-item label="输入">
            <el-input
              v-model="inputText"
              type="textarea"
              :rows="4"
              placeholder="用户输入"
            />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="startRun" :loading="running">
              启动 Run
            </el-button>
          </el-form-item>
        </el-form>
      </el-card>
    </el-col>

    <el-col :span="16">
      <el-card>
        <template #header>执行结果</template>
        <div class="chat-area">
          <el-empty v-if="messages.length === 0" description="Run 尚未执行" />
          <div v-else v-for="(msg, idx) in messages" :key="idx" :class="['chat-bubble', msg.role]">
            <div class="bubble-header">{{ msg.role }}</div>
            <div class="bubble-body">{{ msg.content }}</div>
          </div>
        </div>
      </el-card>
    </el-col>
  </el-row>
</template>

<style scoped>
.chat-area {
  min-height: 400px;
}

.chat-bubble {
  padding: 12px 16px;
  margin-bottom: 12px;
  border-radius: 8px;
  max-width: 80%;

  &.user {
    background: #409eff;
    color: #fff;
    margin-left: auto;
  }

  &.assistant {
    background: #f4f4f5;
    color: #303133;
  }

  .bubble-header {
    font-size: 12px;
    opacity: 0.7;
    text-transform: uppercase;
    margin-bottom: 4px;
  }
}
</style>