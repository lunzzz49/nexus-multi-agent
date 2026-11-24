# backend/api/v1/listing.py
#
# 商品上架合规审核接口：
#   POST /upload                  上传商品资料包，后台异步审核
#   GET  /{submission_id}         查审核进度与结果
#   POST /{submission_id}/review  审核员复核（HitL 恢复）
#   GET  /                        提交单列表

import asyncio
import os
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)

# GC 保护：持有后台任务强引用
_background_tasks: set[asyncio.Task] = set()
MAX_DOC_SIZE = 20 * 1024 * 1024  # 20MB


class ReviewDecisionRequest(BaseModel):
    action:        str = Field(..., description="approve / modify / reject")
    modifications: list[dict] = Field(default_factory=list, description="改判明细")
    reviewer_id:   str = Field(default="", description="审核员 ID")


@router.post("/upload", status_code=202)
async def upload_listing(
    file: UploadFile = File(...),
    batch_id: str | None = Form(default=None),
    category: str | None = Form(default=None),
    current_user: dict = Depends(get_current_user),
):
    """
    上传商品资料包（Word），触发后台审核。
    返回 submission_id，前端轮询 GET /{submission_id} 获取进度。
    """
    filename = (file.filename or "").lower()
    if not filename.endswith((".docx", ".doc")):
        raise HTTPException(status_code=400, detail="仅支持 Word 文档（.docx）")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(file_bytes) > MAX_DOC_SIZE:
        raise HTTPException(status_code=413, detail="文件过大，最大支持 20MB")

    submission_id = str(uuid.uuid4())
    operator_id = current_user["user_id"]
    tenant_id = current_user["tenant_id"]

    tmp_path = os.path.join(tempfile.gettempdir(), f"{submission_id}_listing.docx")
    with open(tmp_path, "wb") as f:
        f.write(file_bytes)

    async with AsyncSessionLocal() as db:
        # 批次：外部未指定则新建
        if not batch_id:
            batch_id = str(uuid.uuid4())
            await db.execute(
                text(
                    "INSERT INTO listing_batches (id, tenant_id, title, category_path, created_by) "
                    "VALUES (:id, :tid, :title, :cat, :by)"
                ),
                {
                    "id": batch_id,
                    "tid": tenant_id,
                    "title": f"上架批次 {submission_id[:8]}",
                    "cat": category,
                    "by": operator_id,
                },
            )

        await db.execute(
            text(
                "INSERT INTO listing_submissions "
                "(id, tenant_id, shop_id, batch_id, operator_id, source, doc_minio_path, status) "
                "VALUES (:id, :tid, :shop, :bid, :op, 'word', :path, 'ai_processing')"
            ),
            {
                "id": submission_id,
                "tid": tenant_id,
                "shop": current_user.get("shop_id"),
                "bid": batch_id,
                "op": operator_id,
                "path": f"listings/{operator_id}/{submission_id}.docx",
            },
        )
        await db.commit()

    # ── 后台跑图（会在 reviewer_review 处 interrupt）───────────
    task = asyncio.create_task(
        _run_review_async(
            submission_id=submission_id,
            batch_id=batch_id,
            doc_path=tmp_path,
            operator_id=operator_id,
            tenant_id=tenant_id,
            shop_id=current_user.get("shop_id"),
            category=category,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    logger.info("listing.upload_accepted", submission_id=submission_id, batch_id=batch_id)
    return {
        "submission_id": submission_id,
        "batch_id": batch_id,
        "status": "ai_processing",
        "message": "已开始审核，请轮询进度",
    }


async def _run_review_async(**kwargs) -> None:
    """后台任务：执行审核图，停在人工复核中断点。"""
    submission_id = kwargs["submission_id"]
    try:
        orchestrator = get_orchestrator()
        request = AgentRequest(
            operator_id=kwargs["operator_id"],
            tenant_id=kwargs["tenant_id"],
            session_id=submission_id,   # 用 submission_id 保证恢复时 thread_id 一致
            agent_type=AgentType.LISTING_REVIEW,
            user_message="请审核本批次商品资料",
            context={
                "submission_id": submission_id,
                "batch_id": kwargs["batch_id"],
                "doc_file_path": kwargs["doc_path"],
                "shop_id": kwargs["shop_id"],
                "category": kwargs["category"],
            },
        )
        result = await orchestrator.handle(request)
        logger.info(
            "listing.review_paused_or_done",
            submission_id=submission_id,
            awaiting_human=result.metadata.get("awaiting_human", False),
        )
    except Exception as e:
        logger.error("listing.review_failed", submission_id=submission_id, error=str(e), exc_info=True)
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "UPDATE listing_submissions SET status = 'submitted', updated_at = NOW() "
                    "WHERE id = :id AND status = 'ai_processing'"
                ),
                {"id": submission_id},
            )
            await db.commit()


@router.get("/{submission_id}")
async def get_submission(
    submission_id: str,
    current_user: dict = Depends(get_current_user),
):
    """查询审核状态与逐条结果。"""
    async with AsyncSessionLocal() as db:
        sub = (
            await db.execute(
                text(
                    "SELECT id, status, risk_points_summary, risk_points, submitted_at, published_at "
                    "FROM listing_submissions WHERE id = :id AND tenant_id = :tid"
                ),
                {"id": submission_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()
        if not sub:
            raise HTTPException(status_code=404, detail="提交单不存在")

        reviews = (
            await db.execute(
                text(
                    "SELECT item_id, check_type, rule_tag, ai_risk_score, final_score, "
                    "ai_feedback, reviewer_comment, needs_review "
                    "FROM listing_reviews WHERE submission_id = :sid ORDER BY ai_risk_score DESC NULLS LAST"
                ),
                {"sid": submission_id},
            )
        ).fetchall()

    return {
        "submission_id": str(sub[0]),
        "status": sub[1],
        "risk_points_summary": sub[2],
        "risk_points": sub[3],
        "submitted_at": sub[4].isoformat() if sub[4] else None,
        "published_at": sub[5].isoformat() if sub[5] else None,
        "reviews": [
            {
                "item_id": str(r[0]) if r[0] else None,
                "check_type": r[1],
                "rule_tag": r[2],
                "ai_risk_score": r[3],
                "final_score": r[4],
                "ai_feedback": r[5],
                "reviewer_comment": r[6],
                "needs_review": r[7],
            }
            for r in reviews
        ],
        "awaiting_human": sub[1] == "pending_review",
    }


@router.post("/{submission_id}/review")
async def review_submission(
    submission_id: str,
    req: ReviewDecisionRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    审核员复核：采纳 / 改判 / 驳回，然后恢复被中断的图。
    """
    if req.action not in ("approve", "modify", "reject"):
        raise HTTPException(status_code=400, detail="action 必须是 approve / modify / reject")

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=submission_id,
        agent_type=AgentType.LISTING_REVIEW,
        user_message="",
    )

    decision = {
        "action": req.action,
        "modifications": req.modifications,
        "reviewer_id": req.reviewer_id or current_user["user_id"],
    }

    result = await orchestrator.resume_human(request, decision)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "恢复失败")

    return {
        "submission_id": submission_id,
        "content": result.content,
        "structured": result.structured,
    }


@router.get("/")
async def list_submissions(
    limit: int = 20,
    current_user: dict = Depends(get_current_user),
):
    """提交单列表（按提交时间倒序）。"""
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, batch_id, status, risk_points_summary, submitted_at "
                    "FROM listing_submissions WHERE tenant_id = :tid "
                    "ORDER BY submitted_at DESC LIMIT :lim"
                ),
                {"tid": current_user["tenant_id"], "lim": min(limit, 100)},
            )
        ).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "submission_id": str(r[0]),
                "batch_id": str(r[1]) if r[1] else None,
                "status": r[2],
                "risk_points_summary": r[3],
                "submitted_at": r[4].isoformat() if r[4] else None,
            }
            for r in rows
        ],
    }
