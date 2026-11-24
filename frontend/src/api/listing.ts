import client from './client'

export interface ListingSubmission {
  submission_id: string
  status: string
  risk_points_summary?: string | null
  risk_points?: unknown
  submitted_at?: string | null
  published_at?: string | null
  reviews: Array<{
    item_id: string | null
    check_type: string
    rule_tag: string | null
    ai_risk_score: number | null
    final_score: number | null
    ai_feedback: string | null
    reviewer_comment: string | null
    needs_review: boolean
  }>
  awaiting_human: boolean
}

/** 上传商品资料包，触发后台审核 */
export async function uploadListing(file: File, category?: string, batchId?: string) {
  const form = new FormData()
  form.append('file', file)
  if (category) form.append('category', category)
  if (batchId) form.append('batch_id', batchId)
  const { data } = await client.post('/listing/upload', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data as { submission_id: string; batch_id: string; status: string }
}

/** 查审核结果 */
export async function getSubmission(submissionId: string) {
  const { data } = await client.get<ListingSubmission>(`/listing/${submissionId}`)
  return data
}

/** 审核员复核 */
export async function reviewSubmission(
  submissionId: string,
  payload: { action: 'approve' | 'modify' | 'reject'; modifications?: unknown[]; reviewer_id?: string },
) {
  const { data } = await client.post(`/listing/${submissionId}/review`, {
    action: payload.action,
    modifications: payload.modifications ?? [],
    reviewer_id: payload.reviewer_id ?? '',
  })
  return data
}

/** 提交单列表 */
export async function listSubmissions(limit = 20) {
  const { data } = await client.get('/listing/', { params: { limit } })
  return data as { total: number; items: any[] }
}
