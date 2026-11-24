import client from './client'

export interface ChatResult {
  session_id: string
  agent_type: string
  agent_label: string
  routed_by: string
  success: boolean
  content: string
  structured: any
  fallback_used: boolean
  awaiting_human: boolean
  error_msg: string | null
}

export interface AgentCatalog {
  agents: Array<{ key: string; label: string }>
  pipelines: Array<{ key: string; label: string }>
}

/** 统一对话：不指定 Agent 时自动识别意图 */
export async function unifiedChat(message: string, sessionId = '', agentType?: string, context: Record<string, unknown> = {}) {
  const { data } = await client.post<ChatResult>('/chat/chat', {
    message,
    session_id: sessionId,
    agent_type: agentType ?? null,
    context,
  })
  return data
}

/** 显式跑串联 Pipeline */
export async function runPipeline(pipelineKey: string, message = '', context: Record<string, unknown> = {}) {
  const { data } = await client.post('/chat/pipeline', {
    pipeline_key: pipelineKey,
    message,
    context,
  })
  return data
}

/** 能力清单 */
export async function listAgents() {
  const { data } = await client.get<AgentCatalog>('/chat/agents')
  return data
}

/** 自检：各 Agent 图节点数 */
export async function healthCheck() {
  const { data } = await client.get('/chat/health')
  return data
}
