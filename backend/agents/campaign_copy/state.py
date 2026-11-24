# backend/agents/campaign_copy/state.py

from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel


class SellingPoint(BaseModel):
    """单个卖点"""
    point:      str    # 卖点本身
    evidence:   str    # 依据（评论原话 / 参数 / 检测项）
    priority:   int    # 1 最高


class ComplianceHit(BaseModel):
    """合规命中"""
    word:      str
    type:      str    # 极限词 / 虚假承诺 / 资质暗示
    position:  str    # 出现在哪段文案
    suggestion: str


class Variant(BaseModel):
    """文案版本"""
    name:        str    # 版本名，如「痛点型」「场景型」
    title:       str
    body:        str
    cta:         str    # 行动号召
    predicted_ctr: str  # 预估点击率描述（高/中/低 + 理由）


class ReviewDecision(BaseModel):
    """运营审核决策（interrupt 恢复时传入）"""
    action:     str         # "approve" / "modify" / "reject"
    variant:    Optional[int]  # 选定版本下标
    edits:      str         # 修改意见
    reviewer_id: str


class CampaignState(TypedDict):
    """营销文案生成 Agent 完整 State"""

    # ── 请求上下文 ──────────────────────────────────────────────
    messages:    Annotated[list[BaseMessage], add_messages]
    operator_id: str
    tenant_id:   str
    session_id:  str
    shop_id:     Optional[str]

    # ── 任务参数 ───────────────────────────────────────────────
    product_id:    str
    channel:       str    # title / detail_page / short_video / live_script / sms / feed
    audience_hint: Optional[str]   # 运营给的人群提示，如「25-35 岁通勤女性」

    # ── 素材 ───────────────────────────────────────────────────
    product_profile:  Optional[dict]   # 商品档案 + 历史转化
    audience_profile: Optional[dict]   # 人群画像
    selling_points:   list[dict]       # 卖点清单

    # ── 文案 ───────────────────────────────────────────────────
    copy_draft:       Optional[dict]
    seo_keywords:     list[str]
    compliance_hits:  list[dict]

    # ── 多版本 ─────────────────────────────────────────────────
    variants:         list[dict]
    selected_variant: Optional[int]

    # ── HitL 审核 ──────────────────────────────────────────────
    review_decision:  Optional[dict]
    draft_id:         Optional[str]
    saved:            bool

    # ── 降级标记 ───────────────────────────────────────────────
    fallback_used:     bool
    structured_output: Optional[dict]
