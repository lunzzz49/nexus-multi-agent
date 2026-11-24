import client from './client'

export interface CampaignVariant {
  name: string
  title: string
  body: string
  cta: string
  predicted_ctr?: string
  compliance_hits?: Array<{ word: string; type: string; position: string; suggestion: string }>
}

export interface CampaignResult {
  session_id: string
  awaiting_human: boolean
  summary: string
  structured: {
    interrupt?: {
      summary?: string
      variants?: CampaignVariant[]
      compliance_hits?: any[]
      seo_keywords?: string[]
    }
  } | null
}

/** 生成文案（会停在运营确认） */
export async function generateCopy(productId: string, channel: string, audienceHint?: string) {
  const { data } = await client.post<CampaignResult>('/campaign/generate', {
    product_id: productId,
    channel,
    audience_hint: audienceHint ?? null,
  })
  return data
}

/** 确认文案 */
export async function reviewDraft(
  draftId: string,
  payload: { action: 'approve' | 'modify' | 'reject'; variant?: number; edits?: string },
) {
  const { data } = await client.post(`/campaign/${draftId}/review`, {
    action: payload.action,
    variant: payload.variant ?? null,
    edits: payload.edits ?? '',
  })
  return data
}

export async function listDrafts(limit = 20) {
  const { data } = await client.get('/campaign/', { params: { limit } })
  return data as { total: number; items: any[] }
}
