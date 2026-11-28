# backend/agents/cs_training/state.py

from enum import Enum
from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel


class TrainingStage(str, Enum):
    """陪练的四个阶段 + 结束态"""
    GREETING  = "greeting"    # 开场接待：确认需求、建立信任
    PRODUCT   = "product"     # 商品知识：参数、适配、库存
    OBJECTION = "objection"   # 异议处理：价格贵、质量疑虑、竞品对比
    CLOSING   = "closing"     # 催付成交：临门一脚、优惠说明
    FINISHED  = "finished"    # 结束，出报告


STAGE_ORDER = [
    TrainingStage.GREETING,
    TrainingStage.PRODUCT,
    TrainingStage.OBJECTION,
    TrainingStage.CLOSING,
    TrainingStage.FINISHED,
]

# 每个阶段至少进行几轮才允许推进
STAGE_MIN_ROUNDS = {
    TrainingStage.GREETING.value:  2,
    TrainingStage.PRODUCT.value:   3,
    TrainingStage.OBJECTION.value: 3,
    TrainingStage.CLOSING.value:   2,
}


class DualTrackScore(BaseModel):
    """单轮回复的双轨评分"""
    compliance_score: int    # 话术规范分 0~100（结构、信息准确、无违规承诺）
    empathy_score:    int    # 情绪安抚分 0~100（共情、语气、推进节奏）
    strengths:        list[str]
    improvements:     list[str]
    flags:            list[str]  # 严重问题标记，如「擅自承诺赔付」


class TrainingState(TypedDict):
    """客服话术陪练 Agent 完整 State"""

    # ── 请求上下文 ──────────────────────────────────────────────
    messages:        Annotated[list[BaseMessage], add_messages]
    operator_id:     str
    tenant_id:       str
    session_id:      str
    shop_id:         Optional[str]
    scene_type:      str          # 陪练场景：general / high_price / quality_complaint / logistics
    # 模式：drill = 模拟演练（造买家对话），inspect = 质检抽检（读真实会话）
    review_mode:     str
    # inspect 模式下要抽检的会话 ID；为空则用 session_id
    inspect_session_id: Optional[str]
    product_id:      Optional[str]

    # ── 上下文加载结果 ─────────────────────────────────────────
    existing_summary: Optional[str]
    product_brief:    Optional[str]   # 参与陪练的商品关键信息
    weak_points:      list[str]       # 该坐席历史薄弱项（来自上次报告）

    # ── 阶段机 ─────────────────────────────────────────────────
    current_stage:  str           # TrainingStage 值
    stage_round:    int           # 当前阶段已进行轮数
    total_round:    int           # 总轮数

    # ── 评估结果 ───────────────────────────────────────────────
    evaluations:      list[dict]  # 每轮的双轨评分
    latest_evaluation: Optional[dict]

    # ── 报告 ───────────────────────────────────────────────────
    report:            Optional[dict]
    report_saved:      bool
    overall_score:     int

    # ── 降级标记 ───────────────────────────────────────────────
    fallback_used:     bool
    structured_output: Optional[dict]
