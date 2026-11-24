<template>
  <div class="unified-shell">
    <section class="panel chat-panel">
      <header class="panel__head">
        <div class="row">
          <h2>统一助手</h2>
          <span class="tag tag--quiet">自动识别意图</span>
        </div>
        <div class="row">
          <select v-model="agentType" class="mini-select">
            <option value="">自动识别</option>
            <option v-for="a in catalog.agents" :key="a.key" :value="a.key">{{ a.label }}</option>
          </select>
          <button class="btn" type="button" @click="reset">新会话</button>
        </div>
      </header>

      <div ref="scrollRef" class="chat-log" aria-live="polite">
        <div v-if="messages.length === 0" class="chat-empty">
          <p>一个输入框接住所有请求。描述你要做的事，系统自动路由到对应智能体。</p>
          <div class="row">
            <button v-for="q in examples" :key="q" class="chip" type="button" @click="send(q)">
              {{ q }}
            </button>
          </div>
        </div>

        <article
          v-for="(m, i) in messages"
          :key="i"
          class="turn"
          :class="m.role === 'user' ? 'turn--you' : 'turn--agent'"
        >
          <div class="turn__body">
            <div v-if="m.meta?.agent_label" class="turn__route">
              <span class="tag tag--quiet">{{ m.meta.agent_label }}</span>
              <span class="tiny muted">{{ m.meta.routed_by === 'intent' ? '自动识别' : '手动指定' }}</span>
            </div>
            <p class="turn__text">{{ m.text }}</p>
            <p v-if="m.meta?.awaiting_human" class="turn__flag">
              需要人工确认，请到对应业务页完成审批
            </p>
          </div>
        </article>

        <article v-if="loading" class="turn turn--agent">
          <div class="turn__body">
            <p class="turn__text muted">智能体处理中</p>
          </div>
        </article>
      </div>

      <div class="composer">
        <textarea
          v-model="input"
          class="composer__input"
          rows="2"
          placeholder="描述你的需求，Enter 发送，Shift+Enter 换行"
          @keydown.enter.exact.prevent="send()"
        />
        <button class="btn btn--primary" type="button" :disabled="loading" @click="send()">
          发送
        </button>
      </div>
    </section>

    <aside class="stack side">
      <section class="panel">
        <header class="panel__head">
          <h2>串联流程</h2>
        </header>
        <div class="panel__body side-body">
          <p class="tiny muted">多个智能体按业务顺序串起来跑，前一步结论传给下一步。</p>
          <div v-for="p in catalog.pipelines" :key="p.key" class="pipe">
            <span class="pipe__name">{{ p.label }}</span>
            <button class="btn" type="button" :disabled="loading" @click="runPipe(p.key)">
              运行
            </button>
          </div>
        </div>
      </section>

      <section class="panel">
        <header class="panel__head">
          <h2>能做什么</h2>
        </header>
        <div class="panel__body side-body">
          <ul class="plain">
            <li v-for="a in catalog.agents" :key="a.key">{{ a.label }}</li>
          </ul>
        </div>
      </section>
    </aside>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { listAgents, runPipeline, unifiedChat, type AgentCatalog } from '@/api/unified'

defineOptions({ name: 'UnifiedChatView' })

interface Msg {
  role: 'user' | 'assistant'
  text: string
  meta?: any
}

const examples = [
  '帮我看看这批商品标题有没有违禁词',
  '买家说杯子有划痕要求退货，帮我出处置方案',
  '给保温杯写一版详情页文案，主打通勤场景',
  '这个供应商的质检报告能过吗',
  '保温杯能装碳酸饮料吗',
]

const messages = ref<Msg[]>([])
const input = ref('')
const loading = ref(false)
const sessionId = ref('')
const agentType = ref('')
const scrollRef = ref<HTMLElement>()
const catalog = ref<AgentCatalog>({ agents: [], pipelines: [] })

async function scrollBottom() {
  await nextTick()
  scrollRef.value?.scrollTo({ top: scrollRef.value.scrollHeight, behavior: 'smooth' })
}

async function send(preset?: string) {
  const text = (preset ?? input.value).trim()
  if (!text || loading.value) return

  messages.value.push({ role: 'user', text })
  input.value = ''
  loading.value = true
  await scrollBottom()

  try {
    const data = await unifiedChat(text, sessionId.value, agentType.value || undefined)
    sessionId.value = data.session_id
    messages.value.push({
      role: 'assistant',
      text: data.content || data.error_msg || '无返回内容',
      meta: { agent_label: data.agent_label, routed_by: data.routed_by, awaiting_human: data.awaiting_human },
    })
  } catch {
    ElMessage.error('请求失败，请检查后端服务')
  } finally {
    loading.value = false
    await scrollBottom()
  }
}

async function runPipe(key: string) {
  loading.value = true
  messages.value.push({ role: 'user', text: `运行流程：${key}` })
  try {
    const data = await runPipeline(key, input.value || '按流程执行', {})
    messages.value.push({
      role: 'assistant',
      text: data.content || '流程已执行',
      meta: { agent_label: data.pipeline_label, routed_by: 'explicit' },
    })
  } catch {
    ElMessage.error('流程执行失败')
  } finally {
    loading.value = false
    await scrollBottom()
  }
}

function reset() {
  messages.value = []
  sessionId.value = ''
  input.value = ''
}

onMounted(async () => {
  try {
    catalog.value = await listAgents()
  } catch {
    /* 忽略 */
  }
})
</script>

<style scoped>
.unified-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: var(--space-md);
  height: calc(100vh - 56px - var(--space-lg) * 2);
  min-height: 520px;
}

.chat-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.mini-select {
  min-height: 30px;
  max-width: 180px;
  padding: 0 var(--space-2xs);
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  font-family: var(--font-body);
  font-size: var(--text-xs);
}

.chat-log {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-md);
  display: flex;
  flex-direction: column;
  gap: var(--space-md);
}

.chat-empty {
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
  color: var(--color-muted);
  font-size: var(--text-sm);
  max-width: 66ch;
}

.chip {
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font: 500 var(--text-xs) / 1.6 var(--font-body);
  padding: var(--space-2xs) var(--space-xs);
  cursor: pointer;
  transition: background-color var(--dur-micro) steps(1), color var(--dur-micro) steps(1);
}

.chip:hover {
  background: var(--color-ink);
  color: var(--color-paper);
}

.turn {
  display: flex;
}

.turn--you {
  justify-content: flex-end;
}

.turn__body {
  max-width: 82%;
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  padding: var(--space-sm) var(--space-md);
}

.turn--you .turn__body {
  background: var(--color-accent);
  border-color: var(--color-accent);
  color: var(--color-accent-ink);
}

.turn__route {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  margin-bottom: var(--space-2xs);
}

.turn--you .turn__route .tag {
  border-color: var(--color-on-accent-soft);
  color: var(--color-accent-ink);
}

.turn__text {
  font-size: var(--text-sm);
  line-height: 1.7;
  white-space: pre-wrap;
}

.turn__flag {
  margin-top: var(--space-xs);
  padding: var(--space-2xs) var(--space-xs);
  border-left: var(--rule-bar) solid var(--color-accent-2);
  font-size: var(--text-xs);
  color: var(--color-ink-2);
}

.composer {
  display: flex;
  gap: var(--space-xs);
  align-items: flex-end;
  padding: var(--space-sm) var(--space-md);
  border-top: var(--rule-bar) solid var(--color-ink);
}

.composer__input {
  flex: 1;
  resize: none;
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
  line-height: 1.6;
  padding: var(--space-xs);
}

.side {
  min-height: 0;
}

.side-body {
  max-height: 34vh;
  overflow-y: auto;
}

.pipe {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-xs);
  padding: var(--space-xs) 0;
  border-top: var(--rule-hair) solid var(--color-rule);
}

.pipe:first-of-type {
  border-top: 0;
}

.pipe__name {
  font-size: var(--text-xs);
  line-height: 1.55;
  color: var(--color-ink-2);
}

.plain {
  margin: 0;
  padding-left: var(--space-md);
  font-size: var(--text-xs);
  color: var(--color-ink-2);
  line-height: 1.9;
}

@media (max-width: 80rem) {
  .unified-shell {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .chat-log {
    min-height: 340px;
  }
}
</style>
