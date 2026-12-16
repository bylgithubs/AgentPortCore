import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus, { ElNotification } from 'element-plus'
import 'element-plus/dist/index.css'
import './global.css'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'

import App from './App.vue'
import router from './router'
import { installErrorHandler, installI18n, getElementPlusLocale } from '@agentportcore/engine-ui-kit'
import { setErrorHandler, getAccessToken, setAppContext } from '@agentportcore/shared-lib'
import { useAuthStore } from './stores/auth'

setAppContext('console')

const REQUIRE_LOGIN = import.meta.env.VITE_REQUIRE_LOGIN !== 'false'

const app = createApp(App)

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

installI18n(app)
installErrorHandler(app)

app.use(createPinia())
app.use(router)
app.use(ElementPlus, { locale: getElementPlusLocale() })

setErrorHandler((message) => {
  ElNotification.error({
    message,
    duration: 3000,
    showClose: false,
    customClass: 'apc-error-notification',
  })
})

async function autoLogin() {
  if (REQUIRE_LOGIN || getAccessToken()) return
  try {
    const authStore = useAuthStore()
    await authStore.login({
      identifier: 'admin123',
      password: 'admin123',
      client: 'console',
    })
  } catch {
    // 自动登录失败时降级到正常登录流程
  }
}

;(async () => {
  await autoLogin()
  await router.isReady()
  app.mount('#app')
})()