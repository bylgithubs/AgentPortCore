import { createRouter, createWebHistory } from 'vue-router'

const Chat = () => import('../views/Chat.vue')
const History = () => import('../views/History.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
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

export default router