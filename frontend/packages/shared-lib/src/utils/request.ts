import axios from 'axios'
import type { AxiosError, InternalAxiosRequestConfig } from 'axios'

let currentAppId = ''

export function setAppContext(appId: string): void {
  currentAppId = appId
}

export function getAppContext(): string {
  return currentAppId
}

function tokenKey(): string {
  return currentAppId ? `apc_token_${currentAppId}` : 'apc_access_token'
}

function userKey(): string {
  return currentAppId ? `apc_user_${currentAppId}` : 'apc_user'
}

const LOGIN_PATH = `${import.meta.env.BASE_URL.replace(/\/$/, '')}/login`

type ErrorHandler = (message: string, error: AxiosError) => void

let errorHandler: ErrorHandler | null = null

export function setErrorHandler(handler: ErrorHandler | null): void {
  errorHandler = handler
}

export function extractErrorMessage(error: unknown): string {
  const e = error as AxiosError<any>
  if (e?.response) {
    const data = e.response.data
    if (data) {
      if (typeof data.message === 'string' && data.message) return data.message
      if (typeof data.detail === 'string' && data.detail) return data.detail
      if (Array.isArray(data.detail) && data.detail.length > 0) {
        const first = data.detail[0]
        if (first?.msg) return first.msg
        if (typeof first === 'string') return first
      }
      if (data.code) return String(data.code)
    }
    return `请求失败 (${e.response.status})`
  }
  if (e?.message) {
    if (e.message === 'Network Error') return '网络连接失败，请检查网络'
    if (e.code === 'ECONNABORTED') return '请求超时，请稍后重试'
    return e.message
  }
  return '请求失败'
}

export const engineClient = axios.create({
  baseURL: '/api/engine',
  timeout: 30000,
})

export const productClient = axios.create({
  baseURL: '/api/product',
  timeout: 30000,
})

engineClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(tokenKey())
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

function handleUnauthorized(): void {
  localStorage.removeItem(tokenKey())
  localStorage.removeItem(userKey())
  if (typeof window !== 'undefined' && !window.location.pathname.startsWith(LOGIN_PATH)) {
    window.location.href = LOGIN_PATH
  }
}

engineClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const config = error.config as InternalAxiosRequestConfig & { silent?: boolean }
    const silent = config?.silent === true

    if (error.response?.status === 401) {
      handleUnauthorized()
    }

    if (!silent && errorHandler) {
      errorHandler(extractErrorMessage(error), error)
    }
    return Promise.reject(error)
  },
)

productClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const config = error.config as InternalAxiosRequestConfig & { silent?: boolean }
    const silent = config?.silent === true

    if (error.response?.status === 401) {
      handleUnauthorized()
    }

    if (!silent && errorHandler) {
      errorHandler(extractErrorMessage(error), error)
    }
    return Promise.reject(error)
  },
)

export function getAccessToken(): string | null {
  return localStorage.getItem(tokenKey())
}

export function setAccessToken(token: string): void {
  localStorage.setItem(tokenKey(), token)
}

export function clearAccessToken(): void {
  localStorage.removeItem(tokenKey())
}

export function getCachedUser<T = unknown>(): T | null {
  try {
    const raw = localStorage.getItem(userKey())
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null
  }
}

export function setCachedUser(user: unknown): void {
  localStorage.setItem(userKey(), JSON.stringify(user))
}

export function clearCachedUser(): void {
  localStorage.removeItem(userKey())
}

export function clearAuth(): void {
  clearAccessToken()
  clearCachedUser()
}

export function isAppAuthenticated(): boolean {
  if (!currentAppId) return !!getAccessToken()
  const user = getCachedUser<{ app_id?: string | null }>()
  return !!getAccessToken() && !!user && user.app_id === currentAppId
}

export function withAccessToken(url: string): string {
  const token = getAccessToken()
  if (!token) return url
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}access_token=${encodeURIComponent(token)}`
}