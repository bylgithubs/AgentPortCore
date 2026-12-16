import { createRouter, createWebHistory } from 'vue-router'
import { isAppAuthenticated, clearAuth } from '@agentportcore/shared-lib'

const Chat = () => import('../views/Chat.vue')
const History = () => import('../views/History.vue')
const Login = () => import('../views/Login.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'Login', component: Login, meta: { title: '登录', public: true } },
    {
      path: '/',
      name: 'Chat',
      component: Chat,
      meta: { title: 'productA.title' },
    },
    {
      path: '/history',
      name: 'History',
      component: History,
      meta: { title: 'productA.historyTitle' },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.beforeEach((to) => {
  const ok = isAppAuthenticated()
  if (!ok) clearAuth()
  const isPublic = to.meta.public === true
  if (!isPublic && !ok) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (isPublic && ok) {
    return { path: '/' }
  }
})

export default router