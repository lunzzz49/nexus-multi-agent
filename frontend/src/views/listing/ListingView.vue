<template>
  <div class="stack">
    <div class="head">
      <div class="head__text">
        <h1>上架合规审核</h1>
        <p>资料包按商品切分，标题、详情页、参数资质三轨并行审核，命中风险后转人工复核再发布。</p>
      </div>
      <div class="head__actions">
        <span class="tag tag--quiet">三轨并行</span>
        <span class="tag tag--quiet">人工复核</span>
      </div>
    </div>

    <section class="panel">
      <header class="panel__head">
        <h2>提交资料包</h2>
        <span class="tiny muted">每个商品以「商品N」开头，下列标题、详情、参数、资质四行</span>
      </header>
      <div class="panel__body">
        <div class="intake">
          <label class="file-field">
            <span class="tiny muted">资料包</span>
            <span class="file-field__box">
              <span class="file-field__label">{{ file ? file.name : '选择 Word 文件' }}</span>
              <input type="file" accept=".docx,.doc" @change="onFileChange" />
            </span>
          </label>

          <label class="select-field">
            <span class="tiny muted">类目</span>
            <select v-model="category">
              <option value="家居日用 > 灯具">灯具（家居日用）</option>
              <option value="家居日用 > 厨房电器">厨房电器（家居日用）</option>
              <option value="家居日用 > 水具">水具（家居日用）</option>
              <option value="家居日用 > 床品">床品（家居日用）</option>
            </select>
          </label>

          <button class="btn btn--primary intake__go" type="button" :disabled="uploading" @click="submit">
            {{ uploading ? '提交中' : '开始审核' }}
          </button>
        </div>

        <div v-if="polling" class="run-state">
          <div class="scale">
            <div class="scale__fill" :style="{ width: progress + '%' }" />
          </div>
          <p class="tiny muted">{{ pollingHint }}</p>
        </div>
      </div>
    </section>

    <section v-if="detail" class="panel">
      <header class="panel__head">
        <div class="row">
          <h2>审核结果</h2>
          <span class="tag" :class="statusTone(detail.status)">{{ statusLabel(detail.status) }}</span>
        </div>
        <span v-if="detail.risk_points_summary" class="tiny muted ellipsis">
          {{ detail.risk_points_summary }}
        </span>
      </header>

      <div class="panel__body panel__body--flush table-wrap">
        <table class="data">
          <thead>
            <tr>
              <th scope="col">轨道</th>
              <th scope="col">对应商品</th>
              <th scope="col">风险分</th>
              <th scope="col">AI 结论</th>
              <th scope="col">复核意见</th>
              <th scope="col">需复核</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in detail.reviews" :key="idx">
              <td>{{ trackLabel(row.check_type) }}</td>
              <td class="num">{{ row.rule_tag ?? '未标注' }}</td>
              <td>
                <div class="score">
                  <span class="score__num num">{{ row.final_score ?? row.ai_risk_score ?? '-' }}</span>
                  <div class="scale" :class="scoreTone(row.final_score ?? row.ai_risk_score ?? 0)">
                    <div
                      class="scale__fill"
                      :style="{ width: (row.final_score ?? row.ai_risk_score ?? 0) + '%' }"
                    />
                  </div>
                </div>
              </td>
              <td class="cell-text">{{ row.ai_feedback ?? '无结论' }}</td>
              <td class="cell-text muted">{{ row.reviewer_comment ?? '未复核' }}</td>
              <td>
                <span v-if="row.needs_review" class="tag tag--high">需复核</span>
                <span v-else class="muted">不需</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <footer v-if="detail.awaiting_human" class="review-bar">
        <span class="tiny">AI 审核完成，等待复核</span>
        <div class="row">
          <button class="btn btn--primary" type="button" :disabled="reviewing" @click="doReview('approve')">
            采纳并发布
          </button>
          <button class="btn" type="button" :disabled="reviewing" @click="doReview('modify')">
            整改后可上架
          </button>
          <button class="btn" type="button" :disabled="reviewing" @click="doReview('reject')">
            驳回
          </button>
        </div>
      </footer>

      <div v-if="reviewResult" class="notice notice--warn">
        <span>{{ reviewResult }}</span>
      </div>
    </section>

    <section class="panel">
      <header class="panel__head">
        <h2>历史提交</h2>
        <button class="btn" type="button" @click="loadHistory">刷新</button>
      </header>
      <div class="panel__body panel__body--flush table-wrap">
        <table v-if="history.length" class="data">
          <thead>
            <tr>
              <th scope="col">提交单</th>
              <th scope="col">状态</th>
              <th scope="col">风险摘要</th>
              <th scope="col">提交时间</th>
              <th scope="col"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in history" :key="row.submission_id">
              <td class="num">{{ shortId(row.submission_id) }}</td>
              <td><span class="tag" :class="statusTone(row.status)">{{ statusLabel(row.status) }}</span></td>
              <td class="cell-text muted">{{ row.risk_points_summary ?? '—' }}</td>
              <td class="num">{{ fmt(row.submitted_at) }}</td>
              <td>
                <button class="link-cell" type="button" @click="loadDetail(row.submission_id)">查看</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty-line">还没有提交过资料包</p>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getSubmission,
  listSubmissions,
  reviewSubmission,
  uploadListing,
  type ListingSubmission,
} from '@/api/listing'

const file = ref<File | null>(null)
const category = ref('家居日用 > 灯具')
const uploading = ref(false)
const polling = ref(false)
const progress = ref(0)
const pollingHint = ref('')
const detail = ref<ListingSubmission | null>(null)
const history = ref<any[]>([])
const reviewing = ref(false)
const reviewResult = ref('')

function onFileChange(e: Event) {
  const target = e.target as HTMLInputElement
  file.value = target.files?.[0] ?? null
}

function shortId(id: string) {
  return id ? id.slice(0, 8) : '—'
}

function fmt(v?: string | null) {
  return v ? v.slice(0, 16).replace('T', ' ') : '—'
}

function statusLabel(s: string) {
  return (
    {
      submitted: '已提交',
      ai_processing: 'AI 审核中',
      pending_review: '待人工复核',
      reviewed: '已复核',
      published: '已发布',
    } as Record<string, string>
  )[s] ?? s
}

function statusTone(s: string) {
  return (
    {
      ai_processing: 'tag--mid',
      pending_review: 'tag--mid',
      published: 'tag--low',
      reviewed: 'tag--low',
    } as Record<string, string>
  )[s] ?? 'tag--quiet'
}

function trackLabel(t: string) {
  return ({ title: '标题轨', detail: '详情页轨', attribute: '参数资质轨' } as Record<string, string>)[t] ?? t
}

function scoreTone(v: number) {
  if (v >= 60) return 'scale--high'
  if (v >= 30) return 'scale--mid'
  return 'scale--low'
}

async function submit() {
  if (!file.value) {
    ElMessage.warning('请先选择资料包')
    return
  }
  uploading.value = true
  reviewResult.value = ''
  try {
    const res = await uploadListing(file.value, category.value)
    ElMessage.success('已提交，开始审核')
    await poll(res.submission_id)
  } catch {
    ElMessage.error('上传失败')
  } finally {
    uploading.value = false
  }
}

async function poll(submissionId: string) {
  polling.value = true
  progress.value = 10
  pollingHint.value = '解析资料包'

  for (let i = 0; i < 60; i++) {
    await new Promise(r => setTimeout(r, 2000))
    try {
      const d = await getSubmission(submissionId)
      detail.value = d
      progress.value = Math.min(95, progress.value + 12)

      if (d.status === 'pending_review') {
        pollingHint.value = 'AI 审核完成，等待人工复核'
        progress.value = 100
        polling.value = false
        loadHistory()
        return
      }
      if (d.status === 'published' || d.status === 'reviewed') {
        pollingHint.value = '审核已完成'
        progress.value = 100
        polling.value = false
        loadHistory()
        return
      }
      pollingHint.value = d.status === 'ai_processing' ? '三轨并行审核中' : '处理中'
    } catch {
      /* 继续轮询 */
    }
  }

  polling.value = false
  pollingHint.value = '耗时较长，可稍后在历史提交里查看'
}

async function loadDetail(id: string) {
  detail.value = await getSubmission(id)
  reviewResult.value = ''
}

async function doReview(action: 'approve' | 'modify' | 'reject') {
  if (!detail.value) return
  reviewing.value = true
  try {
    const res = await reviewSubmission(detail.value.submission_id, { action })
    reviewResult.value = res.content || '复核已提交'
    await loadDetail(detail.value.submission_id)
    await loadHistory()
  } catch {
    ElMessage.error('复核失败')
  } finally {
    reviewing.value = false
  }
}

async function loadHistory() {
  try {
    const data = await listSubmissions(10)
    history.value = data.items
  } catch {
    /* 忽略 */
  }
}

onMounted(loadHistory)
</script>

<style scoped>
.intake {
  display: flex;
  align-items: flex-end;
  gap: var(--space-sm);
  flex-wrap: wrap;
}

.file-field,
.select-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}

.file-field__box {
  display: inline-flex;
  align-items: center;
  min-height: var(--control-h);
  padding: 0 var(--space-md);
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  font-size: var(--text-sm);
  font-weight: 500;
  cursor: pointer;
  max-width: 260px;
}

.file-field__box:hover {
  background: var(--color-paper);
}

.file-field__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-field input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.select-field select {
  min-height: var(--control-h);
  min-width: 190px;
  padding: 0 var(--space-xs);
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
}

.intake__go {
  align-self: flex-end;
}

.run-state {
  margin-top: var(--space-md);
  display: flex;
  flex-direction: column;
  gap: var(--space-2xs);
}

.score {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  min-width: 132px;
}

.score__num {
  width: 26px;
  font-weight: 800;
  text-align: right;
}

.score .scale {
  flex: 1;
}

.cell-text {
  max-width: 34ch;
  font-size: var(--text-xs);
  line-height: 1.6;
}

.ellipsis {
  max-width: 46ch;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.review-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-md);
  padding: var(--space-sm) var(--space-md);
  border-top: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper);
}

.notice {
  margin: var(--space-md);
}

.empty-line {
  padding: var(--space-lg) var(--space-md);
  color: var(--color-muted);
  font-size: var(--text-sm);
}

.link-cell {
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  font-weight: 500;
  color: var(--color-accent);
  text-decoration: underline;
  text-underline-offset: 0.18em;
  cursor: pointer;
}
</style>
