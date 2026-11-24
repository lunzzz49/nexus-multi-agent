# backend/agents/aftersale_ticket/nodes.py
#
# 售后工单处置 Agent 的 9 个节点实现。
#
# 业务闭环：
#   买家发起售后（聊天/电话/平台）
#     → 读工单 → 分类 + 紧急度 → 拉订单上下文（含历史退款统计）
#     → 检索售后政策 → 风控评分 → 生成处置方案
#     → 运营审批（HitL，赔付类动作必须人工确认）→ 通知买家 → 归档
#
# 与「智能客服问答」的区别：
#   QA 只回答问题，本 Agent 会产出可执行动作（退款/补发/补偿券）并落流水，
#   且所有赔付动作都经过风控 + 人工审批双闸门。

import asyncio
import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from backend.agents.aftersale_ticket.prompts import (
    BUYER_REPLY_PROMPT,
    CLASSIFY_PROMPT,
    ESCALATE_PROMPT,
    POLICY_QUERY_MAP,
    RESOLUTION_PROMPT,
    RISK_PROMPT,
)
from backend.agents.aftersale_ticket.state import AfterSaleState
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()

AUTO_RISK_LINE = 30      # ≤ 该分数可自动处理
ESCALATE_RISK_LINE = 60  # > 该分数升级主管

# 需要实际赔付/改单的动作（必须人工审批）
MONEY_ACTIONS = {"refund_only", "return_refund", "reship", "coupon"}


# ──────────────────────────────────────────────────────────────
# 小工具
# ──────────────────────────────────────────────────────────────

def _msg_text(msg: Any) -> str:
    if hasattr(msg, "text") and not callable(getattr(msg, "text")):
        try:
            return str(msg.text)
        except Exception:
            pass
    return str(getattr(msg, "content", ""))


def _extract_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    start = raw.find("{")
    if start == -1:
        return {}
    depth = 0
    for i in range(start, len(raw)):
        if raw[i] == "{":
            depth += 1
        elif raw[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(raw[start:i + 1])
                except Exception:
                    return {}
    return {}


async def _llm_json(agent_type: str, prompt: str, temperature: float = 0) -> dict:
    try:
        llm = get_llm(agent_type, temperature=temperature)
        resp = await llm.ainvoke([HumanMessage(content=prompt)])
        return _extract_json(_msg_text(resp))
    except Exception as e:
        logger.warning("aftersale.llm_failed", agent=agent_type, error=str(e))
        return {}


# ──────────────────────────────────────────────────────────────
# 节点 1：load_ticket — 读取工单
# ──────────────────────────────────────────────────────────────

async def load_ticket_node(state: AfterSaleState) -> dict:
    """
    从 DB 读工单；若上游直接传了 ticket_text（如客服会话里直接发起），
    则用传入内容并新建工单记录。
    """
    ticket_text = state.get("ticket_text") or ""
    order_no = state.get("order_no")

    if not ticket_text:
        try:
            from backend.dependencies import AsyncSessionLocal

            async with AsyncSessionLocal() as db:
                row = (
                    await db.execute(
                        text(
                            "SELECT raw_text, order_no, status, ticket_type FROM tickets WHERE id = :id"
                        ),
                        {"id": state.get("ticket_id")},
                    )
                ).fetchone()
                if row:
                    ticket_text = row[0]
                    order_no = order_no or row[1]
                    if row[2] == "closed":
                        logger.info("aftersale.ticket_already_closed", ticket_id=state.get("ticket_id"))
                await db.execute(
                    text("UPDATE tickets SET status = 'analyzing', updated_at = NOW() WHERE id = :id"),
                    {"id": state.get("ticket_id")},
                )
                await db.commit()
        except Exception as e:
            logger.warning("aftersale.load_ticket_failed", error=str(e))

    logger.info("aftersale.ticket_loaded", ticket_id=state.get("ticket_id"), chars=len(ticket_text))
    return {"ticket_text": ticket_text, "order_no": order_no}


# ──────────────────────────────────────────────────────────────
# 节点 2：classify_ticket — 分类 + 紧急度
# ──────────────────────────────────────────────────────────────

_CRITICAL_WORDS = ("假货", "食品", "过敏", "受伤", "投诉", "曝光", "12315", "起诉", "媒体")
_HIGH_WORDS = ("一直没", "第三次", "再不", "差评", "退钱", "骗")


async def classify_ticket_node(state: AfterSaleState) -> dict:
    """先规则兜底定紧急度，再用 LLM 精分类。"""
    ticket_text = state.get("ticket_text") or ""
    order_brief = json.dumps(state.get("order_context") or {}, ensure_ascii=False)[:800]

    data = await _llm_json("aftersale", CLASSIFY_PROMPT.format(
        ticket_text=ticket_text,
        order_brief=order_brief or "（未关联订单）",
    ))

    ticket_type = str(data.get("ticket_type", "") or "").lower()
    if ticket_type not in POLICY_QUERY_MAP:
        # 规则兜底
        if any(k in ticket_text for k in ("退款", "退钱", "钱")):
            ticket_type = "refund_only"
        elif any(k in ticket_text for k in ("退货", "退回")):
            ticket_type = "return_refund"
        elif any(k in ticket_text for k in ("换", "尺码", "颜色发错")):
            ticket_type = "exchange"
        elif any(k in ticket_text for k in ("物流", "快递", "没发货", "没收到")):
            ticket_type = "logistics"
        elif any(k in ticket_text for k in ("破", "坏", "质量", "过期", "瑕疵")):
            ticket_type = "quality"
        else:
            ticket_type = "other"

    urgency = str(data.get("urgency", "") or "normal").lower()
    if urgency not in ("low", "normal", "high", "critical"):
        urgency = "normal"
    # 规则抬升紧急度（安全优先）
    if any(k in ticket_text for k in _CRITICAL_WORDS):
        urgency = "critical"
    elif any(k in ticket_text for k in _HIGH_WORDS) and urgency in ("low", "normal"):
        urgency = "high"

    logger.info(
        "aftersale.classified",
        type=ticket_type, urgency=urgency,
        reason=str(data.get("reason", ""))[:60],
    )
    return {
        "ticket_type": ticket_type,
        "urgency": urgency,
        "classify_reason": str(data.get("reason", "")),
    }


# ──────────────────────────────────────────────────────────────
# 节点 3：load_order_context — 拉订单上下文
# ──────────────────────────────────────────────────────────────

async def load_order_context_node(state: AfterSaleState) -> dict:
    """
    拉取：订单金额、SKU、物流轨迹、该买家 90 天退款次数、该订单历史工单。
    退款次数与金额在这层就算好，供风控节点直接使用（避免风控节点再查库）。
    """
    order_no = state.get("order_no")
    context: dict = {}

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    text(
                        "SELECT o.id, o.order_no, o.buyer_id, o.sku_code, o.quantity, o.amount, "
                        "o.logistics_no, o.logistics_state, o.paid_at, o.received_at, "
                        "p.title, p.category_path, p.price "
                        "FROM orders o LEFT JOIN products p ON p.id = o.product_id "
                        "WHERE o.order_no = :no"
                    ),
                    {"no": order_no},
                )
            ).fetchone()

            if row:
                context = {
                    "order_id": str(row[0]),
                    "order_no": row[1],
                    "buyer_id": row[2],
                    "sku_code": row[3],
                    "quantity": row[4],
                    "amount": float(row[5] or 0),
                    "logistics_no": row[6],
                    "logistics_state": row[7],
                    "paid_at": str(row[8]) if row[8] else None,
                    "received_at": str(row[9]) if row[9] else None,
                    "product_title": row[10],
                    "category_path": row[11],
                    "product_price": float(row[12] or 0),
                }

                # 90 天退款次数
                cnt = (
                    await db.execute(
                        text(
                            "SELECT COUNT(*) FROM tickets WHERE buyer_id = :bid "
                            "AND ticket_type IN ('refund_only','return_refund') "
                            "AND created_at > NOW() - INTERVAL '90 days'"
                        ),
                        {"bid": row[2]},
                    )
                ).fetchone()
                context["refund_count_90d"] = int(cnt[0] or 0) if cnt else 0

                # 该买家总工单数
                total = (
                    await db.execute(
                        text("SELECT COUNT(*) FROM tickets WHERE buyer_id = :bid"),
                        {"bid": row[2]},
                    )
                ).fetchone()
                context["ticket_count_total"] = int(total[0] or 0) if total else 0
    except Exception as e:
        logger.warning("aftersale.load_order_failed", error=str(e))

    logger.info(
        "aftersale.order_loaded",
        order_no=order_no,
        amount=context.get("amount"),
        refund_90d=context.get("refund_count_90d"),
    )
    return {"order_context": context}


# ──────────────────────────────────────────────────────────────
# 节点 4：retrieve_policy — 检索售后政策
# ──────────────────────────────────────────────────────────────

async def retrieve_policy_node(state: AfterSaleState) -> dict:
    """按工单类型检索对应政策条款（复用 QA 的 Hybrid + Reranker 检索链）。"""
    ticket_type = state.get("ticket_type") or "other"
    query = POLICY_QUERY_MAP.get(ticket_type, POLICY_QUERY_MAP["other"])

    chunks: list[dict] = []
    try:
        from backend.core.reranker import retrieve
    except Exception as e:
        logger.warning("aftersale.retrieve_import_failed", error=str(e))
        return {"policy_chunks": []}

    loop = asyncio.get_running_loop()
    try:
        docs, confidence = await loop.run_in_executor(
            None,
            lambda: retrieve(
                query=query,
                tenant_id=state.get("tenant_id", settings.default_tenant_id),
                shop_id=state.get("shop_id"),
                recall_top_k=10,
                rerank_top_k=3,
            ),
        )
        chunks = [
            {
                "content": d.content,
                "score": d.score,
                "source": (d.metadata or {}).get("source_name", ""),
            }
            for d in docs
        ]
        logger.info("aftersale.policy_retrieved", count=len(chunks), confidence=round(confidence, 3))
    except Exception as e:
        logger.warning("aftersale.retrieve_policy_failed", error=str(e))

    return {"policy_chunks": chunks}


# ──────────────────────────────────────────────────────────────
# 节点 5：assess_risk — 风控评分
# ──────────────────────────────────────────────────────────────

def _rule_hits(state: AfterSaleState) -> tuple[int, list[str]]:
    """系统规则预计算风控分（不完全依赖 LLM，保证下限可靠）。"""
    ctx = state.get("order_context") or {}
    text = state.get("ticket_text") or ""
    score = 0
    reasons: list[str] = []

    refunds = int(ctx.get("refund_count_90d", 0) or 0)
    if refunds >= settings.high_risk_refund_count:
        score += 35
        reasons.append(f"近 90 天退款 {refunds} 次（阈值 {settings.high_risk_refund_count}）")

    amount = float(ctx.get("amount", 0) or 0)
    if amount >= 1000:
        score += 20
        reasons.append(f"订单金额 {amount} 元，超过 1000 元自动处理上限")

    if ctx.get("received_at") and "刚收到" in text:
        score += 10
        reasons.append("签收后立即申请售后")

    if not ctx:
        score += 25
        reasons.append("未关联到订单，无法核验")

    if any(k in text for k in ("曝光", "投诉", "起诉", "12315")):
        score += 15
        reasons.append("提及平台投诉/曝光")

    return min(score, 100), reasons


async def assess_risk_node(state: AfterSaleState) -> dict:
    """
    规则分 + LLM 分取最大值（风控宁可高估）。
    规则分保证底线，LLM 负责识别规则覆盖不到的模式。
    """
    rule_score, rule_reasons = _rule_hits(state)
    ctx = state.get("order_context") or {}

    data = await _llm_json("aftersale", RISK_PROMPT.format(
        ticket_text=state.get("ticket_text", ""),
        order_context=json.dumps(ctx, ensure_ascii=False),
        rule_hits=json.dumps(rule_reasons, ensure_ascii=False),
        refund_threshold=settings.high_risk_refund_count,
    ), temperature=0.1)

    llm_score = int(data.get("risk_score", 0) or 0)
    llm_reasons = data.get("reasons") or []

    risk_score = max(rule_score, llm_score)
    reasons = list(dict.fromkeys(rule_reasons + llm_reasons))

    if risk_score <= AUTO_RISK_LINE and not reasons:
        action = "auto"
    elif risk_score <= ESCALATE_RISK_LINE:
        action = "approve_needed"
    else:
        action = "escalate"

    # 金额大 / 高危类型一律升级
    if float(ctx.get("amount", 0) or 0) >= 2000 or state.get("urgency") == "critical":
        action = "escalate"

    logger.info(
        "aftersale.risk_assessed",
        rule_score=rule_score, llm_score=llm_score,
        final=risk_score, action=action,
    )
    return {
        "risk_score": risk_score,
        "risk_reasons": reasons or ["未命中风险规则"],
        "risk_action": action,
    }


# ──────────────────────────────────────────────────────────────
# 节点 6：propose_resolution — 生成处置方案
# ──────────────────────────────────────────────────────────────

async def propose_resolution_node(state: AfterSaleState) -> dict:
    ctx = state.get("order_context") or {}
    policy = "\n\n".join(
        f"[{(c.get('source') or '政策')}] {c['content'][:400]}"
        for c in (state.get("policy_chunks") or [])
    ) or "（未检索到政策条款，请按通用规则处理）"

    data = await _llm_json("aftersale", RESOLUTION_PROMPT.format(
        ticket_type=state.get("ticket_type"),
        urgency=state.get("urgency"),
        ticket_text=state.get("ticket_text"),
        order_brief=json.dumps(ctx, ensure_ascii=False)[:1000],
        policy=policy[:3000],
        risk_score=state.get("risk_score", 0),
        risk_reasons="；".join(state.get("risk_reasons") or []),
    ), temperature=0.1)

    resolution = str(data.get("resolution", "") or "").lower()
    if resolution not in ("refund_only", "return_refund", "exchange", "reship", "coupon", "reject"):
        # 降级：按类型给最保守方案
        resolution = {
            "quality": "return_refund",
            "logistics": "reship",
            "exchange": "exchange",
            "refund_only": "reject",
            "return_refund": "return_refund",
        }.get(state.get("ticket_type", "other"), "reject")

    proposal = {
        "resolution": resolution,
        "reason": str(data.get("reason", ""))[:300] or "按店铺售后政策执行",
        "compensation": data.get("compensation"),
        "note": str(data.get("note", ""))[:200],
        "confidence": float(data.get("confidence", 0.5) or 0.5),
    }

    logger.info(
        "aftersale.proposal_done",
        resolution=resolution,
        confidence=proposal["confidence"],
        fallback=not bool(data),
    )
    return {
        "resolution": resolution,
        "resolution_note": proposal["note"],
        "compensation": proposal["compensation"],
        "proposal_confidence": proposal["confidence"],
        "structured_output": {"proposal": proposal},
        "fallback_used": state.get("fallback_used", False) or not bool(data),
    }


# ──────────────────────────────────────────────────────────────
# 节点 7：execute_action — HitL 审批 + 执行
# ──────────────────────────────────────────────────────────────

async def execute_action_node(state: AfterSaleState) -> dict:
    """
    赔付类动作必须人工确认。
      - risk_action == "auto" 且不涉及赔付 → 直接执行，不中断
      - 其余情况 → interrupt，等运营审批
    """
    from langgraph.types import interrupt

    resolution = state.get("resolution") or "reject"
    risk_action = state.get("risk_action") or "approve_needed"
    needs_money = resolution in MONEY_ACTIONS

    approval: dict
    if not needs_money and risk_action == "auto":
        approval = {"action": "approve", "resolution": resolution,
                    "note": "低风险非赔付动作，AI 自动执行", "approver_id": "system"}
        logger.info("aftersale.auto_execute", resolution=resolution)
    else:
        approval = interrupt({
            "type": "aftersale_approval",
            "ticket_id": state.get("ticket_id"),
            "ticket_type": state.get("ticket_type"),
            "urgency": state.get("urgency"),
            "risk_score": state.get("risk_score"),
            "risk_reasons": state.get("risk_reasons"),
            "proposed_resolution": resolution,
            "compensation": state.get("compensation"),
            "reason": state.get("resolution_note"),
            "amount": (state.get("order_context") or {}).get("amount"),
            "message": "请确认处置方案：approve 通过 / modify 改判 / escalate 升级主管",
        })
        approval = approval or {}

    final_resolution = approval.get("resolution") or resolution
    action_type = approval.get("action", "approve")

    # ── 落动作流水 ────────────────────────────────────────────
    payload = {
        "resolution": final_resolution,
        "compensation": state.get("compensation"),
        "order_no": state.get("order_no"),
        "amount": (state.get("order_context") or {}).get("amount"),
        "approval_action": action_type,
        "approval_note": approval.get("note", ""),
    }

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "INSERT INTO ticket_actions (ticket_id, action_type, payload, executed_by, approved_by) "
                    "VALUES (:tid, :at, CAST(:pl AS JSONB), :by, :appr)"
                ),
                {
                    "tid": state.get("ticket_id"),
                    "at": final_resolution,
                    "pl": json.dumps(payload, ensure_ascii=False),
                    "by": "ai" if action_type == "approve" and approval.get("approver_id") == "system" else "human",
                    "appr": approval.get("approver_id") if _is_uuid(approval.get("approver_id")) else None,
                },
            )
            new_status = "escalated" if action_type == "escalate" else "executing"
            await db.execute(
                text(
                    "UPDATE tickets SET resolution = :res, resolution_note = :note, "
                    "risk_score = :rs, risk_reasons = CAST(:rr AS JSONB), status = :st, "
                    "updated_at = NOW() WHERE id = :id"
                ),
                {
                    "res": final_resolution,
                    "note": state.get("resolution_note"),
                    "rs": state.get("risk_score", 0),
                    "rr": json.dumps(state.get("risk_reasons") or [], ensure_ascii=False),
                    "st": new_status,
                    "id": state.get("ticket_id"),
                },
            )
            await db.commit()
    except Exception as e:
        logger.warning("aftersale.execute_failed", error=str(e))

    logger.info(
        "aftersale.action_executed",
        resolution=final_resolution,
        approval=action_type,
    )
    return {
        "approval": approval,
        "resolution": final_resolution,
        "action_executed": True,
        "action_payload": payload,
    }


def _is_uuid(value: Any) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
        return True
    except Exception:
        return False


# ──────────────────────────────────────────────────────────────
# 节点 8：notify_buyer — 生成并发送回复
# ──────────────────────────────────────────────────────────────

async def notify_buyer_node(state: AfterSaleState) -> dict:
    """生成买家回复话术；升级场景改写升级说明。"""
    approval = state.get("approval") or {}

    if approval.get("action") == "escalate":
        prompt = ESCALATE_PROMPT.format(
            ticket_text=state.get("ticket_text"),
            risk_reasons="；".join(state.get("risk_reasons") or []),
            resolution=state.get("resolution"),
        )
        try:
            llm = get_llm("aftersale", temperature=0.2)
            resp = await llm.ainvoke([HumanMessage(content=prompt)])
            reply = _msg_text(resp).strip()
        except Exception as e:
            logger.warning("aftersale.escalate_reply_failed", error=str(e))
            reply = "该工单已升级主管处理，请留意后续回复。"
    else:
        prompt = BUYER_REPLY_PROMPT.format(
            resolution=state.get("resolution"),
            reason=state.get("resolution_note") or "按店铺售后政策",
            compensation=state.get("compensation") or "无",
            ticket_text=state.get("ticket_text"),
        )
        try:
            llm = get_llm("aftersale", temperature=0.3)
            resp = await llm.ainvoke([HumanMessage(content=prompt)])
            reply = _msg_text(resp).strip()
        except Exception as e:
            logger.warning("aftersale.buyer_reply_failed", error=str(e))
            reply = "您的售后申请我们已受理，处理结果稍后同步给您。"

    # 记录回复动作
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "INSERT INTO ticket_actions (ticket_id, action_type, payload, executed_by) "
                    "VALUES (:tid, 'notify_buyer', CAST(:pl AS JSONB), 'ai')"
                ),
                {
                    "tid": state.get("ticket_id"),
                    "pl": json.dumps({"reply": reply}, ensure_ascii=False),
                },
            )
            await db.commit()
    except Exception as e:
        logger.warning("aftersale.notify_log_failed", error=str(e))

    logger.info("aftersale.buyer_notified", ticket_id=state.get("ticket_id"))
    return {"buyer_reply": reply, "messages": [AIMessage(content=reply)]}


# ──────────────────────────────────────────────────────────────
# 节点 9：close_ticket — 归档
# ──────────────────────────────────────────────────────────────

async def close_ticket_node(state: AfterSaleState) -> dict:
    """
    关闭工单并沉淀统计。
    若买家反复问同类问题，把该问题写入知识库待补充队列（复用 QA 的沉淀机制）。
    """
    approval = state.get("approval") or {}
    escalate = approval.get("action") == "escalate"
    final_status = "escalated" if escalate else "closed"

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            await db.execute(
                text("UPDATE tickets SET status = :st, updated_at = NOW() WHERE id = :id"),
                {"st": final_status, "id": state.get("ticket_id")},
            )
            await db.commit()
    except Exception as e:
        logger.warning("aftersale.close_failed", error=str(e))

    summary = (
        f"工单 {state.get('ticket_id')} 处理完成：{state.get('ticket_type')}，"
        f"方案 {state.get('resolution')}，风控分 {state.get('risk_score')}。"
    )
    logger.info("aftersale.ticket_closed", ticket=state.get("ticket_id"), status=final_status)

    return {
        "closed": True,
        "structured_output": {
            "ticket_id": state.get("ticket_id"),
            "ticket_type": state.get("ticket_type"),
            "urgency": state.get("urgency"),
            "risk_score": state.get("risk_score"),
            "risk_reasons": state.get("risk_reasons") or [],
            "resolution": state.get("resolution"),
            "compensation": state.get("compensation"),
            "status": final_status,
            "buyer_reply": state.get("buyer_reply"),
            "amount": (state.get("order_context") or {}).get("amount"),
            "fallback_used": state.get("fallback_used", False),
        },
    }
