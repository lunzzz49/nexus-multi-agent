# backend/agents/supplier_audit/state.py

from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field


class DimensionScore(BaseModel):
    """供应商单个评估维度的得分"""
    key:        str    # 维度键，如 "subject"
    name:       str    # 维度名，如 "主体资质"
    weight:     int    # 权重（总和 100）
    score:      int    # 得分 0~100
    reason:     str    # 给分依据（必须引用材料原文或明确说明缺失）
    evidence:   str    # 材料中的关键原文片段


class SupplierIssue(BaseModel):
    """单条资质问题"""
    level:       str    # "blocker"（阻断） / "major"（重要） / "minor"（次要）
    dimension:   str
    issue:       str
    fix:         str    # 整改动作


class SupplierSummary(BaseModel):
    """准入结论"""
    verdict:        str    # "pass" / "conditional" / "reject"
    weighted_score: int
    headline:       str    # 一句话结论
    conditions:     list[str]  # 条件通过时必填的整改项
    next_action:    str    # 建议下一步动作


class SupplierAuditState(TypedDict):
    """供应商准入资质评估 Agent 完整 State"""

    # ── 请求上下文 ──────────────────────────────────────────────
    messages:        Annotated[list[BaseMessage], add_messages]
    operator_id:     str
    tenant_id:       str
    session_id:      str
    assessment_id:   str          # supplier_assessments 表主键
    supplier_name:   Optional[str]

    # ── 文件流转 ───────────────────────────────────────────────
    doc_local_path:  str          # 本地待上传路径
    doc_minio_path:  Optional[str]  # MinIO 对象路径

    # ── 解析结果 ───────────────────────────────────────────────
    extracted_text:  Optional[str]   # PDF 抽取的纯文本
    structured_data: Optional[dict]  # 结构化字段（主体/证照/检测项/产能/报价）

    # ── 评估结果 ───────────────────────────────────────────────
    scores:   list[dict]         # 六维得分明细
    issues:   list[dict]         # 问题清单
    summary:  Optional[dict]     # 结论

    # ── 降级标记 ───────────────────────────────────────────────
    fallback_used:     bool
    structured_output: Optional[dict]
