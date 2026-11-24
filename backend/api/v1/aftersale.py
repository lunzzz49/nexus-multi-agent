# backend/api/v1/aftersale.py
#
# 售后工单处置接口：
#   POST /submit               提交售后工单，AI 分析并给方案（停在人工审批）
#   POST /{ticket_id}/approve  运营审批，恢复执行
#   GET  /{ticket_id}          查工单详情与动作流水
#   GET  /                     工单列表

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.core.logger import get_logger
from backend.core.orchestrator import AgentRequest, AgentType, get_orchestrator
from backend.dependencies import AsyncSessionLocal, get_current_user

router = APIRouter()
logger = get_logger(__name__)


class SubmitTicketRequest(BaseModel):
    order_no: str = Field(..., description="订单号")
    ticket_text: str = Field(..., description="买家诉求原文")
    channel: str = Field(default="chat", description="chat / phone / platform / email")
    ticket_id: str = Field(default="", description="已有工单 ID，留空新建")


class ApproveRequest(BaseModel):
    action: str = Field(default="approve", description="approve / modify / escalate")
    resolution: str | None = Field(default=None, description="改判后的处置方式")
    note: str = Field(default="", description="审批意见")
    approver_id: str = Field(default="", description="审批人 ID")


@router.post("/submit")
async def submit_ticket(
    req: SubmitTicketRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    提交工单 → AI 分类/风控/给方案。
    赔付类方案会停在 execute_action 的 interrupt，返回 pending_approval。
    """
    ticket_id = req.ticket_id or str(uuid.uuid4())

    async with AsyncSessionLocal() as db:
        exists = (
            await db.execute(text("SELECT id FROM tickets WHERE id = :id"), {"id": ticket_id})
        ).fetchone()

        if not exists:
            order = (
                await db.execute(
                    text("SELECT id, buyer_id FROM orders WHERE order_no = :no"),
                    {"no": req.order_no},
                )
            ).fetchone()

            await db.execute(
                text(
                    "INSERT INTO tickets "
                    "(id, tenant_id, shop_id, order_id, order_no, buyer_id, channel, raw_text, status, assigned_to) "
                    "VALUES (:id, :tid, :shop, :oid, :no, :buyer, :ch, :txt, 'open', :op)"
                ),
                {
                    "id": ticket_id,
                    "tid": current_user["tenant_id"],
                    "shop": current_user.get("shop_id"),
                    "oid": str(order[0]) if order else None,
                    "no": req.order_no,
                    "buyer": order[1] if order else "guest",
                    "ch": req.channel,
                    "txt": req.ticket_text,
                    "op": current_user["user_id"],
                },
            )
            await db.commit()

    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=ticket_id,
        agent_type=AgentType.AFTERSALE_TICKET,
        user_message=req.ticket_text,
        context={
            "ticket_id": ticket_id,
            "ticket_text": req.ticket_text,
            "order_no": req.order_no,
            "shop_id": current_user.get("shop_id"),
        },
    )

    result = await orchestrator.handle(request)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "工单处理失败")

    awaiting = result.metadata.get("awaiting_human", False)
    return {
        "ticket_id": ticket_id,
        "status": "pending_approval" if awaiting else "resolved",
        "awaiting_human": awaiting,
        "content": result.content,
        "structured": result.structured,
    }


@router.post("/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: str,
    req: ApproveRequest,
    current_user: dict = Depends(get_current_user),
):
    """运营审批：通过 / 改判 / 升级，恢复被中断的执行节点。"""
    orchestrator = get_orchestrator()
    request = AgentRequest(
        operator_id=current_user["user_id"],
        tenant_id=current_user["tenant_id"],
        session_id=ticket_id,
        agent_type=AgentType.AFTERSALE_TICKET,
        user_message="",
    )

    decision = {
        "action": req.action,
        "resolution": req.resolution,
        "note": req.note,
        "approver_id": req.approver_id or current_user["user_id"],
    }

    result = await orchestrator.resume_human(request, decision)
    if not result.success:
        raise HTTPException(status_code=500, detail=result.error_msg or "审批失败")

    return {
        "ticket_id": ticket_id,
        "content": result.content,
        "structured": result.structured,
    }


@router.get("/{ticket_id}")
async def get_ticket(
    ticket_id: str,
    current_user: dict = Depends(get_current_user),
):
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, order_no, ticket_type, urgency, risk_score, risk_reasons, "
                    "resolution, resolution_note, status, created_at FROM tickets "
                    "WHERE id = :id AND tenant_id = :tid"
                ),
                {"id": ticket_id, "tid": current_user["tenant_id"]},
            )
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="工单不存在")

        actions = (
            await db.execute(
                text(
                    "SELECT action_type, payload, executed_by, created_at FROM ticket_actions "
                    "WHERE ticket_id = :id ORDER BY created_at"
                ),
                {"id": ticket_id},
            )
        ).fetchall()

    return {
        "ticket_id": str(row[0]),
        "order_no": row[1],
        "ticket_type": row[2],
        "urgency": row[3],
        "risk_score": row[4],
        "risk_reasons": row[5],
        "resolution": row[6],
        "resolution_note": row[7],
        "status": row[8],
        "created_at": row[9].isoformat() if row[9] else None,
        "actions": [
            {
                "action_type": a[0],
                "payload": a[1],
                "executed_by": a[2],
                "created_at": a[3].isoformat() if a[3] else None,
            }
            for a in actions
        ],
    }


@router.get("/")
async def list_tickets(
    status: str | None = None,
    limit: int = 30,
    current_user: dict = Depends(get_current_user),
):
    sql = (
        "SELECT id, order_no, ticket_type, urgency, risk_score, resolution, status, created_at "
        "FROM tickets WHERE tenant_id = :tid"
    )
    params = {"tid": current_user["tenant_id"], "lim": min(limit, 100)}
    if status:
        sql += " AND status = :st"
        params["st"] = status
    sql += " ORDER BY created_at DESC LIMIT :lim"

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(text(sql), params)).fetchall()

    return {
        "total": len(rows),
        "items": [
            {
                "ticket_id": str(r[0]),
                "order_no": r[1],
                "ticket_type": r[2],
                "urgency": r[3],
                "risk_score": r[4],
                "resolution": r[5],
                "status": r[6],
                "created_at": r[7].isoformat() if r[7] else None,
            }
            for r in rows
        ],
    }
