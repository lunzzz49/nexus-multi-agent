# backend/agents/aftersale_ticket/state.py

from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel


class RiskAssessment(BaseModel):
    """风控评估结果"""
    risk_score:  int          # 0~100，越高越可疑
    reasons:     list[str]    # 命中的风控规则
    action:      str          # "auto"（可自动处理） / "approve_needed"（需人工审批） / "escalate"（升级主管）


class ResolutionProposal(BaseModel):
    """处置方案"""
    resolution:   str        # refund_only / return_refund / exchange / reship / coupon / reject
    reason:       str        # 依据（引用政策条款）
    compensation: Optional[str]  # 补偿方案（如 10 元无门槛券）
    note:         str        # 给买家看的说明
    confidence:   float      # [0, 1]


class ApprovalDecision(BaseModel):
    """运营审批决策（interrupt 恢复时传入）"""
    action:      str          # "approve" / "modify" / "escalate"
    resolution:  Optional[str]
    note:        str
    approver_id: str


class AfterSaleState(TypedDict):
    """售后工单处置 Agent 完整 State"""

    # ── 请求上下文 ──────────────────────────────────────────────
    messages:        Annotated[list[BaseMessage], add_messages]
    operator_id:     str
    tenant_id:       str
    session_id:      str
    shop_id:         Optional[str]

    # ── 工单 ───────────────────────────────────────────────────
    ticket_id:   str
    ticket_text: str          # 买家原始描述
    order_no:    Optional[str]

    # ── 分类结果 ───────────────────────────────────────────────
    ticket_type: str          # refund_only / return_refund / exchange / logistics / quality / other
    urgency:     str          # low / normal / high / critical
    classify_reason: str

    # ── 订单上下文 ─────────────────────────────────────────────
    order_context: Optional[dict]   # 订单、SKU、物流、历史工单统计

    # ── 政策检索 ───────────────────────────────────────────────
    policy_chunks: list[dict]

    # ── 风控 ───────────────────────────────────────────────────
    risk_score:   int
    risk_reasons: list[str]
    risk_action:  str

    # ── 处置方案 ───────────────────────────────────────────────
    resolution:      Optional[str]
    resolution_note: Optional[str]
    compensation:    Optional[str]
    proposal_confidence: float

    # ── HitL 审批 ──────────────────────────────────────────────
    approval:         Optional[dict]
    action_executed:  bool
    action_payload:   Optional[dict]

    # ── 收尾 ───────────────────────────────────────────────────
    buyer_reply:       str
    closed:            bool

    # ── 降级标记 ───────────────────────────────────────────────
    fallback_used:     bool
    structured_output: Optional[dict]
