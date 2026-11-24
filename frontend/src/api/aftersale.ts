import client from './client'

export interface TicketItem {
  ticket_id: string
  order_no: string
  ticket_type: string | null
  urgency: string | null
  risk_score: number | null
  resolution?: string | null
  status: string
  created_at: string | null
}

/** 提交售后工单，AI 分析并给方案（可能停在人工审批） */
export async function submitTicket(orderNo: string, ticketText: string, channel = 'chat') {
  const { data } = await client.post('/aftersale/submit', {
    order_no: orderNo,
    ticket_text: ticketText,
    channel,
  })
  return data as {
    ticket_id: string
    status: string
    awaiting_human: boolean
    content: string
    structured: any
  }
}

/** 运营审批 */
export async function approveTicket(
  ticketId: string,
  payload: { action: 'approve' | 'modify' | 'escalate'; resolution?: string; note?: string },
) {
  const { data } = await client.post(`/aftersale/${ticketId}/approve`, {
    action: payload.action,
    resolution: payload.resolution ?? null,
    note: payload.note ?? '',
  })
  return data
}

export async function getTicket(ticketId: string) {
  const { data } = await client.get(`/aftersale/${ticketId}`)
  return data
}

export async function listTickets(status?: string, limit = 30) {
  const { data } = await client.get('/aftersale/', { params: { status, limit } })
  return data as { total: number; items: TicketItem[] }
}
