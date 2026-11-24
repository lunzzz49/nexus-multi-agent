# backend/api/v1/campaign.py
#
# 营销文案生成接口：
#   POST /generate            生成文案（停在运营确认）
#   POST /{draft_id}/review   运营确认 / 改判 / 重写，恢复落库
#   GET  /                    草稿列表
#   GET  /{draft_id}          草稿详情

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)


class GenerateRequest(BaseModel):
    product_id: str = Field(..., description="商品 ID")
    channel: str = Field(default="detail_page",
                         description="title / detail_page / short_video / live_script / sms / feed")
    audience_hint: str | None = Field(default=None, description="人群提示")
    session_id: str = Field(default="", description="留空自动生成")


class ReviewRequest(BaseModel):
    action: str = Field(default="approve", description="approve / modify / reject")
    variant: int | None = Field(default=None, description="选定版本下标")
    edits: str = Field(default="", description="修改意见")
    reviewer_id: str = Field(default="", description="确认人 ID")


@router.post("/generate")
async def generate_copy(
    req: GenerateRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    生成文案 → 合规校验 → 多版本。
    图会停在 human_review，返回 draft_id 与待确认内容。
    """
    session_id = req.session_id or str(uuid.uuid4())

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=session_id,
        agent_type=AgentType.CAMPAIGN_COPY,
        user_message="请生成营销文案",
        context={
            "product_id": req.product_id,
            "channel": req.channel,
            "audience_hint": req.audience_hint,
            "shop_id": current_user.get("shop_id"),
        },
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "文案生成失败")

    awaiting = result.metadata.get("awaiting_human", False)
    return {
        "session_id": session_id,
        "awaiting_human": awaiting,
        "summary": result.content,
        "structured": result.structured,
    }


@router.post("/{draft_id}/review")
async def review_draft(
    draft_id: str,
    req: ReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    """运营确认文案：通过 / 改判 / 重写。恢复后由 save_draft 节点落库。"""
    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=draft_id,
        agent_type=AgentType.CAMPAIGN_COPY,
        user_message="",
    )

    decision = {
        "action": req.action,
        "variant": req.variant,
        "edits": req.edits,
        "reviewer_id": req.reviewer_id or current_user["user_id"],
    }

    result = await orchestrator.resume_human(request, decision)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "确认失败")

    return {
        "draft_id": draft_id,
        "content": result.content,
        "structured": result.structured,
    }


@router.get("/catalog/products")
async def list_products(
    limit: int = 50,
    current_user: dict = Depends(get_current_user),
):
    """可选商品列表（前端下拉用）。"""
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, sku_code, title, category_path, price, status "
                    "FROM products WHERE tenant_id = :tid ORDER BY created_at DESC LIMIT :lim"
                ),
                {"tid": current_user["tenant_id"], "lim": min(limit, 200)},
            )
        ).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "product_id": str(r[0]),
                "sku_code": r[1],
                "title": r[2],
                "category_path": r[3],
                "price": float(r[4] or 0),
                "status": r[5],
            }
            for r in rows
        ],
    }


@router.get("/{draft_id}")
async def get_draft(
    draft_id: str,
    current_user: dict = Depends(get_current_user),
):
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, product_id, channel, audience, variants, selected_variant, "
                    "seo_keywords, compliance_hits, status, created_at FROM campaign_drafts "
                    "WHERE id = :id AND tenant_id = :tid"
                ),
                {"id": draft_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="草稿不存在")

    return {
        "draft_id": str(row[0]),
        "product_id": str(row[1]) if row[1] else None,
        "channel": row[2],
        "audience": row[3],
        "variants": row[4],
        "selected_variant": row[5],
        "seo_keywords": row[6],
        "compliance_hits": row[7],
        "status": row[8],
        "created_at": row[9].isoformat() if row[9] else None,
    }


@router.get("/")
async def list_drafts(
    limit: int = 20,
    current_user: dict = Depends(get_current_user),
):
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, channel, audience, status, selected_variant, created_at "
                    "FROM campaign_drafts WHERE tenant_id = :tid "
                    "ORDER BY created_at DESC LIMIT :lim"
                ),
                {"tid": current_user["tenant_id"], "lim": min(limit, 100)},
            )
        ).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "draft_id": str(r[0]),
                "channel": r[1],
                "audience": r[2],
                "status": r[3],
                "selected_variant": r[4],
                "created_at": r[5].isoformat() if r[5] else None,
            }
            for r in rows
        ],
    }
