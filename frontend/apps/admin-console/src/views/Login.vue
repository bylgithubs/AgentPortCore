<script setup lang="ts">
import { ref, reactive, computed } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore, MFA_REQUIRED } from '../stores/auth'
import { authApi } from '@agentportcore/shared-lib'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const loginMethod = ref<'password' | 'code'>('password')
const form = reactive({
  identifier: '',
  password: '',
  code: '',
  tenant_id: '',
})
const loading = ref(false)
const sendingCode = ref(false)
const countdown = ref(0)
let timer: any = null

const mfaStep = ref(false)
const mfaCode = ref('')
const mfaLoading = ref(false)

const isPhone = computed(() => /^1[3-9]\d{9}$/.test(form.identifier))
const isEmail = computed(() => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.identifier))

const rules: FormRules = {
  identifier: [
    { required: true, message: '请输入用户名 / 手机号 / 邮箱', trigger: 'blur' },
  ],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
  code: [{ required: true, message: '请输入验证码', trigger: 'blur' }],
}

async function sendCode() {
  if (!form.identifier) {
    ElMessage.warning('请先输入手机号或邮箱')
    return
  }
  if (!isPhone.value && !isEmail.value) {
    ElMessage.warning('请输入正确的手机号或邮箱')
    return
  }
  sendingCode.value = true
  try {
    await authApi.sendCode({ target: form.identifier, purpose: 'login', client: 'console' })
    ElMessage.success('验证码已发送')
    countdown.value = 60
    timer = setInterval(() => {
      countdown.value--
      if (countdown.value <= 0) clearInterval(timer)
    }, 1000)
  } catch {
  } finally {
    sendingCode.value = false
  }
}

async function handleLogin() {
  if (!formRef.value) return
  try {
    await formRef.value.validate()
  } catch {
    return
  }
  loading.value = true
  try {
    const payload: any = { identifier: form.identifier, client: 'console' }
    if (loginMethod.value === 'password') {
      payload.password = form.password
    } else {
      payload.code = form.code
    }
    if (form.tenant_id) payload.tenant_id = form.tenant_id
    await authStore.login(payload)
    ElMessage.success('登录成功')
    mfaStep.value = false
    const redirect = (route.query.redirect as string) || '/admin'
    router.replace(redirect)
  } catch (e: any) {
    if (e?.code === MFA_REQUIRED) {
      mfaStep.value = true
      mfaCode.value = ''
    }
  } finally {
    loading.value = false
  }
}

function backToFirstStep() {
  authStore.clearMfaPending()
  mfaStep.value = false
  mfaCode.value = ''
}

async function handleMfaVerify() {
  if (!mfaCode.value.trim()) {
    ElMessage.warning('请输入动态验证码或恢复码')
    return
  }
  mfaLoading.value = true
  try {
    await authStore.loginMfa(mfaCode.value.trim())
    ElMessage.success('登录成功')
    mfaStep.value = false
    const redirect = (route.query.redirect as string) || '/admin'
    router.replace(redirect)
  } catch {
  } finally {
    mfaLoading.value = false
  }
}
</script>

<template>
  <div class="auth-page">
    <el-card class="auth-card">
      <div class="auth-header">
        <div class="auth-logo">
          <el-icon size="32" color="#409eff"><Connection /></el-icon>
        </div>
        <h2 class="auth-title">AgentPortCore</h2>
        <p class="auth-subtitle">多智能体协同引擎控制台</p>
      </div>

      <el-form
        v-if="!mfaStep"
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        class="auth-form"
        @keyup.enter="handleLogin"
      >
        <el-form-item label="用户名 / 手机号 / 邮箱" prop="identifier">
          <el-input v-model="form.identifier" placeholder="支持用户名、手机号、邮箱" clearable />
        </el-form-item>

        <el-form-item>
          <el-radio-group v-model="loginMethod" size="small">
            <el-radio-button value="password">密码登录</el-radio-button>
            <el-radio-button value="code">验证码登录</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="loginMethod === 'password'" label="密码" prop="password">
          <el-input
            v-model="form.password"
            placeholder="请输入密码"
            type="password"
            show-password
            clearable
          />
        </el-form-item>

        <el-form-item v-else label="验证码" prop="code">
          <div class="code-row">
            <el-input v-model="form.code" placeholder="请输入验证码" clearable />
            <el-button
              type="primary"
              plain
              :disabled="sendingCode || countdown > 0"
              @click="sendCode"
            >
              {{ countdown > 0 ? `${countdown}s` : '获取验证码' }}
            </el-button>
          </div>
        </el-form-item>

        <el-form-item label="租户 ID" prop="tenant_id">
          <el-input
            v-model="form.tenant_id"
            placeholder="多租户模式必填，单租户留空"
            clearable
          />
        </el-form-item>

        <el-button
          type="primary"
          class="auth-btn"
          :loading="loading"
          @click="handleLogin"
        >
          登录
        </el-button>

        <div class="auth-footer">
          <span>还没有账号？</span>
          <router-link to="/admin/register" class="auth-link">立即注册</router-link>
          <span class="auth-divider">|</span>
          <router-link to="/admin/forgot-password" class="auth-link">忘记密码</router-link>
        </div>
      </el-form>

      <div v-else class="mfa-form">
        <h3 class="mfa-title">二次验证</h3>
        <p class="mfa-hint">
          账号 <b>{{ authStore.mfaPending?.identifier }}</b> 已启用 MFA，请输入验证器 App 中的 6 位动态码，或使用恢复码。
        </p>
        <el-input
          v-model="mfaCode"
          placeholder="6 位动态码 / 恢复码"
          size="large"
          clearable
          autocomplete="one-time-code"
          @keyup.enter="handleMfaVerify"
        />
        <el-button
          type="primary"
          class="auth-btn"
          :loading="mfaLoading"
          @click="handleMfaVerify"
        >
          验证并登录
        </el-button>
        <div class="auth-footer">
          <el-link type="primary" :underline="false" @click="backToFirstStep">← 返回账号登录</el-link>
        </div>
      </div>
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.auth-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #f0f4f8 0%, #e6ecf3 100%);
  padding: 20px;
}
.auth-card {
  width: 100%;
  max-width: 420px;
  border: none;
  box-shadow: 0 10px 40px rgba(0, 0, 0, 0.08);
}
.auth-header {
  text-align: center;
  margin-bottom: 24px;
  .auth-logo { margin-bottom: 12px; }
  .auth-title {
    font-size: 22px;
    font-weight: 600;
    margin: 0 0 4px;
    color: #303133;
  }
  .auth-subtitle {
    font-size: 13px;
    color: #909399;
    margin: 0;
  }
}
.auth-form {
  :deep(.el-form-item__label) { font-weight: 500; }
}
.mfa-form {
  .mfa-title {
    margin: 0 0 8px;
    font-size: 18px;
    font-weight: 600;
    color: #303133;
  }
  .mfa-hint {
    margin: 0 0 16px;
    font-size: 13px;
    line-height: 1.6;
    color: #606266;
  }
  .auth-btn { margin-top: 14px; }
}
.code-row {
  display: flex;
  gap: 8px;
  .el-input { flex: 1; }
}
.auth-btn {
  width: 100%;
  height: 40px;
  margin-top: 8px;
}
.auth-footer {
  text-align: center;
  margin-top: 16px;
  font-size: 13px;
  color: #606266;
  .auth-link {
    color: #409eff;
    text-decoration: none;
    margin: 0 4px;
  }
  .auth-divider {
    color: #dcdfe6;
    margin: 0 4px;
  }
}
</style>