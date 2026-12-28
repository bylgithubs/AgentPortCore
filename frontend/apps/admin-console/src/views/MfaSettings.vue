<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { authApi } from '@agentportcore/shared-lib'
import type { MfaStatusResponse, MfaEnrollResponse, MfaActivateResponse } from '@agentportcore/shared-lib'

const loading = ref(false)
const status = ref<MfaStatusResponse | null>(null)

const enrollVisible = ref(false)
const enrollInfo = ref<MfaEnrollResponse | null>(null)
const enrollCode = ref('')
const enrollSubmitting = ref(false)

const recoveryVisible = ref(false)
const recoveryCodes = ref<string[]>([])
const recoveryRemaining = ref(0)
const recoveryTitle = ref('')

async function loadStatus() {
  loading.value = true
  try {
    status.value = await authApi.mfaStatus()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '获取 MFA 状态失败')
  } finally {
    loading.value = false
  }
}

async function askPassword(title: string, message: string): Promise<string> {
  const { value } = await ElMessageBox.prompt(message, title, {
    confirmButtonText: '确认',
    cancelButtonText: '取消',
    inputType: 'password',
    inputPlaceholder: '请输入当前登录密码',
    inputValidator: (v) => !!v || '密码不能为空',
  })
  return value
}

function copyText(text: string, label: string) {
  const done = () => ElMessage.success(`${label}已复制`)
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done))
  } else {
    fallbackCopy(text, done)
  }
}

function fallbackCopy(text: string, done: () => void) {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  try {
    document.execCommand('copy')
    done()
  } finally {
    document.body.removeChild(ta)
  }
}

async function startEnroll() {
  try {
    const password = await askPassword('验证身份', '为防止会话被劫持后反绑 MFA，请输入当前登录密码以继续：')
    enrollInfo.value = await authApi.mfaEnroll({ password })
    enrollCode.value = ''
    enrollVisible.value = true
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '发起绑定失败')
    }
  }
}

async function activateMfa() {
  if (!enrollCode.value.trim()) {
    ElMessage.warning('请输入验证器 App 中显示的 6 位动态码')
    return
  }
  enrollSubmitting.value = true
  try {
    const resp: MfaActivateResponse = await authApi.mfaActivate({ code: enrollCode.value.trim() })
    enrollVisible.value = false
    enrollInfo.value = null
    await loadStatus()
    recoveryTitle.value = 'MFA 已启用，请妥善保存以下恢复码'
    recoveryCodes.value = resp.recovery_codes || []
    recoveryRemaining.value = resp.recovery_codes?.length || 0
    recoveryVisible.value = true
    ElMessage.success('MFA 已启用')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '激活失败，请检查动态码')
  } finally {
    enrollSubmitting.value = false
  }
}

async function viewRecoveryCodes() {
  try {
    const password = await askPassword('验证身份', '查看恢复码需重新验证身份，请输入当前登录密码：')
    const resp = await authApi.mfaRecoveryCodes({ password })
    recoveryTitle.value = '当前可用恢复码'
    recoveryCodes.value = resp.recovery_codes
    recoveryRemaining.value = resp.remaining
    recoveryVisible.value = true
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '获取恢复码失败')
    }
  }
}

async function disableMfa() {
  try {
    const { value } = await ElMessageBox.prompt(
      '关闭 MFA 将降低账号安全性，请输入验证器 App 中的 6 位动态码以确认关闭：',
      '关闭 MFA',
      {
        confirmButtonText: '确认关闭',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
        inputPlaceholder: '6 位动态码',
        inputValidator: (v) => !!v || '动态码不能为空',
      },
    )
    await authApi.mfaDisable({ code: value.trim() })
    await loadStatus()
    ElMessage.success('MFA 已关闭')
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.response?.data?.detail || e?.message || '关闭失败')
    }
  }
}

onMounted(loadStatus)
</script>

<template>
  <div class="mfa-settings">
    <el-card shadow="never" v-loading="loading">
      <template #header>
        <div class="card-header">
          <span>MFA 安全设置</span>
          <el-tag v-if="status?.mfa_enabled" type="success" size="small">已启用</el-tag>
          <el-tag v-else type="info" size="small">未启用</el-tag>
        </div>
      </template>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 16px"
      >
        <template #title>
          MFA（Multi-Factor Authentication，多因子认证）在账号密码之外增加一道基于时间的动态验证码（TOTP），
          即使密码泄露，攻击者没有您绑定的验证器也无法登录。
        </template>
      </el-alert>

      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="当前状态">
          <el-tag :type="status?.mfa_enabled ? 'success' : 'info'" size="small">
            {{ status?.mfa_enabled ? '已启用' : '未启用' }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="剩余恢复码">
          {{ status?.mfa_enabled ? (status?.recovery_codes_remaining ?? 0) : '-' }}
        </el-descriptions-item>
      </el-descriptions>

      <div class="actions">
        <template v-if="!status?.mfa_enabled">
          <el-button type="primary" @click="startEnroll">启用 MFA</el-button>
        </template>
        <template v-else>
          <el-button @click="viewRecoveryCodes">查看恢复码</el-button>
          <el-button type="danger" plain @click="disableMfa">关闭 MFA</el-button>
        </template>
      </div>
    </el-card>

    <el-dialog v-model="enrollVisible" title="绑定 MFA" width="520px" :close-on-click-modal="false">
      <ol class="enroll-steps">
        <li>在手机上打开验证器 App（如 Google Authenticator、Microsoft Authenticator、Authy）。</li>
        <li>
          选择「手动输入」或「添加账号」，将下方密钥录入：
          <div class="secret-box">
            <code>{{ enrollInfo?.secret }}</code>
            <el-button text size="small" @click="copyText(enrollInfo?.secret || '', '密钥')">复制</el-button>
          </div>
        </li>
        <li>账号填当前登录名，类型选「基于时间」（TOTP）。</li>
        <li>将验证器 App 中显示的 6 位动态码填入下方并激活。</li>
      </ol>
      <div class="otpauth-row">
        <span class="otpauth-label">otpauth URI：</span>
        <code class="otpauth-uri">{{ enrollInfo?.otpauth_uri }}</code>
      </div>
      <el-input
        v-model="enrollCode"
        placeholder="6 位动态码"
        maxlength="8"
        autocomplete="one-time-code"
        @keyup.enter="activateMfa"
      />
      <template #footer>
        <el-button @click="enrollVisible = false">取消</el-button>
        <el-button type="primary" :loading="enrollSubmitting" @click="activateMfa">激活并启用</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="recoveryVisible" :title="recoveryTitle" width="480px" :close-on-click-modal="false">
      <el-alert
        v-if="recoveryRemaining > 0"
        type="warning"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
      >
        恢复码用于手机丢失或验证器不可用时兜底登录，每个码只能使用一次，请离线妥善保存。
      </el-alert>
      <div v-if="recoveryCodes.length" class="recovery-grid">
        <div v-for="(c, i) in recoveryCodes" :key="i" class="recovery-code">
          <code>{{ c }}</code>
          <el-button text size="small" @click="copyText(c, '恢复码')">复制</el-button>
        </div>
      </div>
      <div v-else style="color: #909399; text-align: center">暂无可用恢复码</div>
      <template #footer>
        <el-button type="primary" @click="recoveryVisible = false">我已保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>
.mfa-settings {
  max-width: 760px;
}
.card-header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.actions {
  margin-top: 20px;
  display: flex;
  gap: 12px;
}
.enroll-steps {
  margin: 0 0 12px;
  padding-left: 20px;
  line-height: 1.9;
  font-size: 13px;
  color: #606266;
}
.secret-box {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  code {
    padding: 2px 8px;
    background: #f5f7fa;
    border-radius: 4px;
    font-size: 14px;
    letter-spacing: 1px;
  }
}
.otpauth-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 12px;
  .otpauth-label {
    color: #909399;
    flex-shrink: 0;
  }
  .otpauth-uri {
    word-break: break-all;
    color: #909399;
  }
}
.recovery-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}
.recovery-code {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  background: #f5f7fa;
  border-radius: 4px;
  code {
    font-size: 14px;
    letter-spacing: 1px;
  }
}
</style>