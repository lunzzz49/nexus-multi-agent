<template>
  <div class="stack">
    <div class="head">
      <div class="head__text">
        <h1>售后工单</h1>
        <p>工单分类后拉订单上下文与售后政策，规则与模型双路风控评分，赔付动作必须人工审批后执行。</p>
      </div>
      <div class="head__actions">
        <span class="tag tag--quiet">风控双闸</span>
      </div>
    </div>

    <div class="after-grid">
      <section class="panel">
        <header class="panel__head">
          <h2>工单队列</h2>
          <div class="row">
            <select v-model="statusFilter" class="mini-select" @change="loadTickets">
              <option value="">全部</option>
              <option value="open">待处理</option>
              <option value="pending_approval">待审批</option>
              <option value="closed">已关闭</option>
            </select>
            <button class="btn" type="button" @click="loadTickets">刷新</button>
          </div>
        </header>

        <div class="panel__body panel__body--flush table-wrap">
          <table v-if="tickets.length" class="data">
            <thead>
              <tr>
                <th scope="col">订单</th>
                <th scope="col">类型</th>
                <th scope="col">紧急</th>
                <th scope="col">风控</th>
                <th scope="col">状态</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="t in tickets"
                :key="t.ticket_id"
                class="row-tap"
                :class="{ 'is-current': current?.ticket_id === t.ticket_id }"
                @click="openTicket(t.ticket_id)"
              >
                <td>
                  <span class="num">{{ t.order_no }}</span>
                  <span class="order-time num">{{ t.created_at?.slice(5, 16).replace('T', ' ') ?? '' }}</span>
                </td>
                <td class="nowrap">{{ typeLabel(t.ticket_type) }}</td>
                <td><span class="tag" :class="urgencyTone(t.urgency)">{{ urgencyLabel(t.urgency) }}</span></td>
                <td>
                  <div class="score">
                    <span class="num score__num">{{ t.risk_score ?? '—' }}</span>
                    <div class="scale" :class="riskTone(t.risk_score ?? 0)">
                      <div class="scale__fill" :style="{ width: (t.risk_score ?? 0) + '%' }" />
                    </div>
                  </div>
                </td>
                <td><span class="tag" :class="statusTone(t.status)">{{ statusLabel(t.status) }}</span></td>
              </tr>
            </tbody>
          </table>
          <p v-else class="empty-line">队列里没有工单</p>
        </div>
      </section>

      <div class="stack">
        <section class="panel">
          <header class="panel__head">
            <h2>提交新工单</h2>
          </header>
          <div class="panel__body form-body">
            <label class="field">
              <span class="tiny muted">订单号</span>
              <input v-model="form.orderNo" type="text" placeholder="YQ20261101001" />
            </label>
            <label class="field">
              <span class="tiny muted">买家诉求</span>
              <textarea
                v-model="form.text"
                rows="3"
                placeholder="例：杯子收到有划痕，我要退货并补偿运费"
              />
            </label>
            <button class="btn btn--primary" type="button" :disabled="submitting" @click="submit">
              {{ submitting ? '分析中' : '分析并给方案' }}
            </button>

            <div
              v-if="submitResult"
              class="notice"
              :class="submitResult.awaiting_human ? 'notice--warn' : ''"
            >
              <div>
                <p class="strong">
                  {{ submitResult.awaiting_human ? '已生成方案，等待人工审批' : '工单已处理' }}
                </p>
                <p class="notice__text">{{ submitResult.content }}</p>
              </div>
            </div>
          </div>
        </section>

        <section v-if="current" class="panel">
          <header class="panel__head">
            <h2>{{ current.order_no }}</h2>
            <span class="tag" :class="statusTone(current.status)">{{ statusLabel(current.status) }}</span>
          </header>
          <div class="panel__body">
            <dl class="facts">
              <div><dt>类型</dt><dd>{{ typeLabel(current.ticket_type) }}</dd></div>
              <div><dt>紧急度</dt><dd>{{ urgencyLabel(current.urgency) }}</dd></div>
              <div><dt>风控分</dt><dd class="num strong">{{ current.risk_score ?? '—' }}</dd></div>
              <div><dt>处置方案</dt><dd>{{ resolutionLabel(current.resolution) }}</dd></div>
            </dl>

            <div v-if="current.risk_reasons?.length" class="reason-row">
              <span class="tiny muted">风控命中</span>
              <span v-for="r in current.risk_reasons" :key="r" class="tag tag--high">{{ r }}</span>
            </div>

            <p v-if="current.resolution_note" class="note-line">{{ current.resolution_note }}</p>

            <div v-if="current.status === 'pending_approval'" class="approve-bar">
              <input v-model="approveNote" type="text" placeholder="审批意见（可选）" />
              <button class="btn btn--primary" type="button" :disabled="approving" @click="doApprove('approve')">
                通过并执行
              </button>
              <button class="btn" type="button" :disabled="approving" @click="doApprove('escalate')">
                升级主管
              </button>
            </div>

            <h3 class="sub-head">动作流水</h3>
            <ol class="ledger">
              <li v-for="(a, i) in current.actions || []" :key="i" class="ledger__row">
                <span class="ledger__time num">{{ a.created_at?.slice(5, 19).replace('T', ' ') }}</span>
                <span class="ledger__type">{{ a.action_type }}</span>
                <span class="tag tag--quiet">{{ a.executed_by === 'ai' ? 'AI' : '人工' }}</span>
                <span v-if="a.payload?.approval_note" class="ledger__note">{{ a.payload.approval_note }}</span>
              </li>
              <li v-if="!current.actions?.length" class="ledger__empty">暂无动作记录</li>
            </ol>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { approveTicket, getTicket, listTickets, submitTicket, type TicketItem } from '@/api/aftersale'

const tickets = ref<TicketItem[]>([])
const statusFilter = ref('')
const form = reactive({ orderNo: 'YQ20261101001', text: '' })
const submitting = ref(false)
const submitResult = ref<any>(null)
const current = ref<any>(null)
const approveNote = ref('')
const approving = ref(false)

function typeLabel(t?: string | null) {
  return (
    {
      refund_only: '仅退款',
      return_refund: '退货退款',
      exchange: '换货',
      logistics: '物流异常',
      quality: '质量问题',
      other: '其他',
    } as Record<string, string>
  )[t ?? ''] ?? '—'
}

function urgencyLabel(u?: string | null) {
  return ({ low: '低', normal: '普通', high: '高', critical: '紧急' } as Record<string, string>)[u ?? ''] ?? '—'
}

function urgencyTone(u?: string | null) {
  return (
    { critical: 'tag--high', high: 'tag--mid', normal: 'tag--quiet', low: 'tag--quiet' } as Record<string, string>
  )[u ?? ''] ?? 'tag--quiet'
}

function statusLabel(s: string) {
  return (
    {
      open: '待处理',
      analyzing: '分析中',
      pending_approval: '待审批',
      executing: '执行中',
      resolved: '已解决',
      escalated: '已升级',
      closed: '已关闭',
    } as Record<string, string>
  )[s] ?? s
}

function statusTone(s: string) {
  return (
    {
      open: 'tag--mid',
      pending_approval: 'tag--mid',
      resolved: 'tag--low',
      closed: 'tag--low',
      escalated: 'tag--high',
    } as Record<string, string>
  )[s] ?? 'tag--quiet'
}

function resolutionLabel(r?: string | null) {
  return (
    {
      refund_only: '仅退款',
      return_refund: '退货退款',
      exchange: '换货',
      reship: '补发',
      coupon: '补偿券',
      reject: '不予受理，已说明依据',
    } as Record<string, string>
  )[r ?? ''] ?? '—'
}

function riskTone(v: number) {
  if (v >= 60) return 'scale--high'
  if (v >= 30) return 'scale--mid'
  return 'scale--low'
}

async function loadTickets() {
  try {
    const data = await listTickets(statusFilter.value || undefined, 30)
    tickets.value = data.items
  } catch {
    /* 忽略 */
  }
}

async function openTicket(id: string) {
  try {
    current.value = await getTicket(id)
    submitResult.value = null
  } catch {
    ElMessage.error('加载工单失败')
  }
}

async function submit() {
  if (!form.orderNo || !form.text) {
    ElMessage.warning('订单号与诉求都要填')
    return
  }
  submitting.value = true
  try {
    const res = await submitTicket(form.orderNo, form.text)
    submitResult.value = res
    await loadTickets()
    await openTicket(res.ticket_id)
    form.text = ''
  } catch {
    ElMessage.error('工单处理失败')
  } finally {
    submitting.value = false
  }
}

async function doApprove(action: 'approve' | 'escalate') {
  if (!current.value) return
  approving.value = true
  try {
    const res = await approveTicket(current.value.ticket_id, { action, note: approveNote.value })
    ElMessage.success(res.content || '已处理')
    approveNote.value = ''
    await openTicket(current.value.ticket_id)
    await loadTickets()
  } catch {
    ElMessage.error('审批失败')
  } finally {
    approving.value = false
  }
}

onMounted(loadTickets)
</script>

<style scoped>
.after-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
  gap: var(--space-md);
  align-items: start;
}

.row-tap {
  cursor: pointer;
}

.row-tap.is-current {
  background: var(--color-accent-wash);
}

.mini-select {
  min-height: 30px;
  padding: 0 var(--space-2xs);
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  font-family: var(--font-body);
  font-size: var(--text-xs);
}

.score {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  min-width: 132px;
}

.score__num {
  width: 22px;
  text-align: right;
}

.score .scale {
  flex: 1;
  min-width: 76px;
}

.after-grid table.data td:nth-child(2),
.after-grid table.data td:nth-child(3) {
  white-space: nowrap;
}

.after-grid table.data th,
.after-grid table.data td {
  padding-inline: var(--space-xs);
}

.order-time {
  display: block;
  margin-top: 2px;
  font-size: var(--text-xs);
  color: var(--color-muted);
}

.nowrap {
  white-space: nowrap;
}

.form-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-sm);
}

.field {
  display: flex;
  flex-direction: column;
  gap: var(--space-3xs);
}

.field input,
.field textarea,
.approve-bar input {
  border: var(--rule-hair) solid var(--color-ink);
  background: var(--color-paper-3);
  color: var(--color-ink);
  font-family: var(--font-body);
  font-size: var(--text-sm);
  padding: var(--space-xs);
  min-height: var(--control-h);
  resize: vertical;
}

.notice__text {
  margin-top: var(--space-2xs);
  font-size: var(--text-sm);
  line-height: 1.65;
}

.facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-sm);
  margin: 0 0 var(--space-md);
  padding-bottom: var(--space-md);
  border-bottom: var(--rule-hair) solid var(--color-rule);
}

.facts dt {
  font-size: var(--text-xs);
  color: var(--color-muted);
}

.facts dd {
  margin: var(--space-3xs) 0 0;
  font-size: var(--text-sm);
}

.reason-row {
  display: flex;
  align-items: center;
  gap: var(--space-2xs);
  flex-wrap: wrap;
  margin-bottom: var(--space-sm);
}

.note-line {
  font-size: var(--text-sm);
  line-height: 1.65;
  color: var(--color-ink-2);
  padding-bottom: var(--space-md);
}

.approve-bar {
  display: flex;
  gap: var(--space-xs);
  align-items: center;
  padding: var(--space-sm) 0;
  border-top: var(--rule-hair) solid var(--color-rule);
  border-bottom: var(--rule-hair) solid var(--color-rule);
  margin-bottom: var(--space-md);
  flex-wrap: wrap;
}

.approve-bar input {
  flex: 1;
  min-width: 160px;
}

.sub-head {
  font-size: var(--text-sm);
  font-weight: 800;
  margin-bottom: var(--space-xs);
  letter-spacing: 0;
  max-width: none;
}

.ledger {
  list-style: none;
  margin: 0;
  padding: 0;
}

.ledger__row {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  padding: var(--space-2xs) 0;
  border-bottom: var(--rule-hair) solid var(--color-rule);
  font-size: var(--text-xs);
}

.ledger__time {
  color: var(--color-muted);
}

.ledger__type {
  font-weight: 500;
}

.ledger__note {
  color: var(--color-muted);
}

.ledger__empty {
  padding: var(--space-sm) 0;
  font-size: var(--text-xs);
  color: var(--color-muted);
}

.empty-line {
  padding: var(--space-md);
  color: var(--color-muted);
  font-size: var(--text-sm);
}

@media (max-width: 84rem) {
  .after-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
