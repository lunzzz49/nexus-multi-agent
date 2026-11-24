# backend/api/v1/supplier.py
#
# 供应商准入资质评估接口：
#   POST /upload           上传资质材料（PDF），后台异步评估
#   GET  /{assessment_id}  查评估进度与六维结果
#   GET  /                 评估列表

import asyncio
import os
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import text

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)

_background_tasks: set[asyncio.Task] = set()
MAX_PDF_SIZE = 30 * 1024 * 1024  # 30MB


@router.post("/upload", status_code=202)
async def upload_supplier_docs(
    file: UploadFile = File(...),
    supplier_name: str | None = Form(default=None),
    current_user: dict = Depends(get_current_user),
):
    """上传供应商资料 PDF，后台跑六维评估。"""
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="仅支持 PDF 格式")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(file_bytes) > MAX_PDF_SIZE:
        raise HTTPException(status_code=413, detail="文件过大，最大支持 30MB")

    assessment_id = str(uuid.uuid4())
    operator_id = current_user["user_id"]
    tenant_id = current_user["tenant_id"]

    tmp_path = os.path.join(tempfile.gettempdir(), f"{assessment_id}_supplier.pdf")
    with open(tmp_path, "wb") as f:
        f.write(file_bytes)

    async with AsyncSessionLocal() as db:
        await db.execute(
            text(
                "INSERT INTO supplier_assessments "
                "(id, tenant_id, operator_id, supplier_name, doc_minio_path, status) "
                "VALUES (:id, :tid, :op, :name, :path, 'processing')"
            ),
            {
                "id": assessment_id,
                "tid": tenant_id,
                "op": operator_id,
                "name": supplier_name,
                "path": f"suppliers/{operator_id}/{assessment_id}.pdf",
            },
        )
        await db.commit()

    task = asyncio.create_task(
        _run_assessment_async(
            assessment_id=assessment_id,
            doc_path=tmp_path,
            operator_id=operator_id,
            tenant_id=tenant_id,
            supplier_name=supplier_name,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    logger.info("supplier.upload_accepted", assessment_id=assessment_id)
    return {
        "assessment_id": assessment_id,
        "status": "processing",
        "message": "已开始评估，请轮询进度",
    }


async def _run_assessment_async(**kwargs) -> None:
    assessment_id = kwargs["assessment_id"]
    try:
        orchestrator = get_orchestrator()
        request = AgentRequest(
            operator_id=kwargs["operator_id"],
            tenant_id=kwargs["tenant_id"],
            session_id=assessment_id,
            agent_type=AgentType.SUPPLIER_AUDIT,
            user_message="请评估该供应商的准入资质",
            context={
                "assessment_id": assessment_id,
                "doc_local_path": kwargs["doc_path"],
                "supplier_name": kwargs["supplier_name"],
            },
        )
        result = await orchestrator.handle(request)
        logger.info(
            "supplier.assessment_done",
            assessment_id=assessment_id,
            success=result.success,
        )
    except Exception as e:
        logger.error("supplier.assessment_failed", assessment_id=assessment_id, error=str(e), exc_info=True)
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "UPDATE supplier_assessments SET status = 'failed', error_msg = :err, "
                    "updated_at = NOW() WHERE id = :id"
                ),
                {"id": assessment_id, "err": str(e)[:1000]},
            )
            await db.commit()


@router.get("/{assessment_id}")
async def get_assessment(
    assessment_id: str,
    current_user: dict = Depends(get_current_user),
):
    """查评估结果：六维得分 + 问题清单 + 准入结论。"""
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, supplier_name, status, scores, issues, summary, verdict, "
                    "structured_data, error_msg, created_at "
                    "FROM supplier_assessments WHERE id = :id AND tenant_id = :tid"
                ),
                {"id": assessment_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="评估记录不存在")

    return {
        "assessment_id": str(row[0]),
        "supplier_name": row[1],
        "status": row[2],
        "scores": row[3],
        "issues": row[4],
        "summary": row[5],
        "verdict": row[6],
        "structured_data": row[7],
        "error_msg": row[8],
        "created_at": row[9].isoformat() if row[9] else None,
    }


@router.get("/")
async def list_assessments(
    limit: int = 20,
    current_user: dict = Depends(get_current_user),
):
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, supplier_name, status, verdict, summary, created_at "
                    "FROM supplier_assessments WHERE tenant_id = :tid "
                    "ORDER BY created_at DESC LIMIT :lim"
                ),
                {"tid": current_user["tenant_id"], "lim": min(limit, 100)},
            )
        ).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "assessment_id": str(r[0]),
                "supplier_name": r[1],
                "status": r[2],
                "verdict": r[3],
                "weighted_score": (r[4] or {}).get("weighted_score") if isinstance(r[4], dict) else None,
                "created_at": r[5].isoformat() if r[5] else None,
            }
            for r in rows
        ],
    }
