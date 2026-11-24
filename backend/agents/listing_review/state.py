# backend/agents/listing_review/state.py

from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel


class ReviewPointResult(BaseModel):
    """单个合规检核点的判定结果"""
    point_id:          str
    point_desc:        str
    point_weight:      int
    passed:            bool
    evidence:          str   # passed=True 时填商品资料中的对应原文
    fix_suggestion:    str   # passed=False 时填整改建议


class DetailReviewResult(BaseModel):
    """详情页文案轨的审核结果（LLM 结构化输出）"""
    item_id:        str
    item_content:   str
    risk_score:     int          # 0~100，越高越危险
    full_weight:    int
    confidence:     float        # [0, 1]，低于 0.7 时标记需人工复核
    point_results:  list[ReviewPointResult]
    overall_comment: str


class RiskPoint(BaseModel):
    """单个高发风险点"""
    tag:          str            # 风险标签，如「极限词」「缺少3C认证」
    hit_count:    int
    total_count:  int
    item_nos:     list[int]      # 涉及的商品条目序号
    suggestion:   str            # 整改建议


class RiskReport(BaseModel):
    """风险归因报告（LLM 结构化输出）"""
    risk_points:     list[RiskPoint]
    overall_summary: str         # 整体结论，不超过 50 字


class ReviewerDecision(BaseModel):
    """审核员确认决策（interrupt 恢复时传入）"""
    action:        str           # "approve"（采纳 AI） / "modify"（改判） / "reject"（驳回）
    modifications: list[dict]    # [{item_id, new_risk_score, comment}, ...]
    reviewer_id:   str


class ListingReviewState(TypedDict):
    """商品上架合规审核 Agent 完整 State"""

    # ── 请求上下文 ──────────────────────────────────────────────
    messages:        Annotated[list[BaseMessage], add_messages]
    operator_id:     str
    tenant_id:       str
    session_id:      str
    shop_id:         Optional[str]
    batch_id:        str         # 上架批次 ID（listing_batches 表）
    submission_id:   str         # 商家提交单 ID（listing_submissions 表）
    doc_file_path:   str         # 商品资料包本地临时路径（Word / Excel）
    category:        Optional[str]  # 类目，决定加载哪套规则

    # ── 解析结果 ───────────────────────────────────────────────
    parsed_items: list[dict]     # 解析 + DB 合并后的完整待审条目列表

    # ── 三轨审核结果 ────────────────────────────────────────────
    title_results:     list[dict]   # 标题文案轨（规则 + 轻量 LLM）
    detail_results:    list[dict]   # 详情页文案轨（逐检核点评分）
    attribute_results: list[dict]   # 参数与资质一致性轨（精确比对 + LLM 复核）

    # ── 汇总预审结果 ───────────────────────────────────────────
    pre_review_summary: dict

    # ── 风险归因 ───────────────────────────────────────────────
    risk_points:         list[dict]
    risk_points_summary: str

    # ── Human-in-the-Loop ──────────────────────────────────────
    reviewer_notified:  bool
    reviewer_decision:  Optional[dict]

    # ── 最终结果 ───────────────────────────────────────────────
    final_results:     list[dict]
    published:         bool

    # ── 降级标记 ───────────────────────────────────────────────
    fallback_used:     bool
    structured_output: Optional[dict]
