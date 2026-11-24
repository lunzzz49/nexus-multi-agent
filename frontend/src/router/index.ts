import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      component: () => import('@/components/layout/AppLayout.vue'),
      meta: { requiresAuth: true },
      children: [
        { path: '', redirect: '/dashboard' },
        {
          path: 'dashboard',
          name: 'dashboard',
          component: () => import('@/views/DashboardView.vue'),
        },
        // 统一助手：一个输入框接住所有请求，自动识别意图
        {
          path: 'chat',
          name: 'chat',
          component: () => import('@/views/UnifiedChatView.vue'),
        },
        // 供应商准入
        {
          path: 'supplier',
          name: 'supplier',
          component: () => import('@/views/supplier/SupplierView.vue'),
        },
        // 上架合规审核
        {
          path: 'listing',
          name: 'listing',
          component: () => import('@/views/listing/ListingView.vue'),
        },
        // 营销文案
        {
          path: 'campaign',
          name: 'campaign',
          component: () => import('@/views/campaign/CampaignView.vue'),
        },
        // 智能客服问答
        {
          path: 'cs',
          name: 'cs',
          component: () => import('@/views/cs/CsChatView.vue'),
        },
        // 售后工单
        {
          path: 'aftersale',
          name: 'aftersale',
          component: () => import('@/views/aftersale/AftersaleView.vue'),
        },
        // 话术陪练
        {
          path: 'training',
          name: 'training',
          component: () => import('@/views/training/TrainingView.vue'),
        },
      ],
    },
  ],
})

router.beforeEach((to) => {
  const auth = useAuthStore()
  if (to.meta.public) return true
  if (to.meta.requiresAuth && !auth.isLoggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  return true
})

export default router
