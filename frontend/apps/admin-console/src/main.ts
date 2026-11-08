import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus, { ElNotification } from 'element-plus'
import 'element-plus/dist/index.css'
import './global.css'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'

import App from './App.vue'
import router from './router'
import { installErrorHandler, installI18n, getElementPlusLocale } from '@agentportcore/engine-ui-kit'
import { setErrorHandler } from '@agentportcore/shared-lib'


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

app.mount('#app')