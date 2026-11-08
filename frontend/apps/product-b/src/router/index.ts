import { createRouter, createWebHistory } from 'vue-router'
import { getAccessToken } from '@agentportcore/shared-lib'

const MainView = () => import('../views/Home.vue')
const Login = () => import('../views/Login.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'Login', component: Login, meta: { title: '登录', public: true } },
    {
      path: '/',
      name: 'Home',
      component: MainView,
      meta: { title: 'Product B' },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.beforeEach((to) => {
  const token = getAccessToken()
  const isPublic = to.meta.public === true
  if (!isPublic && !token) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (isPublic && token) {
    return { path: '/' }
  }
})

export default router