# backend/api/v1/cs_qa.py
#
# 智能客服问答接口：
#   POST /ask          一次性问答（内部跑完整 LangGraph）
#   POST /ask/stream   SSE 流式问答（前端打字机效果）
#   GET  /pending      待补充问题队列（运营补充知识用）

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sse_starlette.sse import EventSourceResponse

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)


class AskRequest(BaseModel):
    question:   str = Field(..., description="买家咨询内容")
    session_id: str = Field(default="", description="会话 ID，留空自动生成")
    shop_id:    str | None = Field(default=None, description="店铺 ID，限定检索范围")
    enable_external_search: bool = Field(default=False, description="是否允许外部检索兜底")


class AskResponse(BaseModel):
    session_id:  str
    answer:      str
    answer_mode: str | None = None
    confidence:  float | None = None
    sources:     list[str] = Field(default_factory=list)
    pending_question_id: str | None = None
    fallback_used: bool = False


@router.post("/ask", response_model=AskResponse)
async def ask(
    req: AskRequest,
    current_user: dict = Depends(get_current_user),
):
    """一次性问答：返回最终话术与结构化元信息。"""
    session_id = req.session_id or str(uuid.uuid4())

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CS_QA,
        user_message=req.question,
        context={
            "shop_id": req.shop_id,
            "enable_external_search": req.enable_external_search,
        },
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "问答失败")

    structured = result.structured or {}
    return AskResponse(
        session_id=session_id,
        answer=result.content,
        answer_mode=structured.get("answer_mode"),
        confidence=structured.get("confidence"),
        sources=structured.get("sources") or [],
        pending_question_id=structured.get("pending_question_id"),
        fallback_used=result.fallback_used,
    )


@router.post("/ask/stream")
async def ask_stream(
    req: AskRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    SSE 流式问答。
    说明：LangGraph 图本身是节点级执行，这里先把答案算完再按句切片推送，
    前端能拿到打字机效果且不改变 Agent 内部流程（与原项目 SSE 设计一致）。
    """
    session_id = req.session_id or str(uuid.uuid4())

    async def event_generator():
        yield {"data": json.dumps({"type": "meta", "session_id": session_id}, ensure_ascii=False)}

        orchestrator = get_orchestrator()
        request = AgentRequest(
            operator_id=current_user["user_id"],
            tenant_id=current_user["tenant_id"],
            session_id=session_id,
            agent_type=AgentType.CS_QA,
            user_message=req.question,
            context={
                "shop_id": req.shop_id,
                "enable_external_search": req.enable_external_search,
            },
        )

        try:
            result = await orchestrator.handle(request)
            if not result.success:
                yield {"data": json.dumps(
                    {"type": "error", "message": result.error_msg or "问答失败"}, ensure_ascii=False)}
                return

            answer = result.content or ""
            for chunk in _chunk_text(answer, size=12):
                yield {"data": json.dumps({"type": "token", "content": chunk}, ensure_ascii=False)}

            structured = result.structured or {}
            yield {"data": json.dumps({
                "type": "done",
                "answer_mode": structured.get("answer_mode"),
                "confidence": structured.get("confidence"),
                "sources": structured.get("sources") or [],
                "pending_question_id": structured.get("pending_question_id"),
            }, ensure_ascii=False)}
        except Exception as e:
            logger.error("cs_qa.stream_failed", error=str(e))
            yield {"data": json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)}

    return EventSourceResponse(event_generator())


def _chunk_text(text: str, size: int = 12) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


@router.get("/pending")
async def list_pending(
    status: str = "pending",
    limit: int = 50,
    current_user: dict = Depends(get_current_user),
):
    """待补充问题队列：运营据此补 FAQ / 商品详情。"""
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, question, confidence, status, created_at "
                    "FROM cs_pending_questions WHERE tenant_id = :tid AND status = :st "
                    "ORDER BY created_at DESC LIMIT :lim"
                ),
                {
                    "tid": current_user["tenant_id"],
                    "st": status,
                    "lim": min(limit, 200),
                },
            )
        ).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "id": str(r[0]),
                "question": r[1],
                "confidence": r[2],
                "status": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
            }
            for r in rows
        ],
    }
