<template>
  <div class="stack">
    <div class="head">
      <div class="head__text">
        <h1>营销文案</h1>
        <p>从商品档案与评论提炼卖点，按渠道生成文案，生成阶段就做违禁词与关键词校验，产出多版本供 AB 投放。</p>
      </div>
      <div class="head__actions">
        <span class="tag tag--quiet">合规前置</span>
      </div>
    </div>

    <section class="panel">
      <header class="panel__head">
        <h2>生成配置</h2>
      </header>
      <div class="panel__body">
        <div class="config-grid">
          <label class="field">
            <span class="tiny muted">商品</span>
            <select v-model="productId">
              <option v-for="p in products" :key="p.product_id" :value="p.product_id">
                {{ p.sku_code }} · {{ p.title }}
              </option>
            </select>
          </label>

          <div class="field">
            <span class="tiny muted">渠道</span>
            <div class="segmented">
              <button
                v-for="c in channels"
                :key="c.value"
                type="button"
                class="segmented__cell"
                :class="{ 'is-on': channel === c.value }"
                @click="channel = c.value"
              >
                {{ c.label }}
              </button>
            </div>
          </div>
        </div>

        <div class="config-row">
          <label class="field config-row__grow">
            <span class="tiny muted">人群提示</span>
            <input v-model="audienceHint" type="text" placeholder="例：25-35 岁通勤上班族，注重保温与颜值" />
          </label>

          <button class="btn btn--primary" type="button" :disabled="generating" @click="generate">
            {{ generating ? '生成中' : '生成文案' }}
          </button>
        </div>

        <div v-if="generating" class="run-state">
          <div class="scale">
            <div class="scale__fill" :style="{ width: progress + '%' }" />
          </div>
          <p class="tiny muted">{{ generatingHint }}</p>
        </div>
      </div>
    </section>

    <section v-if="reviewPayload" class="panel">
      <header class="panel__head">
        <div class="row">
          <h2>待确认文案</h2>
          <span class="tag tag--mid">运营确认后落库</span>
        </div>
        <span class="tiny muted">{{ variants.length }} 个版本</span>
      </header>

      <div v-if="hitList.length" class="notice notice--warn confirm-notice">
        <div>
          <p class="strong">合规命中 {{ hitList.length }} 处，建议先改再发</p>
          <ul class="hit-list">
            <li v-for="(h, i) in hitList" :key="i">
              {{ h.position }}“{{ h.word }}”（{{ h.type }}）→ {{ h.suggestion }}
            </li>
          </ul>
        </div>
      </div>

      <div class="panel__body">
        <div class="variant-grid">
          <article
            v-for="(v, i) in variants"
            :key="i"
            class="variant"
            :class="{ 'is-chosen': selected === i }"
            role="button"
            tabindex="0"
            @click="selected = i"
            @keydown.enter="selected = i"
          >
            <header class="variant__head">
              <span class="variant__name">{{ v.name }}</span>
              <span v-if="selected === i" class="tag tag--live">已选</span>
            </header>
            <p class="variant__title">{{ v.title }}</p>
            <p class="variant__body">{{ v.body }}</p>
            <p class="variant__cta">行动号召：{{ v.cta }}</p>
            <p v-if="v.predicted_ctr" class="variant__ctr">{{ v.predicted_ctr }}</p>
            <p v-if="v.compliance_hits?.length" class="variant__warn">
              命中 {{ v.compliance_hits.length }} 处违禁词
            </p>
          </article>
        </div>

        <div v-if="seoKeywords.length" class="seo-row">
          <span class="tiny muted">建议覆盖关键词</span>
          <span v-for="k in seoKeywords" :key="k" class="tag tag--quiet">{{ k }}</span>
        </div>

        <div class="confirm-bar">
          <input v-model="edits" type="text" placeholder="修改意见（可选）" />
          <button class="btn btn--primary" type="button" :disabled="confirming" @click="confirm('approve')">
            通过并保存
          </button>
          <button class="btn" type="button" :disabled="confirming" @click="confirm('modify')">
            修改后再审
          </button>
          <button class="btn" type="button" :disabled="confirming" @click="confirm('reject')">
            重写
          </button>
        </div>
      </div>
    </section>

    <section v-if="savedContent" class="panel">
      <header class="panel__head">
        <h2>已保存</h2>
      </header>
      <div class="panel__body">
        <pre class="saved">{{ savedContent }}</pre>
      </div>
    </section>

    <section class="panel">
      <header class="panel__head">
        <h2>草稿历史</h2>
        <button class="btn" type="button" @click="loadHistory">刷新</button>
      </header>
      <div class="panel__body panel__body--flush table-wrap">
        <table v-if="history.length" class="data">
          <thead>
            <tr>
              <th scope="col">渠道</th>
              <th scope="col">人群</th>
              <th scope="col">状态</th>
              <th scope="col">时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in history" :key="row.draft_id">
              <td>{{ channelLabel(row.channel) }}</td>
              <td class="muted">{{ row.audience || '—' }}</td>
              <td><span class="tag" :class="draftTone(row.status)">{{ draftLabel(row.status) }}</span></td>
              <td class="num">{{ row.created_at?.slice(0, 16).replace('T', ' ') ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty-line">还没有生成过文案</p>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import client from '@/api/client'
import { generateCopy, listDrafts, reviewDraft, type CampaignVariant } from '@/api/campaign'

const channels = [
  { label: '标题', value: 'title' },
  { label: '详情页', value: 'detail_page' },
  { label: '短视频', value: 'short_video' },
  { label: '直播', value: 'live_script' },
  { label: '短信', value: 'sms' },
]

const products = ref<any[]>([])
const productId = ref('')
const channel = ref('detail_page')
const audienceHint = ref('')
const generating = ref(false)
const progress = ref(0)
const generatingHint = ref('')

const reviewPayload = ref<any>(null)
const variants = ref<CampaignVariant[]>([])
const hitList = ref<any[]>([])
const seoKeywords = ref<string[]>([])
const selected = ref(0)
const edits = ref('')
const confirming = ref(false)
const savedContent = ref('')
const history = ref<any[]>([])
const draftSessionId = ref('')

const channelLabel = (c: string) =>
  ({ title: '标题', detail_page: '详情页', short_video: '短视频', live_script: '直播', sms: '短信', feed: '信息流' } as Record<string, string>)[c] ?? c

const draftLabel = (s: string) =>
  ({ draft: '草稿', pending_review: '待确认', approved: '已通过', published: '已发布', rejected: '已驳回' } as Record<string, string>)[s] ?? s

const draftTone = (s: string) =>
  ({ approved: 'tag--low', published: 'tag--low', pending_review: 'tag--mid', rejected: 'tag--high' } as Record<string, string>)[s] ?? 'tag--quiet'

async function loadProducts() {
  try {
    const res = await client.get('/campaign/catalog/products')
    products.value = res.data.items
    if (!productId.value && products.value.length) productId.value = products.value[0].product_id
  } catch {
    /* 忽略 */
  }
}

async function loadHistory() {
  try {
    const data = await listDrafts(10)
    history.value = data.items
  } catch {
    /* 忽略 */
  }
}

async function generate() {
  if (!productId.value) {
    ElMessage.warning('请先选择商品')
    return
  }
  generating.value = true
  progress.value = 10
  generatingHint.value = '读取商品档案与人群画像'
  reviewPayload.value = null
  savedContent.value = ''

  const timer = setInterval(() => {
    if (progress.value < 90) {
      progress.value += 6
      if (progress.value > 30) generatingHint.value = '提炼卖点并生成文案'
      if (progress.value > 60) generatingHint.value = '合规校验与多版本生成'
    }
  }, 900)

  try {
    const data = await generateCopy(productId.value, channel.value, audienceHint.value || undefined)
    draftSessionId.value = data.session_id
    const structured = data.structured?.interrupt ?? null

    variants.value = structured?.variants ?? []
    hitList.value = structured?.compliance_hits ?? []
    seoKeywords.value = structured?.seo_keywords ?? []
    selected.value = 0
    reviewPayload.value = structured
    progress.value = 100
  } catch {
    ElMessage.error('生成失败')
  } finally {
    clearInterval(timer)
    generating.value = false
  }
}

async function confirm(action: 'approve' | 'modify' | 'reject') {
  if (!draftSessionId.value) return
  confirming.value = true
  try {
    const res = await reviewDraft(draftSessionId.value, {
      action,
      variant: selected.value,
      edits: edits.value,
    })
    savedContent.value = res.content || '已提交'
    reviewPayload.value = null
    edits.value = ''
    await loadHistory()
    ElMessage.success('已提交确认')
  } catch {
    ElMessage.error('确认失败')
  } finally {
    confirming.value = false
  }
}

onMounted(() => {
  loadProducts()
  loadHistory()
})
</script>

<style scoped>
.config-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: var(--space-md);
  align-items: end;
}

.config-row {
  display: flex;
  align-items: flex-end;
  gap: var(--space-sm);
  margin-top: var(--space-sm);
}

.config-row__grow {
  flex: 1;
  min-width: 0;
}

.field {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}

.field select,
.field input {
  min-height: var(--control-h);
  padding: 0 var(--space-xs);
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
}

.segmented {
  display: flex;
  flex-wrap: wrap;
}

.segmented__cell {
  border: var(--rule-bar) solid var(--color-ink);
  border-right-width: 0;
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-xs);
  font-weight: 500;
  padding: 0 var(--space-sm);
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

.run-state {
  margin-top: var(--space-md);
  display: flex;
  flex-direction: column;
  gap: var(--space-2xs);
}

.confirm-notice {
  margin: var(--space-md) var(--space-md) 0;
}

.hit-list {
  margin: var(--space-2xs) 0 0;
  padding-left: var(--space-md);
  font-size: var(--text-xs);
  line-height: 1.7;
}

.variant-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-md);
}

.variant {
  border: var(--rule-bar) solid var(--color-rule);
  padding: var(--space-md);
  cursor: pointer;
  background: var(--color-paper-3);
  transition: border-color var(--dur-micro) steps(1);
}

.variant:hover {
  border-color: var(--color-ink);
}

.variant.is-chosen {
  border-color: var(--color-accent);
  box-shadow: inset 0 0 0 1px var(--color-accent);
}

.variant__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--space-xs);
}

.variant__name {
  font-size: var(--text-xs);
  font-weight: 500;
  color: var(--color-accent);
}

.variant__title {
  font-size: var(--text-sm);
  font-weight: 800;
  line-height: 1.45;
  margin-bottom: var(--space-xs);
}

.variant__body {
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--color-ink-2);
  white-space: pre-wrap;
  max-height: 190px;
  overflow-y: auto;
}

.variant__cta,
.variant__ctr {
  margin-top: var(--space-xs);
  font-size: var(--text-xs);
  color: var(--color-muted);
}

.variant__ctr {
  color: var(--color-accent);
}

.variant__warn {
  margin-top: var(--space-2xs);
  font-size: var(--text-xs);
  color: var(--color-risk-high);
}

.seo-row {
  display: flex;
  align-items: center;
  gap: var(--space-2xs);
  flex-wrap: wrap;
  margin-top: var(--space-md);
}

.confirm-bar {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  margin-top: var(--space-md);
  padding-top: var(--space-md);
  border-top: var(--rule-hair) solid var(--color-rule);
  flex-wrap: wrap;
}

.confirm-bar input {
  flex: 1;
  min-width: 200px;
  min-height: var(--control-h);
  padding: 0 var(--space-xs);
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  font-family: var(--font-body);
  font-size: var(--text-sm);
}

.saved {
  margin: 0;
  font-family: var(--font-body);
  font-size: var(--text-sm);
  line-height: 1.75;
  white-space: pre-wrap;
}

.empty-line {
  padding: var(--space-md);
  color: var(--color-muted);
  font-size: var(--text-sm);
}

@media (max-width: 78rem) {
  .config-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .variant-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
