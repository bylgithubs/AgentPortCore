import axios from 'axios'
import type { AxiosError, InternalAxiosRequestConfig } from 'axios'

const TOKEN_KEY = 'apc_access_token'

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
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

engineClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const config = error.config as InternalAxiosRequestConfig & { silent?: boolean }
    const silent = config?.silent === true

    if (error.response?.status === 401) {
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem('apc_user')
      if (typeof window !== 'undefined' && !window.location.pathname.startsWith(LOGIN_PATH)) {
        window.location.href = LOGIN_PATH
      }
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
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem('apc_user')
      if (typeof window !== 'undefined' && !window.location.pathname.startsWith(LOGIN_PATH)) {
        window.location.href = LOGIN_PATH
      }
    }

    if (!silent && errorHandler) {
      errorHandler(extractErrorMessage(error), error)
    }
    return Promise.reject(error)
  },
)

export function getAccessToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function withAccessToken(url: string): string {
  const token = getAccessToken()
  if (!token) return url
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}access_token=${encodeURIComponent(token)}`
}

export function setAccessToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token)
}

export function clearAccessToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}