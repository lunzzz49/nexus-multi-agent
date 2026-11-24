import client from './client'

export interface AskResult {
  session_id: string
  answer: string
  answer_mode?: string | null
  confidence?: number | null
  sources: string[]
  pending_question_id?: string | null
  fallback_used: boolean
}

export interface PendingQuestion {
  id: string
  question: string
  confidence: number
  status: string
  created_at: string | null
}

/** 一次性问答 */
export async function ask(question: string, sessionId = '', shopId?: string) {
  const { data } = await client.post<AskResult>('/cs-qa/ask', {
    question,
    session_id: sessionId,
    shop_id: shopId ?? null,
  })
  return data
}

/** 待补充问题队列 */
export async function listPending(status = 'pending', limit = 50) {
  const { data } = await client.get<{ total: number; items: PendingQuestion[] }>('/cs-qa/pending', {
    params: { status, limit },
  })
  return data
}
