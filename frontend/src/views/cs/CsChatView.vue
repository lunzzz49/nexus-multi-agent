<template>
  <div class="chat-shell">
    <section class="panel chat-panel">
      <header class="panel__head">
        <div class="row">
          <h2>智能客服问答</h2>
          <span class="tag tag--quiet">知识库 + 外部兜底</span>
        </div>
        <button class="btn" type="button" @click="reset">新会话</button>
      </header>

      <div ref="scrollRef" class="chat-log" aria-live="polite">
        <div v-if="messages.length === 0" class="chat-empty">
          <p>模拟买家提问。AI 先查店铺知识库，答不上来会转人工并沉淀为待补充问题。</p>
          <div class="row">
            <button
              v-for="q in quickQuestions"
              :key="q"
              class="chip"
              type="button"
              @click="send(q)"
            >
              {{ q }}
            </button>
          </div>
        </div>

        <article
          v-for="(m, i) in messages"
          :key="i"
          class="turn"
          :class="m.role === 'user' ? 'turn--buyer' : 'turn--agent'"
        >
          <div class="turn__body">
            <p class="turn__text">{{ m.text }}</p>
            <div v-if="m.meta" class="turn__meta">
              <span v-if="m.meta.answer_mode" class="tag tag--quiet">
                {{ modeLabel(m.meta.answer_mode) }}
              </span>
              <span v-if="m.meta.confidence != null" class="tag tag--live num">
                置信度 {{ (m.meta.confidence * 100).toFixed(0) }}%
              </span>
              <span v-if="m.meta.pending_question_id" class="tag tag--mid">
                已转人工，待补知识
              </span>
            </div>
            <p v-if="m.meta?.sources?.length" class="turn__source">
              来源：{{ m.meta.sources.join(' / ') }}
            </p>
          </div>
        </article>

        <article v-if="loading" class="turn turn--agent">
          <div class="turn__body">
            <p class="turn__text muted">检索知识库中</p>
          </div>
        </article>
      </div>

      <div class="composer">
        <textarea
          v-model="input"
          class="composer__input"
          rows="2"
          placeholder="输入买家问题，Enter 发送，Shift+Enter 换行"
          @keydown.enter.exact.prevent="send()"
        />
        <button class="btn btn--primary" type="button" :disabled="loading" @click="send()">
          发送
        </button>
      </div>
    </section>

    <aside class="panel queue-panel">
      <header class="panel__head">
        <h2>待补充问题</h2>
        <button class="btn" type="button" @click="loadPending">刷新</button>
      </header>
      <div class="panel__body queue-body">
        <p class="tiny muted">答不上来的问题沉到这里，运营补充后可直接变成标准话术。</p>

        <p v-if="pending.length === 0" class="queue-empty">暂无待补充问题</p>

        <article v-for="p in pending" :key="p.id" class="queue-item">
          <p class="queue-item__text">{{ p.question }}</p>
          <p class="queue-item__meta num">
            置信度 {{ (p.confidence * 100).toFixed(0) }}%
            <span class="muted"> · {{ p.created_at?.slice(0, 16).replace('T', ' ') }}</span>
          </p>
        </article>
      </div>
    </aside>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { ask, listPending, type PendingQuestion } from '@/api/csqa'

defineOptions({ name: 'CsChatView' })

interface Msg {
  role: 'user' | 'assistant'
  text: string
  meta?: any
}

const quickQuestions = [
  '保温杯能装咖啡吗，会不会串味',
  '记忆棉枕适合颈椎不好的人吗',
  '这个支持七天无理由退货吗',
  '什么时候发货，能到杭州吗',
  '灯是国AA级的吗，有认证吗',
]

const messages = ref<Msg[]>([])
const input = ref('')
const loading = ref(false)
const sessionId = ref('')
const pending = ref<PendingQuestion[]>([])
const scrollRef = ref<HTMLElement>()

function modeLabel(mode: string) {
  return (
    { kb: '知识库命中', direct: '保守直答', external: '外部检索', chitchat: '闲聊' } as Record<string, string>
  )[mode] ?? mode
}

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
    const data = await ask(text, sessionId.value)
    sessionId.value = data.session_id
    messages.value.push({
      role: 'assistant',
      text: data.answer,
      meta: {
        answer_mode: data.answer_mode,
        confidence: data.confidence,
        sources: data.sources,
        pending_question_id: data.pending_question_id,
      },
    })
    if (data.pending_question_id) loadPending()
  } catch {
    ElMessage.error('问答失败，请检查后端服务')
    messages.value.push({ role: 'assistant', text: '服务暂时不可用，请稍后重试。' })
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

async function loadPending() {
  try {
    const data = await listPending('pending', 20)
    pending.value = data.items
  } catch {
    /* 静默失败，不打断主流程 */
  }
}

onMounted(loadPending)
</script>

<style scoped>
.chat-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: var(--space-md);
  height: calc(100vh - 56px - var(--space-lg) * 2);
  min-height: 520px;
}

.chat-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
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
  margin: auto;
  padding: var(--space-lg) 0;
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
  max-width: 100%;
}

.turn--buyer {
  justify-content: flex-end;
}

.turn__body {
  max-width: 78%;
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  padding: var(--space-sm) var(--space-md);
}

.turn--buyer .turn__body {
  background: var(--color-accent);
  border-color: var(--color-accent);
  color: var(--color-accent-ink);
}

.turn__text {
  font-size: var(--text-sm);
  line-height: 1.65;
  white-space: pre-wrap;
}

.turn__meta {
  display: flex;
  gap: var(--space-2xs);
  flex-wrap: wrap;
  margin-top: var(--space-xs);
}

.turn--buyer .turn__meta .tag {
  border-color: var(--color-on-accent-soft);
  color: var(--color-accent-ink);
  background: transparent;
}

.turn__source {
  margin-top: var(--space-2xs);
  font-size: var(--text-xs);
  color: var(--color-muted);
}

.turn--buyer .turn__source {
  color: var(--color-on-accent-text);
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

.composer__input:focus-visible {
  outline: 2px solid var(--color-accent);
  outline-offset: 0;
}

.queue-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.queue-body {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.queue-empty {
  color: var(--color-muted);
  font-size: var(--text-sm);
  padding: var(--space-lg) 0;
  text-align: center;
}

.queue-item {
  border-top: var(--rule-hair) solid var(--color-rule);
  padding-top: var(--space-sm);
}

.queue-item__text {
  font-size: var(--text-sm);
  line-height: 1.6;
  white-space: pre-wrap;
}

.queue-item__meta {
  margin-top: var(--space-2xs);
  font-size: var(--text-xs);
  color: var(--color-ink-2);
}

@media (max-width: 76rem) {
  .chat-shell {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .chat-log {
    min-height: 360px;
  }
}
</style>
