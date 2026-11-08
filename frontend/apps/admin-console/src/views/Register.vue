<script setup lang="ts">
import { ref, reactive } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const form = reactive({
  username: '',
  email: '',
  password: '',
  confirm: '',
  tenant_id: '',
})
const loading = ref(false)

const validateConfirm = (_rule: any, value: string, callback: any) => {
  if (value !== form.password) {
    callback(new Error('两次输入的密码不一致'))
  } else {
    callback()
  }
}

const rules: FormRules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
    { min: 3, max: 128, message: '用户名长度 3-128', trigger: 'blur' },
  ],
  email: [
    { required: true, message: '请输入邮箱', trigger: 'blur' },
    { type: 'email', message: '请输入正确的邮箱格式', trigger: 'blur' },
  ],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
  confirm: [{ validator: validateConfirm, trigger: 'blur' }],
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
      email: form.email,
      password: form.password,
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

        <el-form-item label="邮箱" prop="email">
          <el-input v-model="form.email" placeholder="请输入邮箱" type="email" clearable />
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
  :deep(.el-form-item__label) {
    font-weight: 500;
  }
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