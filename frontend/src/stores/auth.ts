import { defineStore } from 'pinia'
import { ref, computed } from 'vue'

export type UserRole = 'operator' | 'cs' | 'reviewer' | 'admin'

export interface UserInfo {
  userId: string
  role: UserRole
  tenantId: string
  username?: string
}

const TOKEN_KEY = 'ecom-agent-token'
const USER_KEY = 'ecom-agent-user'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(localStorage.getItem(TOKEN_KEY))
  const user = ref<UserInfo | null>((() => {
    try {
      return JSON.parse(localStorage.getItem(USER_KEY) ?? 'null')
    } catch {
      return null
    }
  })())

  const isLoggedIn = computed(() => !!token.value)

  // 审核 / 主管：可做上架复核、售后审批、文案确认
  const isReviewer = computed(() =>
    user.value?.role === 'reviewer' || user.value?.role === 'admin'
  )

  // 运营：可提交商品、发起文案、查看全部工单
  const isOperator = computed(() =>
    user.value?.role === 'operator' || user.value?.role === 'admin'
  )

  const roleLabel = computed(() => {
    const map: Record<string, string> = {
      operator: '运营',
      cs: '客服',
      reviewer: '审核',
      admin: '管理员',
    }
    return map[user.value?.role ?? ''] ?? ''
  })

  function login(accessToken: string, userInfo: UserInfo) {
    token.value = accessToken
    user.value = userInfo
    localStorage.setItem(TOKEN_KEY, accessToken)
    localStorage.setItem(USER_KEY, JSON.stringify(userInfo))
  }

  function logout() {
    token.value = null
    user.value = null
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  }

  return { token, user, isLoggedIn, isReviewer, isOperator, roleLabel, login, logout }
})
