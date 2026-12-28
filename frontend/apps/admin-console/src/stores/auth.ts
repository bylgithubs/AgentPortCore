import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { AuthUser, AuthResponse, LoginRequest, RegisterRequest, MfaChallengeResponse } from '@agentportcore/shared-lib'
import { authApi, setAccessToken, clearAuth, getCachedUser, setCachedUser } from '@agentportcore/shared-lib'

export const MFA_REQUIRED = 'MFA_REQUIRED'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<AuthUser | null>(getCachedUser<AuthUser>())
  const loading = ref(false)
  const error = ref<string | null>(null)
  const mfaPending = ref<{ challenge: string; expiresIn?: number; identifier: string } | null>(null)

  const isLoggedIn = computed(() => user.value !== null)
  const tenantId = computed(() => user.value?.tenant_id ?? 'global')

  function isMfaChallenge(resp: any): resp is MfaChallengeResponse {
    return !!resp && resp.mfa_required === true && typeof resp.mfa_challenge === 'string'
  }

  async function login(req: LoginRequest): Promise<AuthResponse> {
    loading.value = true
    error.value = null
    mfaPending.value = null
    try {
      const resp = await authApi.login(req)
      if (isMfaChallenge(resp)) {
        mfaPending.value = { challenge: resp.mfa_challenge, expiresIn: resp.expires_in, identifier: req.identifier }
        const err: any = new Error('MFA_REQUIRED')
        err.code = MFA_REQUIRED
        throw err
      }
      user.value = resp.user
      setAccessToken(resp.access_token)
      setCachedUser(resp.user)
      return resp as AuthResponse
    } catch (e: any) {
      if (e?.code !== MFA_REQUIRED) {
        error.value = e?.response?.data?.detail || e?.message || '登录失败'
      }
      throw e
    } finally {
      loading.value = false
    }
  }

  async function loginMfa(code: string): Promise<AuthResponse> {
    if (!mfaPending.value) throw new Error('无待完成的 MFA 挑战')
    loading.value = true
    error.value = null
    try {
      const resp = await authApi.mfaVerify({ mfa_challenge: mfaPending.value.challenge, code })
      user.value = resp.user
      setAccessToken(resp.access_token)
      setCachedUser(resp.user)
      mfaPending.value = null
      return resp
    } catch (e: any) {
      error.value = e?.response?.data?.detail || e?.message || '二次验证失败'
      throw e
    } finally {
      loading.value = false
    }
  }

  function clearMfaPending(): void {
    mfaPending.value = null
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
    mfaPending.value = null
    clearAuth()
  }

  return { user, loading, error, mfaPending, isLoggedIn, tenantId, login, loginMfa, clearMfaPending, register, fetchMe, logout }
})