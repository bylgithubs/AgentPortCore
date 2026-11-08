import { ref, computed } from 'vue'
import type { AuthUser, AuthResponse, LoginRequest, RegisterRequest } from '@agentportcore/shared-lib'
import { authApi, setAccessToken, clearAccessToken, getAccessToken } from '@agentportcore/shared-lib'

const USER_KEY = 'apc_pb_user'

function loadCachedUser(): AuthUser | null {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? (JSON.parse(raw) as AuthUser) : null
  } catch {
    return null
  }
}

const user = ref<AuthUser | null>(loadCachedUser())
const loading = ref(false)
const error = ref<string | null>(null)

export function useAuthStore() {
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
      localStorage.setItem(USER_KEY, JSON.stringify(resp.user))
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
      localStorage.setItem(USER_KEY, JSON.stringify(resp.user))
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
      localStorage.setItem(USER_KEY, JSON.stringify(u))
      return u
    } catch {
      return null
    }
  }

  function logout(): void {
    user.value = null
    clearAccessToken()
    localStorage.removeItem(USER_KEY)
  }

  return { user, loading, error, isLoggedIn, tenantId, uid, login, register, fetchMe, logout }
}