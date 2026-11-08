<script setup lang="ts">
import { ref, reactive, computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '../stores/auth'
import { authApi } from '@agentportcore/shared-lib'

const router = useRouter()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const form = reactive({
  username: '',
  target: '',
  code: '',
  password: '',
  confirm: '',
  tenant_id: '',
})
const loading = ref(false)
const sendingCode = ref(false)
const countdown = ref(0)
let timer: any = null

const isPhone = computed(() => /^1[3-9]\d{9}$/.test(form.target))
const isEmail = computed(() => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.target))

const validateConfirm = (_rule: any, value: string, callback: any) => {
  if (value !== form.password) {
    callback(new Error('两次输入的密码不一致'))
  } else {
    callback()
  }
}

const validateTarget = (_rule: any, value: string, callback: any) => {
  if (!value) {
    callback(new Error('请输入手机号或邮箱'))
  } else if (!isPhone.value && !isEmail.value) {
    callback(new Error('请输入正确的手机号或邮箱'))
  } else {
    callback()
  }
}

const rules: FormRules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
    { min: 3, max: 128, message: '用户名长度 3-128', trigger: 'blur' },
  ],
  target: [{ validator: validateTarget, trigger: 'blur' }],
  code: [{ required: true, message: '请输入验证码', trigger: 'blur' }],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
  confirm: [{ validator: validateConfirm, trigger: 'blur' }],
}

async function sendCode() {
  if (!form.target || (!isPhone.value && !isEmail.value)) {
    ElMessage.warning('请先输入正确的手机号或邮箱')
    return
  }
  sendingCode.value = true
  try {
    await authApi.sendCode({ target: form.target, purpose: 'register' })
    ElMessage.success('验证码已发送')
    countdown.value = 60
    timer = setInterval(() => {
      countdown.value--
      if (countdown.value <= 0) clearInterval(timer)
    }, 1000)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '发送失败')
  } finally {
    sendingCode.value = false
  }
}

async function handleRegister() {
  if (!formRef.value) return
  try {
    await formRef.value.validate()
  } catch {
    return
  }
  loading.value = true
  try {
    const payload: any = {
      username: form.username,
      target: form.target,
      code: form.code,
      password: form.password,
      client: 'console',
    }
    if (form.tenant_id) payload.tenant_id = form.tenant_id
    await authStore.register(payload)
    ElMessage.success('注册成功')
    router.replace('/admin')
  } catch {
  } finally {
    loading.value = false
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
        <h2 class="auth-title">创建账号</h2>
        <p class="auth-subtitle">注册 AgentPortCore 控制台</p>
      </div>

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        class="auth-form"
      >
        <el-form-item label="用户名" prop="username">
          <el-input v-model="form.username" placeholder="请输入用户名" clearable />
        </el-form-item>

        <el-form-item label="手机号 / 邮箱" prop="target">
          <el-input v-model="form.target" placeholder="请输入手机号或邮箱" clearable />
        </el-form-item>

        <el-form-item label="验证码" prop="code">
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

        <el-form-item label="密码" prop="password">
          <el-input
            v-model="form.password"
            placeholder="至少 8 位"
            type="password"
            show-password
            clearable
          />
        </el-form-item>

        <el-form-item label="确认密码" prop="confirm">
          <el-input
            v-model="form.confirm"
            placeholder="再次输入密码"
            type="password"
            show-password
            clearable
          />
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
          @click="handleRegister"
        >
          注册
        </el-button>

        <div class="auth-footer">
          <span>已有账号？</span>
          <router-link to="/login" class="auth-link">返回登录</router-link>
        </div>
      </el-form>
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
  .auth-title {
    font-size: 22px;
    font-weight: 600;
    margin: 8px 0 4px;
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
    margin-left: 4px;
  }
}
</style>