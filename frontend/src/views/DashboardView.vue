<template>
  <div class="stack">
    <div class="head">
      <div class="head__text">
        <h1>运营工作台</h1>
        <p>六个智能体覆盖供应商准入、上架合规、营销文案、售前咨询、售后处置，客服陪练贯穿能力提升。</p>
      </div>
      <div class="head__actions">
        <button class="btn" type="button" :disabled="checking" @click="runCheck">
          {{ checking ? '自检中' : '运行自检' }}
        </button>
      </div>
    </div>

    <section class="plate-row" aria-label="今日待办">
      <article
        v-for="s in stats"
        :key="s.label"
        class="plate plate--tap"
        role="link"
        tabindex="0"
        @click="go(s.href)"
        @keydown.enter="go(s.href)"
      >
        <span class="plate__label">{{ s.label }}</span>
        <span class="plate__figure">
          {{ s.value }}
          <span class="plate__unit">/ {{ s.limit }}</span>
        </span>
        <div class="scale" :class="scaleTone(s.n, s.limit)">
          <div class="scale__fill" :style="{ width: pct(s.n, s.limit) }" />
        </div>
      </article>
    </section>

    <section class="panel">
      <header class="panel__head">
        <h2>智能体清单</h2>
        <span class="tiny muted">节点数由后端图实时返回</span>
      </header>
      <div class="panel__body panel__body--flush table-wrap">
        <table class="data">
          <thead>
            <tr>
              <th scope="col">智能体</th>
              <th scope="col">阶段</th>
              <th scope="col">节点</th>
              <th scope="col">职责</th>
              <th scope="col">技术</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in agents" :key="a.key">
              <td>
                <button class="link-cell" type="button" @click="go(a.path)">{{ a.name }}</button>
              </td>
              <td><span class="tag tag--quiet">{{ a.stage }}</span></td>
              <td class="num">{{ a.nodes }}</td>
              <td>{{ a.desc }}</td>
              <td class="muted tiny">{{ a.tech }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="checkResult" class="panel">
      <header class="panel__head">
        <h2>自检结果</h2>
        <span class="tag" :class="checkResult.all_ok ? 'tag--low' : 'tag--high'">
          {{ checkResult.all_ok ? '全部通过' : '存在异常' }}
        </span>
      </header>
      <div class="panel__body panel__body--flush table-wrap">
        <table class="data">
          <thead>
            <tr>
              <th scope="col">智能体</th>
              <th scope="col">节点</th>
              <th scope="col">状态</th>
              <th scope="col">节点链路</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in checkRows" :key="row.agent">
              <td class="num">{{ row.agent }}</td>
              <td class="num">{{ row.nodes }}</td>
              <td>
                <span class="tag" :class="row.ok ? 'tag--low' : 'tag--high'">
                  {{ row.ok ? '正常' : '异常' }}
                </span>
              </td>
              <td class="muted tiny">{{ row.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { healthCheck } from '@/api/unified'
import { listTickets } from '@/api/aftersale'
import { listSubmissions } from '@/api/listing'
import { listPending } from '@/api/csqa'
import { listDrafts } from '@/api/campaign'

const router = useRouter()

const agents = [
  {
    key: 'supplier_audit', name: '供应商准入评估', stage: '准入', nodes: 8, path: '/supplier',
    desc: '解析营业执照、质检报告、报价单，按主体资质、生产许可、质检合规、供货能力、价格、售后六维打分并给准入结论。',
    tech: 'PDF 解析 · 六维并行评分 · 结论分级',
  },
  {
    key: 'listing_review', name: '商品上架合规审核', stage: '上架', nodes: 9, path: '/listing',
    desc: '三轨并行审核标题、详情页、参数与资质一致性，输出风险分与归因，人工复核后回写商品状态。',
    tech: '三轨并行 · 风险归因 · HitL 复核',
  },
  {
    key: 'campaign_copy', name: '营销文案生成', stage: '营销', nodes: 8, path: '/campaign',
    desc: '从商品档案与评论挖卖点，按渠道生成文案，前置合规校验与关键词覆盖，产出多版本供 AB 投放。',
    tech: '卖点挖掘 · 合规前置 · 多版本',
  },
  {
    key: 'cs_qa', name: '智能客服问答', stage: '售前', nodes: 10, path: '/cs',
    desc: '咨询分类后走 HyDE 或多路改写，商品库与政策库混合检索并精排，低置信转外部检索并沉淀到待补充队列。',
    tech: 'Hybrid 检索 · BGE-Reranker · SSE',
  },
  {
    key: 'aftersale_ticket', name: '售后工单处置', stage: '售后', nodes: 9, path: '/aftersale',
    desc: '工单分类、订单上下文、政策检索与风控评分，给出处置方案，赔付动作需人工审批后执行并留流水。',
    tech: '风控评分 · 政策引用 · HitL 审批',
  },
  {
    key: 'cs_training', name: '客服话术陪练', stage: '能力', nodes: 7, path: '/training',
    desc: 'AI 扮演买家，按接待、商品、异议、成交四阶段递进施压，逐轮双轨评估并生成能力报告。',
    tech: '状态机对话 · 双轨评估 · 能力报告',
  },
]

const stats = ref([
  { label: '待处理工单', value: '-', n: 0, limit: 20, href: '/aftersale' },
  { label: '待复核提交', value: '-', n: 0, limit: 20, href: '/listing' },
  { label: '待补充问题', value: '-', n: 0, limit: 50, href: '/cs' },
  { label: '文案草稿', value: '-', n: 0, limit: 20, href: '/campaign' },
])

const checking = ref(false)
const checkResult = ref<any>(null)

const checkRows = computed(() => {
  if (!checkResult.value) return []
  return Object.entries(checkResult.value.agents ?? {}).map(([agent, v]: [string, any]) => ({
    agent,
    nodes: v.nodes ?? '-',
    ok: v.ok,
    detail: v.ok ? (v.node_names ?? []).join(' → ') : v.error,
  }))
})

function pct(n: number, limit: number) {
  if (!limit) return '0%'
  return `${Math.min(100, Math.round((n / limit) * 100))}%`
}

function scaleTone(n: number, limit: number) {
  const r = limit ? n / limit : 0
  if (r >= 0.7) return 'scale--high'
  if (r >= 0.35) return 'scale--mid'
  return ''
}

function go(path: string) {
  router.push(path)
}

async function runCheck() {
  checking.value = true
  try {
    checkResult.value = await healthCheck()
  } catch {
    ElMessage.error('自检失败，请确认后端已启动')
  } finally {
    checking.value = false
  }
}

onMounted(async () => {
  const [tickets, submissions, pending, drafts] = await Promise.allSettled([
    listTickets('open'),
    listSubmissions(20),
    listPending('pending'),
    listDrafts(20),
  ])

  if (tickets.status === 'fulfilled') {
    stats.value[0].n = tickets.value.total
    stats.value[0].value = String(tickets.value.total)
  }
  if (submissions.status === 'fulfilled') {
    const need = submissions.value.items.filter((i: any) => i.status === 'pending_review').length
    stats.value[1].n = need
    stats.value[1].value = String(need)
  }
  if (pending.status === 'fulfilled') {
    stats.value[2].n = pending.value.total
    stats.value[2].value = String(pending.value.total)
  }
  if (drafts.status === 'fulfilled') {
    stats.value[3].n = drafts.value.total
    stats.value[3].value = String(drafts.value.total)
  }
})
</script>

<style scoped>
.plate--tap {
  cursor: pointer;
  transition: background-color var(--dur-micro) steps(1);
}

.plate--tap:hover {
  background: var(--color-paper);
}

.link-cell {
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  font-weight: 800;
  color: var(--color-ink);
  text-decoration: underline;
  text-underline-offset: 0.18em;
  text-decoration-thickness: 1px;
  cursor: pointer;
  white-space: nowrap;
  text-align: left;
}

.link-cell:hover {
  color: var(--color-accent);
}

table.data td:nth-child(4) {
  min-width: 26ch;
  line-height: 1.6;
}
</style>
