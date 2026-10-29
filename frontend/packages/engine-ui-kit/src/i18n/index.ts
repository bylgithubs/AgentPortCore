import { createI18n, useI18n } from 'vue-i18n'
import zhCN from './locales/zh-CN'
import enUS from './locales/en-US'

export const SUPPORTED_LOCALES = ['zh-CN', 'en-US'] as const
export type SupportedLocale = (typeof SUPPORTED_LOCALES)[number]

const STORAGE_KEY = 'apc-locale'

function _unwrapLocale(raw: any): string {
  if (typeof raw === 'string') return raw
  if (raw && typeof raw === 'object' && 'value' in raw) return raw.value
  return String(raw)
}

export function getDefaultLocale(): SupportedLocale {
  if (typeof window !== 'undefined') {
    const saved = window.localStorage.getItem(STORAGE_KEY) as SupportedLocale | null
    if (saved && SUPPORTED_LOCALES.includes(saved)) return saved
    const nav = window.navigator?.language ?? 'zh-CN'
    if (nav.toLowerCase().startsWith('en')) return 'en-US'
  }
  return 'zh-CN'
}

export const i18n = createI18n({
  legacy: false,
  locale: getDefaultLocale(),
  fallbackLocale: 'en-US',
  messages: {
    'zh-CN': zhCN,
    'en-US': enUS,
  },
})

export function setLocale(locale: SupportedLocale): void {
  if (!SUPPORTED_LOCALES.includes(locale)) return
  const loc: any = i18n.global.locale
  if (typeof loc === 'string') {
    ;(i18n.global as any).locale = locale
  } else {
    loc.value = locale
  }
  if (typeof window !== 'undefined') {
    window.localStorage.setItem(STORAGE_KEY, locale)
  }
  const el = document?.documentElement
  if (el) el.setAttribute('lang', locale)
}

export function getLocale(): SupportedLocale {
  const raw = _unwrapLocale((i18n.global as any).locale)
  return (SUPPORTED_LOCALES.includes(raw as SupportedLocale) ? raw : 'zh-CN') as SupportedLocale
}

export function toggleLocale(): SupportedLocale {
  const next = getLocale() === 'zh-CN' ? 'en-US' : 'zh-CN'
  setLocale(next)
  return next
}

export function useAppI18n() {
  return useI18n<false>()
}

export function installI18n(app: any): void {
  app.use(i18n)
  const el = document?.documentElement
  if (el) el.setAttribute('lang', getLocale())
}

export { getElementPlusLocale } from './elementPlusLocale'