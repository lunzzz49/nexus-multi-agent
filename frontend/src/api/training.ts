import client from './client'

export interface TrainingReport {
  overall_score: number
  dimensions: Array<{ name: string; score: number; evidence: string }>
  must_fix: string[]
  scripts: string[]
  summary: string
  scene_type?: string
}

/** 开始陪练，返回买家第一句 */
export async function startTraining(sceneType: string, productId?: string) {
  const { data } = await client.post('/training/start', {
    scene_type: sceneType,
    product_id: productId ?? null,
  })
  return data as { session_id: string; customer_message: string }
}

/** 坐席回复一句 */
export async function replyTraining(sessionId: string, message: string) {
  const { data } = await client.post(`/training/${sessionId}/reply`, { message })
  return data as { customer_message: string; report: TrainingReport | null; structured: any }
}

/** 提前结束，直接出报告 */
export async function finishTraining(sessionId: string) {
  const { data } = await client.post(`/training/${sessionId}/finish`)
  return data as { report: TrainingReport | null; content: string }
}

export async function getTraining(sessionId: string) {
  const { data } = await client.get(`/training/${sessionId}`)
  return data
}
