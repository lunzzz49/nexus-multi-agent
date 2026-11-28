# backend/api/v1/unified_chat.py
#
# 统一助手入口：一个输入框接住运营的所有请求。
#   POST /chat      按 agent_type 路由到单个 Agent（或自动识别意图）
#   POST /pipeline  显式跑多 Agent 串联
#   GET  /agents    列出可用 Agent 与 Pipeline（前端渲染能力清单）
#   GET  /health    检查各 Agent 图能否正常构建

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.core.logger import get_logger
from backend.core.orchestrator import (
    AgentRequest,
    AgentType,
    Orchestrator,
    get_orchestrator,
)
from backend.dependencies import get_current_user

router = APIRouter()
logger = get_logger(__name__)


class ChatRequest(BaseModel):
    message: str = Field(..., description="用户输入")
    agent_type: str | None = Field(default=None, description="指定 Agent；留空自动识别")
    session_id: str = Field(default="", description="会话 ID")
    context: dict = Field(default_factory=dict, description="附加上下文（订单号/商品 ID 等）")


class PipelineRequest(BaseModel):
    pipeline_key: str = Field(..., description="product_launch / after_sale_loop / content_refresh")
    message: str = Field(default="", description="用户输入")
    session_id: str = Field(default="", description="会话 ID")
    context: dict = Field(default_factory=dict, description="附加上下文")


AGENT_LABELS = {
    AgentType.CS_QA: "智能客服问答",
    AgentType.LISTING_REVIEW: "商品上架合规审核",
    AgentType.SUPPLIER_AUDIT: "供应商准入评估",
    AgentType.CS_TRAINING: "客服质检与陪练",
    AgentType.AFTERSALE_TICKET: "售后工单处置",
    AgentType.CAMPAIGN_COPY: "营销文案生成",
}

PIPELINE_LABELS = {
    "product_launch": "新品上架全链路（供应商准入 → 上架合规 → 营销文案）",
    "after_sale_loop": "售后闭环（客服答疑 → 工单处置）",
    "content_refresh": "内容返工（上架审核 → 文案重写）",
}


INTENT_PROMPT = """把用户的话路由到最合适的业务 Agent。

【用户输入】
{message}

【可用 Agent】
- cs_qa            买家咨询商品/物流/政策，需要基于知识库作答
- listing_review   商品上架前的合规审核（违禁词、资质、参数）
- supplier_audit   供应商/工厂资质评估（营业执照、质检报告）
- cs_training      客服质检与陪练（抽检真实会话打分；也支持模拟对话演练）
- aftersale_ticket 售后工单处置（退款、换货、物流异常、质量投诉）
- campaign_copy    写标题/详情页/短视频脚本/直播话术

【判断规则】
1. 提到「退款/退货/换货/破损/少件」→ aftersale_ticket
2. 提到「上架/审核/违禁词/被下架」→ listing_review
3. 提到「供应商/工厂/资质/质检报告」→ supplier_audit
4. 提到「文案/标题/脚本/详情页/种草」→ campaign_copy
5. 提到「陪练/训练/演练」→ cs_training
6. 其余买家咨询 → cs_qa

只输出 Agent 名称，不要解释。"""


@router.post("/chat")
async def unified_chat(
    req: ChatRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    统一对话入口。
    未指定 agent_type 时先用 LLM 识别意图，再路由。
    """
    import uuid

    session_id = req.session_id or str(uuid.uuid4())

    agent_type: AgentType
    routed_by = "explicit"

    if req.agent_type:
        try:
            agent_type = AgentType(req.agent_type)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"未知 agent_type: {req.agent_type}")
    else:
        agent_type = await _detect_intent(req.message)
        routed_by = "intent"

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=agent_type,
        user_message=req.message,
        context=req.context or {},
    )

    result = await orchestrator.handle(request)

    return {
        "session_id": session_id,
        "agent_type": agent_type.value,
        "agent_label": AGENT_LABELS.get(agent_type, ""),
        "routed_by": routed_by,
        "success": result.success,
        "content": result.content,
        "structured": result.structured,
        "fallback_used": result.fallback_used,
        "awaiting_human": result.metadata.get("awaiting_human", False),
        "error_msg": result.error_msg,
    }


async def _detect_intent(message: str) -> AgentType:
    """意图识别：规则优先（快、稳），规则拿不准再问模型。"""
    text = message or ""

    rules = [
        (AgentType.AFTERSALE_TICKET, ("退款", "退货", "换货", "破损", "少件", "漏发", "坏", "投诉")),
        (AgentType.LISTING_REVIEW, ("上架", "审核", "违禁", "下架", "极限词", "资质审核")),
        (AgentType.SUPPLIER_AUDIT, ("供应商", "工厂", "营业执照", "质检报告", "准入")),
        (AgentType.CAMPAIGN_COPY, ("文案", "标题", "脚本", "详情页", "种草", "短视频")),
        (AgentType.CS_TRAINING, ("陪练", "演练", "训练", "模拟对话")),
    ]
    for agent, keywords in rules:
        if any(k in text for k in keywords):
            return agent

    # 规则未命中 → LLM 判定
    try:
        from langchain_core.messages import HumanMessage

        from backend.core.llm_factory import get_llm

        llm = get_llm("intent", temperature=0)
        resp = await llm.ainvoke([HumanMessage(content=INTENT_PROMPT.format(message=text))])
        raw = (resp.text if hasattr(resp, "text") else str(resp.content)).strip().lower()
        for agent in AgentType:
            if agent.value in raw:
                return agent
    except Exception as e:
        logger.warning("unified_chat.intent_failed", error=str(e))

    return AgentType.CS_QA


@router.post("/pipeline")
async def run_pipeline(
    req: PipelineRequest,
    current_user: dict = Depends(get_current_user),
):
    """显式跑串联 Pipeline（如新品上架全链路）。"""
    import uuid

    session_id = req.session_id or str(uuid.uuid4())
    orchestrator = get_orchestrator()

    if req.pipeline_key not in PIPELINE_LABELS:
        raise HTTPException(status_code=400, detail=f"未知 pipeline_key: {req.pipeline_key}")

    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CS_QA,   # pipeline 模式下仅作为占位类型
        user_message=req.message,
        context={**(req.context or {}), "pipeline_key": req.pipeline_key},
        pipeline_mode=True,
    )

    result = await orchestrator.handle(request)

    return {
        "session_id": session_id,
        "pipeline_key": req.pipeline_key,
        "pipeline_label": PIPELINE_LABELS.get(req.pipeline_key, ""),
        "success": result.success,
        "content": result.content,
        "steps": result.structured,
        "fallback_used": result.fallback_used,
    }


@router.get("/agents")
async def list_agents(current_user: dict = Depends(get_current_user)):
    """给前端渲染能力清单。"""
    return {
        "agents": [
            {"key": a.value, "label": AGENT_LABELS[a]} for a in AgentType
        ],
        "pipelines": [
            {"key": k, "label": v} for k, v in PIPELINE_LABELS.items()
        ],
    }


@router.get("/health")
async def agents_health(current_user: dict = Depends(get_current_user)):
    """逐个构建 Agent 图，确认拓扑与依赖都正常（运维自检用）。"""
    orchestrator = get_orchestrator()
    report = {}
    for agent in AgentType:
        try:
            graph = orchestrator._get_agent_graph(agent)
            nodes = [n for n in graph.get_graph().nodes if n not in ("__start__", "__end__")]
            report[agent.value] = {"ok": True, "nodes": len(nodes), "node_names": nodes}
        except Exception as e:
            report[agent.value] = {"ok": False, "error": str(e)}

    return {
        "all_ok": all(v.get("ok") for v in report.values()),
        "agents": report,
        "pipelines": {k: [a.value for a in v] for k, v in orchestrator._pipelines.items()},
    }
