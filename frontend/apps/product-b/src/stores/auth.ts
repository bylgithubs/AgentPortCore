import { ref, computed } from 'vue'
import type { AuthUser, AuthResponse, LoginRequest, RegisterRequest } from '@agentportcore/shared-lib'
import { authApi, setAccessToken, clearAuth, getAccessToken, getCachedUser, setCachedUser } from '@agentportcore/shared-lib'

const user = ref<AuthUser | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let cacheRestored = false

export function useAuthStore() {
  if (!cacheRestored) {
    cacheRestored = true
    if (user.value === null) {
      user.value = getCachedUser<AuthUser>()
    }
  }
  const isLoggedIn = computed(() => user.value !== null)
  const tenantId = computed(() => user.value?.tenant_id ?? 'global')
  const uid = computed(() => user.value?.uid ?? 'product-b-user')

  async function login(req: LoginRequest): Promise<AuthResponse> {
    loading.value = true
    error.value = null
    try {
      const resp = await authApi.login(req)
      user.value = resp.user
      setAccessToken(resp.access_token)
      setCachedUser(resp.user)
      return resp
    } catch (e: any) {
      error.value = e?.response?.data?.detail || e?.message || '登录失败'
      throw e
    } finally {
      loading.value = false
    }
  }

  async function register(req: RegisterRequest): Promise<AuthResponse> {
    loading.value = true
    error.value = null
    try {
      const resp = await authApi.register(req)
      user.value = resp.user
      setAccessToken(resp.access_token)
      setCachedUser(resp.user)
      return resp
    } catch (e: any) {
      error.value = e?.response?.data?.detail || e?.message || '注册失败'
      throw e
    } finally {
      loading.value = false
    }
  }

  async function fetchMe(): Promise<AuthUser | null> {
    if (!getAccessToken()) return null
    try {
      const u = await authApi.me()
      user.value = u
      setCachedUser(u)
      return u
    } catch {
      return null
    }
  }

  function logout(): void {
    user.value = null
    clearAuth()
  }

  return { user, loading, error, isLoggedIn, tenantId, uid, login, register, fetchMe, logout }
}