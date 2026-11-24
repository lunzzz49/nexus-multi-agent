<template>
  <div class="train-shell">
    <section class="panel train-panel">
      <header class="panel__head">
        <div class="row">
          <h2>话术陪练</h2>
          <span v-if="sessionId" class="tag tag--live">{{ stageLabel(currentStage) }}</span>
        </div>
        <button
          v-if="sessionId && !report"
          class="btn"
          type="button"
          :disabled="loading"
          @click="finish"
        >
          结束并出报告
        </button>
      </header>

      <div v-if="!sessionId" class="panel__body setup">
        <h3 class="sub-head">选择陪练场景</h3>
        <p class="tiny muted">
          AI 扮演买家，按开场接待、商品知识、异议处理、催付成交四阶段递进施压，每阶段轮次达标才推进。
        </p>

        <div class="segmented">
          <button
            v-for="s in scenes"
            :key="s.value"
            type="button"
            class="segmented__cell"
            :class="{ 'is-on': scene === s.value }"
            @click="scene = s.value"
          >
            {{ s.label }}
          </button>
        </div>

        <button class="btn btn--primary" type="button" :disabled="starting" @click="start">
          {{ starting ? '准备中' : '开始陪练' }}
        </button>
      </div>

      <template v-else>
        <div ref="scrollRef" class="train-log" aria-live="polite">
          <article
            v-for="(m, i) in messages"
            :key="i"
            class="turn"
            :class="m.role === 'user' ? 'turn--agent' : 'turn--buyer'"
          >
            <div class="turn__body">
              <span class="turn__who tiny">{{ m.role === 'user' ? '坐席' : '买家' }}</span>
              <p class="turn__text">{{ m.text }}</p>
            </div>
          </article>

          <article v-if="loading" class="turn turn--buyer">
            <div class="turn__body">
              <span class="turn__who tiny">买家</span>
              <p class="turn__text muted">正在输入</p>
            </div>
          </article>
        </div>

        <div v-if="!report" class="composer">
          <textarea
            v-model="input"
            class="composer__input"
            rows="2"
            placeholder="作为客服回复，Enter 发送"
            @keydown.enter.exact.prevent="reply()"
          />
          <button class="btn btn--primary" type="button" :disabled="loading" @click="reply()">
            回复
          </button>
        </div>
      </template>
    </section>

    <aside class="stack side">
      <section class="panel">
        <header class="panel__head">
          <h2>逐轮评估</h2>
          <span class="tiny muted">{{ evaluations.length }} 轮</span>
        </header>
        <div class="panel__body side-body">
          <p v-if="!evaluations.length" class="empty-line">开始陪练后显示双轨评分</p>
          <article v-for="(e, i) in evaluations" :key="i" class="eval">
            <div class="eval__head">
              <span class="num">第 {{ e.round ?? i + 1 }} 轮 · {{ stageLabel(e.stage) }}</span>
              <span class="row">
                <span class="tag" :class="(e.compliance_score ?? 0) >= 75 ? 'tag--low' : 'tag--mid'">
                  规范 {{ e.compliance_score }}
                </span>
                <span class="tag" :class="(e.empathy_score ?? 0) >= 75 ? 'tag--low' : 'tag--mid'">
                  共情 {{ e.empathy_score }}
                </span>
              </span>
            </div>
            <p v-if="e.improvements?.length" class="eval__tip">{{ e.improvements[0] }}</p>
            <p v-if="e.flags?.length" class="eval__flag">{{ e.flags.join('；') }}</p>
          </article>
        </div>
      </section>

      <section v-if="report" class="panel">
        <header class="panel__head">
          <h2>能力报告</h2>
          <span class="tag tag--live num">{{ report.overall_score }} 分</span>
        </header>
        <div class="panel__body side-body">
          <table class="data dim-table">
            <thead>
              <tr>
                <th scope="col">维度</th>
                <th scope="col">分</th>
                <th scope="col">分布</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in report.dimensions" :key="d.name">
                <td>{{ d.name }}</td>
                <td class="num strong">{{ d.score }}</td>
                <td>
                  <div class="scale" :class="d.score >= 75 ? 'scale--low' : d.score >= 60 ? 'scale--mid' : 'scale--high'">
                    <div class="scale__fill" :style="{ width: d.score + '%' }" />
                  </div>
                </td>
              </tr>
            </tbody>
          </table>

          <template v-if="report.must_fix?.length">
            <h3 class="sub-head">必须改掉</h3>
            <ul class="plain">
              <li v-for="m in report.must_fix" :key="m">{{ m }}</li>
            </ul>
          </template>

          <template v-if="report.scripts?.length">
            <h3 class="sub-head">可用话术</h3>
            <ul class="plain">
              <li v-for="s in report.scripts" :key="s">{{ s }}</li>
            </ul>
          </template>
        </div>
      </section>
    </aside>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { finishTraining, replyTraining, startTraining, type TrainingReport } from '@/api/training'

interface Msg {
  role: 'user' | 'assistant'
  text: string
}

const scenes = [
  { label: '通用接待', value: 'general' },
  { label: '价格异议', value: 'high_price' },
  { label: '质量投诉', value: 'quality_complaint' },
  { label: '物流催单', value: 'logistics' },
]

const scene = ref('general')
const sessionId = ref('')
const messages = ref<Msg[]>([])
const input = ref('')
const loading = ref(false)
const starting = ref(false)
const currentStage = ref('greeting')
const evaluations = ref<any[]>([])
const report = ref<TrainingReport | null>(null)
const scrollRef = ref<HTMLElement>()

function stageLabel(s?: string) {
  return (
    {
      greeting: '开场接待',
      product: '商品知识',
      objection: '异议处理',
      closing: '催付成交',
      finished: '已结束',
    } as Record<string, string>
  )[s ?? ''] ?? '开场接待'
}

async function scrollBottom() {
  await nextTick()
  scrollRef.value?.scrollTo({ top: scrollRef.value.scrollHeight, behavior: 'smooth' })
}

async function start() {
  starting.value = true
  try {
    const data = await startTraining(scene.value)
    sessionId.value = data.session_id
    messages.value = [{ role: 'assistant', text: data.customer_message }]
    await scrollBottom()
  } catch {
    ElMessage.error('启动陪练失败')
  } finally {
    starting.value = false
  }
}

async function reply() {
  const text = input.value.trim()
  if (!text || loading.value) return

  messages.value.push({ role: 'user', text })
  input.value = ''
  loading.value = true
  await scrollBottom()

  try {
    const data = await replyTraining(sessionId.value, text)
    const structured = data.structured ?? {}

    if (structured.latest_evaluation) {
      evaluations.value = [...evaluations.value, structured.latest_evaluation]
    }
    if (structured.current_stage) currentStage.value = structured.current_stage

    if (data.report) {
      report.value = data.report
    } else if (data.customer_message) {
      messages.value.push({ role: 'assistant', text: data.customer_message })
    }
  } catch {
    ElMessage.error('回复失败')
  } finally {
    loading.value = false
    await scrollBottom()
  }
}

async function finish() {
  loading.value = true
  try {
    const data = await finishTraining(sessionId.value)
    if (data.report) {
      report.value = data.report
      currentStage.value = 'finished'
    } else {
      ElMessage.warning('报告生成失败，请查看日志')
    }
  } catch {
    ElMessage.error('结束失败')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.train-shell {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  gap: var(--space-md);
  height: calc(100vh - 56px - var(--space-lg) * 2);
  min-height: 520px;
}

.train-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.setup {
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
  align-items: flex-start;
  justify-content: center;
  flex: 1;
  padding: var(--space-lg) var(--space-md);
}

.sub-head {
  font-size: var(--text-sm);
  font-weight: 800;
  letter-spacing: 0;
  max-width: none;
  margin-bottom: var(--space-2xs);
}

.segmented {
  display: flex;
  flex-wrap: wrap;
  margin-top: var(--space-xs);
}

.segmented__cell {
  border: var(--rule-bar) solid var(--color-ink);
  border-right-width: 0;
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
  font-weight: 500;
  padding: 0 var(--space-md);
  min-height: var(--control-h);
  cursor: pointer;
  transition: background-color var(--dur-micro) steps(1), color var(--dur-micro) steps(1);
}

.segmented__cell:last-child {
  border-right-width: var(--rule-bar);
}

.segmented__cell.is-on {
  background: var(--color-ink);
  color: var(--color-accent-2);
}

.train-log {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-md);
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.turn {
  display: flex;
}

.turn--agent {
  justify-content: flex-end;
}

.turn__body {
  max-width: 76%;
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  padding: var(--space-xs) var(--space-sm);
}

.turn--agent .turn__body {
  background: var(--color-accent);
  border-color: var(--color-accent);
  color: var(--color-accent-ink);
}

.turn__who {
  display: block;
  font-weight: 500;
  color: var(--color-muted);
  margin-bottom: var(--space-3xs);
}

.turn--agent .turn__who {
  color: var(--color-on-accent-text);
}

.turn__text {
  font-size: var(--text-sm);
  line-height: 1.65;
  white-space: pre-wrap;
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
  max-height: 42vh;
  overflow-y: auto;
}

.eval {
  border-top: var(--rule-hair) solid var(--color-rule);
  padding: var(--space-xs) 0;
}

.eval:first-child {
  border-top: 0;
}

.eval__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-xs);
  font-size: var(--text-xs);
  flex-wrap: wrap;
}

.eval__tip {
  margin-top: var(--space-3xs);
  font-size: var(--text-xs);
  color: var(--color-muted);
  line-height: 1.55;
}

.eval__flag {
  margin-top: var(--space-3xs);
  font-size: var(--text-xs);
  color: var(--color-risk-high);
}

.dim-table td {
  font-size: var(--text-xs);
  padding-block: var(--space-2xs);
}

.dim-table .scale {
  min-width: 80px;
}

.plain {
  margin: 0 0 var(--space-sm);
  padding-left: var(--space-md);
  font-size: var(--text-xs);
  color: var(--color-ink-2);
  line-height: 1.7;
}

.empty-line {
  padding: var(--space-md) 0;
  color: var(--color-muted);
  font-size: var(--text-sm);
}

@media (max-width: 80rem) {
  .train-shell {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .train-log {
    min-height: 340px;
  }
}
</style>
