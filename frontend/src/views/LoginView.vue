<template>
  <div class="login-screen">
    <section class="login-plate">
      <div class="login-brand">
        <p class="login-mark">EcomAgent</p>
        <h1>电商多智能体<br />运营中台</h1>
        <p class="login-line">
          供应商准入、上架合规、营销文案、售前咨询、售后处置，六个智能体，一套刻度。
        </p>
        <dl class="login-facts">
          <div><dt>智能体</dt><dd class="num">6</dd></div>
          <div><dt>节点</dt><dd class="num">51</dd></div>
          <div><dt>流程</dt><dd class="num">3</dd></div>
        </dl>
      </div>

      <form class="login-form" @submit.prevent="handleLogin">
        <h2>登录</h2>

        <label class="field">
          <span class="tiny muted">用户名</span>
          <input
            v-model="form.username"
            type="text"
            autocomplete="username"
            placeholder="operator / cs / reviewer / admin"
          />
        </label>

        <label class="field">
          <span class="tiny muted">密码</span>
          <input v-model="form.password" type="password" autocomplete="current-password" placeholder="密码" />
        </label>

        <button class="btn btn--primary login-submit" type="submit" :disabled="loading">
          {{ loading ? '登录中' : '登录' }}
        </button>

        <p v-if="errorText" class="login-error">{{ errorText }}</p>

        <div class="demo">
          <p class="tiny muted">演示账号，点选即填</p>
          <table class="data">
            <thead>
              <tr>
                <th scope="col">角色</th>
                <th scope="col">用户名</th>
                <th scope="col">密码</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="acc in demoAccounts" :key="acc.user" class="demo-row" @click="fill(acc)">
                <td>{{ acc.label }}</td>
                <td class="num">{{ acc.user }}</td>
                <td class="num muted">{{ acc.pwd }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </form>
    </section>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api/auth'
import { useAuthStore, type UserRole } from '@/stores/auth'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const loading = ref(false)
const errorText = ref('')
const form = reactive({ username: '', password: '' })

const demoAccounts = [
  { label: '运营', user: 'operator', pwd: 'Operator@123456' },
  { label: '客服', user: 'cs', pwd: 'Cs@123456' },
  { label: '审核', user: 'reviewer', pwd: 'Reviewer@123456' },
  { label: '管理员', user: 'admin', pwd: 'Admin@123456' },
]

function fill(acc: { user: string; pwd: string }) {
  form.username = acc.user
  form.password = acc.pwd
  errorText.value = ''
}

async function handleLogin() {
  if (!form.username || !form.password) {
    errorText.value = '用户名和密码都要填'
    return
  }

  loading.value = true
  errorText.value = ''
  try {
    const { data } = await authApi.login({
      username: form.username,
      password: form.password,
    })
    auth.login(data.access_token, {
      userId: data.user_id,
      role: data.role as UserRole,
      tenantId: '',
      username: form.username,
    })
    const redirect = (route.query.redirect as string) || '/dashboard'
    router.push(redirect)
  } catch {
    errorText.value = '用户名或密码错误'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-screen {
  min-height: 100vh;
  display: grid;
  place-items: center;
  background: var(--color-ink);
  padding: var(--space-lg);
}

.login-plate {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 380px;
  width: 100%;
  max-width: 940px;
  border: var(--rule-bar) solid var(--color-paper);
  background: var(--color-paper);
}

.login-brand {
  background: var(--color-ink);
  color: var(--color-paper);
  padding: var(--space-xl) var(--space-lg);
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
  border-right: var(--rule-bar) solid var(--color-paper);
}

.login-mark {
  font-size: var(--text-xs);
  font-weight: 500;
  color: var(--color-accent-2);
}

.login-brand h1 {
  color: var(--color-paper);
  font-size: var(--text-2xl);
  max-width: 16ch;
  text-wrap: balance;
}

.login-line {
  font-size: var(--text-sm);
  line-height: 1.7;
  color: var(--color-ink-soft);
  max-width: 34ch;
}

.login-facts {
  display: flex;
  gap: var(--space-lg);
  margin: 0;
  padding-top: var(--space-md);
  border-top: var(--rule-hair) solid var(--color-ink-rule);
}

.login-facts dt {
  font-size: var(--text-xs);
  color: var(--color-ink-faint);
}

.login-facts dd {
  margin: var(--space-3xs) 0 0;
  font-size: var(--text-xl);
  font-weight: 800;
  color: var(--color-accent-2);
}

.login-form {
  padding: var(--space-lg);
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.login-form h2 {
  font-size: var(--text-lg);
  margin-bottom: var(--space-2xs);
}

.field {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}

.field input {
  min-height: 38px;
  padding: 0 var(--space-xs);
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
}

.field input:focus-visible {
  outline: 2px solid var(--color-accent);
  outline-offset: 0;
}

.login-submit {
  min-height: 40px;
  margin-top: var(--space-2xs);
}

.login-error {
  font-size: var(--text-xs);
  color: var(--color-risk-high);
}

.demo {
  margin-top: var(--space-sm);
  padding-top: var(--space-sm);
  border-top: var(--rule-hair) solid var(--color-rule);
}

.demo p {
  margin-bottom: var(--space-2xs);
}

.demo table {
  font-size: var(--text-xs);
}

.demo table th,
.demo table td {
  padding: var(--space-3xs) var(--space-2xs);
}

.demo-row {
  cursor: pointer;
}

.demo-row:hover {
  background: var(--color-accent-wash);
}

@media (max-width: 52rem) {
  .login-plate {
    grid-template-columns: minmax(0, 1fr);
  }

  .login-brand {
    border-right: 0;
    border-bottom: var(--rule-bar) solid var(--color-paper);
    padding: var(--space-lg) var(--space-md);
  }
}
</style>
