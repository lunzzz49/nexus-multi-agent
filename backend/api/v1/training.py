# backend/api/v1/training.py
#
# 客服话术陪练接口：
#   POST /start                 创建陪练会话，AI 先说第一句（买家的话）
#   POST /{session_id}/reply    坐席回复一句，AI 评估并回一句
#   POST /{session_id}/finish   提前结束，直接出报告
#   GET  /{session_id}          查会话与报告

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)


class StartRequest(BaseModel):
    scene_type: str = Field(default="general", description="general / high_price / quality_complaint / logistics")
    product_id: str | None = Field(default=None, description="参与陪练的商品 ID")
    session_id: str = Field(default="", description="留空自动生成")


class ReplyRequest(BaseModel):
    message: str = Field(..., description="坐席（受训者）说的话")


@router.post("/start")
async def start_training(
    req: StartRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    创建陪练会话。
    图的第一轮会走 load_context → check_stage → evaluate_reply（空）→ generate_customer_reply，
    返回 AI 扮演买家的第一句话。
    """
    session_id = req.session_id or str(uuid.uuid4())

    async with AsyncSessionLocal() as db:
        exists = (
            await db.execute(
                text("SELECT id FROM training_sessions WHERE session_id = :sid AND tenant_id = :tid"),
                {"sid": session_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()
        if not exists:
            await db.execute(
                text(
                    "INSERT INTO training_sessions "
                    "(tenant_id, operator_id, session_id, thread_id, scene_type, product_id, status) "
                    "VALUES (:tid, :op, :sid, :th, :scene, :pid, 'in_progress')"
                ),
                {
                    "tid": current_user["tenant_id"],
                    "op": current_user["user_id"],
                    "sid": session_id,
                    "th": f"operator_{current_user['user_id']}_session_{session_id}",
                    "scene": req.scene_type,
                    "pid": req.product_id,
                },
            )
            await db.commit()

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CS_TRAINING,
        user_message="（开始陪练）",
        context={
            "scene_type": req.scene_type,
            "product_id": req.product_id,
        },
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "陪练启动失败")

    return {
        "session_id": session_id,
        "scene_type": req.scene_type,
        "customer_message": result.content,
        "structured": result.structured,
    }


@router.post("/{session_id}/reply")
async def reply_training(
    session_id: str,
    req: ReplyRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    坐席回复一句 → AI 双轨评估 → 买家下一句。
    若该轮触发阶段结束，返回的报告在 structured 里。
    """
    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CS_TRAINING,
        user_message=req.message,
        context={},
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "回复失败")

    structured = result.structured or {}
    report = None
    if structured.get("overall_score") is not None and structured.get("dimensions"):
        report = structured

    return {
        "session_id": session_id,
        "customer_message": "" if report else result.content,
        "report": report,
        "structured": structured,
        "fallback_used": result.fallback_used,
    }


@router.post("/{session_id}/finish")
async def finish_training(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    """提前结束陪练，直接出报告。"""
    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CS_TRAINING,
        user_message="结束陪练",
        context={},
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "生成报告失败")

    return {
        "session_id": session_id,
        "report": result.structured,
        "content": result.content,
    }


@router.get("/{session_id}")
async def get_training(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, scene_type, status, overall_score, report, created_at, finished_at "
                    "FROM training_sessions WHERE session_id = :sid AND tenant_id = :tid"
                ),
                {"sid": session_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="陪练会话不存在")

    return {
        "session_id": str(row[0]),
        "scene_type": row[1],
        "status": row[2],
        "overall_score": row[3],
        "report": row[4],
        "created_at": row[5].isoformat() if row[5] else None,
        "finished_at": row[6].isoformat() if row[6] else None,
    }
