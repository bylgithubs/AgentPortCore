import zhCn from 'element-plus/es/locale/lang/zh-cn'
import en from 'element-plus/es/locale/lang/en'
import { getLocale } from './index'

export const elementPlusLocales: Record<string, any> = {
  'zh-CN': zhCn,
  'en-US': en,
}

export function getElementPlusLocale(): any {
  return elementPlusLocales[getLocale()] ?? zhCn
}