<template>
  <div class="shell">
    <Sidebar />
    <div class="main">
      <header class="topbar">
        <h1 class="topbar__title">{{ pageTitle }}</h1>
        <div class="topbar__meta">
          <span class="tag tag--quiet">{{ auth.roleLabel }}</span>
          <span>{{ auth.user?.username ?? auth.user?.userId }}</span>
          <button class="btn" type="button" @click="handleCommand('logout')">退出</button>
        </div>
      </header>

      <div class="nav-progress-bar" :class="{ active: navigating }" />

      <main class="view">
        <router-view v-slot="{ Component }" :key="routerViewKey">
          <keep-alive :include="['CsChatView', 'UnifiedChatView']">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onErrorCaptured } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import Sidebar from './Sidebar.vue'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

// 页面标题：路由 → 控制台里的作业名
const TITLES: Record<string, string> = {
  '/dashboard': '运营工作台',
  '/chat': '统一助手',
  '/supplier': '供应商准入',
  '/listing': '上架合规审核',
  '/campaign': '营销文案',
  '/cs': '智能客服问答',
  '/aftersale': '售后工单',
  '/training': '话术陪练',
}

const pageTitle = computed(() => {
  const key = Object.keys(TITLES).find(k => route.path === k || route.path.startsWith(k + '/'))
  return key ? TITLES[key] : 'EcomAgent'
})

const navigating = ref(false)
router.beforeEach(() => { navigating.value = true })
router.afterEach(() => { navigating.value = false })

// 错误边界：捕获 RouterView 渲染崩溃，换 key 强制重挂载
const routerViewKey = ref(0)
let lastRecoveryAt = 0
onErrorCaptured((_err, _instance, _info) => {
  const now = Date.now()
  if (now - lastRecoveryAt > 500) {
    lastRecoveryAt = now
    routerViewKey.value++
  }
  return false
})

function handleCommand(cmd: string) {
  if (cmd === 'logout') {
    auth.logout()
    router.push('/login')
  }
}
</script>

<style scoped>
.nav-progress-bar {
  height: 2px;
  background: transparent;
  overflow: hidden;
  flex-shrink: 0;
}

.nav-progress-bar.active {
  background: var(--color-accent-wash);
}

.nav-progress-bar.active::after {
  content: '';
  display: block;
  height: 100%;
  width: 40%;
  background: var(--color-accent);
  animation: nav-scan 0.9s steps(6) infinite;
}

@keyframes nav-scan {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(350%); }
}
</style>
