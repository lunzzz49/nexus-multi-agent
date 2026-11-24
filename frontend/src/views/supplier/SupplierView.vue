<template>
  <div class="stack">
    <div class="head">
      <div class="head__text">
        <h1>供应商准入评估</h1>
        <p>营业执照、生产许可、质检报告、报价一次提交，六维并行评分后给出通过、条件通过或拒绝。</p>
      </div>
      <div class="head__actions">
        <span class="tag tag--quiet">六维评分</span>
      </div>
    </div>

    <section class="panel">
      <header class="panel__head">
        <h2>提交资质材料</h2>
        <span class="tiny muted">支持 PDF，扫描件需可选中文字</span>
      </header>
      <div class="panel__body">
        <div class="intake">
          <label class="file-field">
            <span class="tiny muted">资质材料</span>
            <span class="file-field__box">
              <span class="file-field__label">{{ file ? file.name : '选择资质 PDF' }}</span>
              <input type="file" accept=".pdf" @change="onFileChange" />
            </span>
          </label>

          <label class="text-field">
            <span class="tiny muted">供应商名称（可选）</span>
            <input v-model="supplierName" type="text" placeholder="例：宁波云栖家居用品有限公司" />
          </label>

          <button class="btn btn--primary" type="button" :disabled="uploading" @click="submit">
            {{ uploading ? '提交中' : '开始评估' }}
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

    <section v-if="result" class="panel">
      <header class="panel__head">
        <div class="row">
          <h2>{{ result.supplier_name || '供应商' }} 评估报告</h2>
          <span class="tag" :class="verdictTone(result.summary?.verdict)">
            {{ verdictLabel(result.summary?.verdict) }}
          </span>
        </div>
        <span class="tiny muted">加权 {{ result.summary?.weighted_score ?? '—' }} / 100</span>
      </header>

      <div class="panel__body">
        <p v-if="result.summary?.headline" class="verdict-line">{{ result.summary.headline }}</p>

        <div class="grid-2 report-grid">
          <div>
            <h3 class="sub-head">六维得分</h3>
            <table class="data dim-table">
              <thead>
                <tr>
                  <th scope="col">维度</th>
                  <th scope="col">权重</th>
                  <th scope="col">得分</th>
                  <th scope="col">分布</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in result.scores || []" :key="s.key">
                  <td>{{ s.name }}</td>
                  <td class="num muted">{{ s.weight }}</td>
                  <td class="num strong">{{ s.score }}</td>
                  <td>
                    <div class="scale" :class="scoreTone(s.score)">
                      <div class="scale__fill" :style="{ width: s.score + '%' }" />
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-for="s in result.scores || []" :key="'r-' + s.key" class="dim-reason">
              <span class="dim-reason__name">{{ s.name }}</span>{{ s.reason }}
            </p>
          </div>

          <div>
            <h3 class="sub-head">问题清单</h3>
            <p v-if="!result.issues?.length" class="empty-line">未发现问题</p>
            <article v-for="(i, idx) in result.issues || []" :key="idx" class="issue">
              <div class="row">
                <span class="tag" :class="levelTone(i.level)">{{ levelLabel(i.level) }}</span>
                <span class="tiny muted">{{ i.dimension }}</span>
              </div>
              <p class="issue__text">{{ i.issue }}</p>
              <p class="issue__fix">整改：{{ i.fix }}</p>
            </article>

            <template v-if="result.summary?.next_action">
              <h3 class="sub-head">下一步</h3>
              <p class="next-action">{{ result.summary.next_action }}</p>
            </template>
          </div>
        </div>
      </div>
    </section>

    <section class="panel">
      <header class="panel__head">
        <h2>历史评估</h2>
        <button class="btn" type="button" @click="loadHistory">刷新</button>
      </header>
      <div class="panel__body panel__body--flush table-wrap">
        <table v-if="history.length" class="data">
          <thead>
            <tr>
              <th scope="col">供应商</th>
              <th scope="col">状态</th>
              <th scope="col">结论</th>
              <th scope="col">加权分</th>
              <th scope="col">时间</th>
              <th scope="col"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in history" :key="row.assessment_id">
              <td>{{ row.supplier_name || '未识别' }}</td>
              <td class="muted">{{ row.status }}</td>
              <td>
                <span class="tag" :class="verdictTone(row.verdict)">{{ verdictLabel(row.verdict) }}</span>
              </td>
              <td class="num strong">{{ row.weighted_score ?? '—' }}</td>
              <td class="num">{{ row.created_at?.slice(0, 16).replace('T', ' ') ?? '—' }}</td>
              <td>
                <button class="link-cell" type="button" @click="loadDetail(row.assessment_id)">查看</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty-line">还没有评估记录</p>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getAssessment,
  listAssessments,
  uploadSupplier,
  type SupplierAssessment,
} from '@/api/supplier'

const file = ref<File | null>(null)
const supplierName = ref('')
const uploading = ref(false)
const polling = ref(false)
const progress = ref(0)
const pollingHint = ref('')
const result = ref<SupplierAssessment | null>(null)
const history = ref<any[]>([])

function onFileChange(e: Event) {
  const target = e.target as HTMLInputElement
  file.value = target.files?.[0] ?? null
}

function verdictLabel(v?: string) {
  return ({ pass: '通过', conditional: '条件通过', reject: '拒绝' } as Record<string, string>)[v ?? ''] ?? '待评估'
}

function verdictTone(v?: string) {
  return (
    { pass: 'tag--low', conditional: 'tag--mid', reject: 'tag--high' } as Record<string, string>
  )[v ?? ''] ?? 'tag--quiet'
}

function levelLabel(l: string) {
  return ({ blocker: '阻断', major: '重要', minor: '次要' } as Record<string, string>)[l] ?? l
}

function levelTone(l: string) {
  return ({ blocker: 'tag--high', major: 'tag--mid', minor: 'tag--quiet' } as Record<string, string>)[l] ?? 'tag--quiet'
}

function scoreTone(v: number) {
  if (v >= 75) return 'scale--low'
  if (v >= 60) return 'scale--mid'
  return 'scale--high'
}

async function submit() {
  if (!file.value) {
    ElMessage.warning('请先选择 PDF 材料')
    return
  }
  uploading.value = true
  try {
    const res = await uploadSupplier(file.value, supplierName.value || undefined)
    ElMessage.success('已提交，开始评估')
    await poll(res.assessment_id)
  } catch {
    ElMessage.error('上传失败')
  } finally {
    uploading.value = false
  }
}

async function poll(assessmentId: string) {
  polling.value = true
  progress.value = 10
  pollingHint.value = '抽取 PDF 文本'

  for (let i = 0; i < 60; i++) {
    await new Promise(r => setTimeout(r, 2000))
    try {
      const d = await getAssessment(assessmentId)
      progress.value = Math.min(95, progress.value + 12)
      if (d.status === 'done') {
        result.value = d
        progress.value = 100
        polling.value = false
        loadHistory()
        return
      }
      if (d.status === 'failed') {
        polling.value = false
        pollingHint.value = d.error_msg ?? '评估失败'
        return
      }
      pollingHint.value = '六维评分中'
    } catch {
      /* 继续轮询 */
    }
  }
  polling.value = false
  pollingHint.value = '耗时较长，可稍后在历史评估里查看'
}

async function loadDetail(id: string) {
  result.value = await getAssessment(id)
}

async function loadHistory() {
  try {
    const data = await listAssessments(10)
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

.file-field {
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

.text-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}

.text-field input {
  min-height: var(--control-h);
  min-width: 280px;
  padding: 0 var(--space-xs);
  border: var(--rule-bar) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
}

.run-state {
  margin-top: var(--space-md);
  display: flex;
  flex-direction: column;
  gap: var(--space-2xs);
}

.verdict-line {
  font-size: var(--text-md);
  font-weight: 500;
  padding-bottom: var(--space-md);
  border-bottom: var(--rule-hair) solid var(--color-rule);
  margin-bottom: var(--space-md);
}

.panel__head h2 {
  overflow-wrap: break-word;
  min-width: 0;
}

.report-grid {
  align-items: start;
}

.sub-head {
  font-size: var(--text-sm);
  font-weight: 800;
  margin-bottom: var(--space-xs);
  letter-spacing: 0;
  max-width: none;
}

.dim-table td {
  font-size: var(--text-xs);
}

.dim-table .scale {
  min-width: 96px;
}

.dim-reason {
  font-size: var(--text-xs);
  color: var(--color-muted);
  line-height: 1.65;
  margin-top: var(--space-xs);
}

.dim-reason__name {
  color: var(--color-ink-2);
  font-weight: 500;
  margin-right: var(--space-2xs);
}

.issue {
  border-top: var(--rule-hair) solid var(--color-rule);
  padding-top: var(--space-sm);
  margin-top: var(--space-sm);
}

.issue__text {
  margin-top: var(--space-2xs);
  font-size: var(--text-sm);
  line-height: 1.6;
}

.issue__fix {
  margin-top: var(--space-2xs);
  font-size: var(--text-xs);
  color: var(--color-accent);
}

.next-action {
  font-size: var(--text-sm);
  line-height: 1.65;
  color: var(--color-ink-2);
}

.empty-line {
  padding: var(--space-md) 0;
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
