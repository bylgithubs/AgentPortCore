import { createRouter, createWebHistory } from 'vue-router'
import Chat from '../views/Chat.vue'
import History from '../views/History.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'Chat',
      component: Chat,
      meta: { title: 'Product A · AI 对话' },
    },
    {
      path: '/history',
      name: 'History',
      component: History,
      meta: { title: '会话历史' },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

export default router