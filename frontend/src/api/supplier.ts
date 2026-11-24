import client from './client'

export interface SupplierAssessment {
  assessment_id: string
  supplier_name: string | null
  status: string
  scores: Array<{ key: string; name: string; weight: number; score: number; reason: string; evidence: string }> | null
  issues: Array<{ level: string; dimension: string; issue: string; fix: string }> | null
  summary: {
    verdict?: string
    weighted_score?: number
    headline?: string
    conditions?: string[]
    next_action?: string
  } | null
  verdict: string | null
  structured_data: Record<string, unknown> | null
  error_msg: string | null
  created_at: string | null
}

/** 上传供应商资料，触发六维评估 */
export async function uploadSupplier(file: File, supplierName?: string) {
  const form = new FormData()
  form.append('file', file)
  if (supplierName) form.append('supplier_name', supplierName)
  const { data } = await client.post('/supplier/upload', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data as { assessment_id: string; status: string }
}

export async function getAssessment(assessmentId: string) {
  const { data } = await client.get<SupplierAssessment>(`/supplier/${assessmentId}`)
  return data
}

export async function listAssessments(limit = 20) {
  const { data } = await client.get('/supplier/', { params: { limit } })
  return data as { total: number; items: any[] }
}
