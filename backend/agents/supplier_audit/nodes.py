# backend/agents/supplier_audit/nodes.py
#
# 供应商准入资质评估 Agent 的 8 个节点实现。
#
# 业务闭环：
#   供应商资料（营业执照 / 生产许可 / 质检报告 / 报价单）
#     → 上传对象存储 → 回读 → PDF 文本抽取 → 结构化字段抽取
#     → 六维并行评分 → 问题诊断 → 准入结论 → 落库
#
# 文件流转采用「前端上传 → MinIO → 后端下载」的生产架构，
# 本地开发模式下文件已在本地，上传/下载节点空跑（与原项目一致，保留扩展点）。

import asyncio
import json
import os
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from backend.agents.supplier_audit.prompts import (
    DIMENSION_PROMPT,
    DIMENSIONS,
    EXTRACT_PROMPT,
    ISSUE_PROMPT,
    SUMMARY_PROMPT,
)
from backend.agents.supplier_audit.state import SupplierAuditState
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()

MAX_TEXT_FOR_LLM = 8000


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
        logger.warning("supplier_audit.llm_failed", agent=agent_type, error=str(e))
        return {}


# ──────────────────────────────────────────────────────────────
# 节点 1：upload_docs — 上传到对象存储
# ──────────────────────────────────────────────────────────────

async def upload_docs_node(state: SupplierAuditState) -> dict:
    """
    生产架构：前端直传 MinIO，后端只存路径。
    本地开发模式：文件已在 doc_local_path，直接跳过。
    """
    local_path = state.get("doc_local_path")
    if state.get("doc_minio_path") or not local_path:
        logger.info("supplier_audit.upload_skip", reason="minio_path_exists_or_no_file")
        return {}

    # 预留：接入 MinIO SDK 时在此上传并回写 doc_minio_path
    logger.info(
        "supplier_audit.upload_skip",
        assessment_id=state.get("assessment_id"),
        reason="local_mode",
    )
    return {}


# ──────────────────────────────────────────────────────────────
# 节点 2：download_docs — 从对象存储回读
# ──────────────────────────────────────────────────────────────

async def download_docs_node(state: SupplierAuditState) -> dict:
    """本地模式下文件已就绪，无需下载。"""
    if state.get("doc_local_path") and os.path.exists(state["doc_local_path"]):
        logger.info("supplier_audit.download_skip", reason="local_file_exists")
        return {}
    logger.warning("supplier_audit.download_no_file", path=state.get("doc_local_path"))
    return {}


# ──────────────────────────────────────────────────────────────
# 节点 3：extract_text — PDF 文本抽取（双栏处理）
# ──────────────────────────────────────────────────────────────

def _sync_extract_text(pdf_path: str) -> dict:
    """
    用 PyMuPDF 抽取文本，处理双栏排版。

    供应商资料常见双栏（左侧证照信息、右侧检测项），按 x 坐标分栏后
    各自按 y 排序再拼接，避免读到「左1 右1 左2 右2」这种错行。
    """
    import fitz

    doc = fitz.open(pdf_path)
    page_count = len(doc)
    all_parts = []

    for page in doc:
        blocks = page.get_text("blocks")
        text_blocks = [b for b in blocks if b[6] == 0]
        if not text_blocks:
            continue  # 扫描件，跳过（生产环境应接 OCR）

        page_width = page.rect.width
        midpoint = page_width / 2
        left = [b for b in text_blocks if b[0] < midpoint - 20]
        right = [b for b in text_blocks if b[0] >= midpoint - 20]

        is_two_column = (
            len(left) >= 2 and len(right) >= 2
            and len(right) / max(len(text_blocks), 1) > 0.3
        )
        if is_two_column:
            page_text = (
                "\n".join(b[4].strip() for b in sorted(left, key=lambda b: b[1]) if b[4].strip())
                + "\n"
                + "\n".join(b[4].strip() for b in sorted(right, key=lambda b: b[1]) if b[4].strip())
            )
        else:
            page_text = "\n".join(
                b[4].strip() for b in sorted(text_blocks, key=lambda b: b[1]) if b[4].strip()
            )
        all_parts.append(page_text)

    doc.close()
    return {
        "raw_text": "\n\n---PAGE BREAK---\n\n".join(all_parts),
        "page_count": page_count,
    }


async def extract_text_node(state: SupplierAuditState) -> dict:
    pdf_path = state.get("doc_local_path") or ""
    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, _sync_extract_text, pdf_path)
        raw_text = result["raw_text"]
        if len(raw_text.strip()) < 200:
            logger.warning("supplier_audit.text_too_short", length=len(raw_text.strip()))
        logger.info(
            "supplier_audit.extract_text_done",
            pages=result["page_count"],
            chars=len(raw_text),
        )
        return {"extracted_text": raw_text}
    except Exception as e:
        logger.error("supplier_audit.extract_text_failed", error=str(e))
        # 不抛异常：后续节点用空文本走降级，保证用户能拿到「资料不可读」的结论
        return {"extracted_text": "", "fallback_used": True}


# ──────────────────────────────────────────────────────────────
# 节点 4：extract_structured — LLM 结构化字段抽取
# ──────────────────────────────────────────────────────────────

async def extract_structured_node(state: SupplierAuditState) -> dict:
    raw_text = state.get("extracted_text") or ""
    if not raw_text.strip():
        logger.warning("supplier_audit.no_text_for_extraction")
        return {
            "structured_data": {"missing_documents": ["全部资料不可读取"]},
            "fallback_used": True,
        }

    data = await _llm_json("supplier", EXTRACT_PROMPT.format(
        text=raw_text[:MAX_TEXT_FOR_LLM],
    ))

    if not data:
        # 降级：正则兜底抽取统一社会信用代码与证照编号
        credit = re.search(r"[0-9A-HJ-NPQRTUWXY]{18}", raw_text)
        data = {
            "supplier_name": state.get("supplier_name"),
            "business_license": {"credit_code": credit.group(0) if credit else None},
            "missing_documents": ["结构化抽取失败，需人工核对资料"],
        }
        logger.warning("supplier_audit.extract_structured_fallback")

    supplier_name = data.get("supplier_name") or state.get("supplier_name")
    logger.info(
        "supplier_audit.structured_done",
        supplier=supplier_name,
        missing=len(data.get("missing_documents") or []),
    )
    return {
        "structured_data": data,
        "supplier_name": supplier_name,
        "fallback_used": state.get("fallback_used", False) or not bool(data),
    }


# ──────────────────────────────────────────────────────────────
# 节点 5：run_six_dimensions — 六维并行评分
# ──────────────────────────────────────────────────────────────

async def _score_one_dimension(dim: dict, structured: dict) -> dict:
    data = await _llm_json("supplier", DIMENSION_PROMPT.format(
        dim_name=dim["name"],
        dim_desc=dim["desc"],
        structured=json.dumps(structured, ensure_ascii=False)[:4000],
    ))

    if not data:
        return {
            "key": dim["key"], "name": dim["name"], "weight": dim["weight"],
            "score": 0, "reason": "评估失败，按 0 分处理并转人工",
            "evidence": "资料未提供",
        }

    score = int(data.get("score", 0) or 0)
    return {
        "key": dim["key"],
        "name": dim["name"],
        "weight": dim["weight"],
        "score": max(0, min(100, score)),
        "reason": str(data.get("reason", ""))[:300],
        "evidence": str(data.get("evidence", ""))[:300],
    }


async def run_six_dimensions_node(state: SupplierAuditState) -> dict:
    """
    六个维度并行评分，任一维度失败给 0 分并标记转人工，
    不影响其它维度（避免整体评估因为一次超时全部失败）。
    """
    structured = state.get("structured_data") or {}
    results = await asyncio.gather(
        *[_score_one_dimension(d, structured) for d in DIMENSIONS],
        return_exceptions=True,
    )

    scores = []
    for dim, res in zip(DIMENSIONS, results):
        if isinstance(res, Exception):
            logger.warning("supplier_audit.dimension_failed", dim=dim["key"], error=str(res))
            scores.append({
                "key": dim["key"], "name": dim["name"], "weight": dim["weight"],
                "score": 0, "reason": "维度评估异常", "evidence": "资料未提供",
            })
        else:
            scores.append(res)

    weighted = round(sum(s["score"] * s["weight"] for s in scores) / 100, 1)
    logger.info(
        "supplier_audit.dimensions_done",
        scores={s["key"]: s["score"] for s in scores},
        weighted=weighted,
    )
    return {"scores": scores, "structured_output": {"weighted_score": weighted}}


# ──────────────────────────────────────────────────────────────
# 节点 6：diagnose_issues — 问题诊断
# ──────────────────────────────────────────────────────────────

async def diagnose_issues_node(state: SupplierAuditState) -> dict:
    scores = state.get("scores") or []
    structured = state.get("structured_data") or {}

    data = await _llm_json("supplier", ISSUE_PROMPT.format(
        scores=json.dumps(scores, ensure_ascii=False),
        structured=json.dumps(structured, ensure_ascii=False)[:4000],
    ), temperature=0.1)

    issues = data.get("issues") or []
    if not issues:
        # 降级：按低分维度生成问题
        issues = [
            {
                "level": "major" if s["score"] < 60 else "minor",
                "dimension": s["name"],
                "issue": f"{s['name']}得分偏低（{s['score']}）：{s['reason']}",
                "fix": "要求供应商补充对应材料后复审",
            }
            for s in scores if s["score"] < 75
        ]

    level_order = {"blocker": 0, "major": 1, "minor": 2}
    issues.sort(key=lambda x: level_order.get(x.get("level", "minor"), 3))

    logger.info(
        "supplier_audit.issues_done",
        total=len(issues),
        blockers=sum(1 for i in issues if i.get("level") == "blocker"),
    )
    return {"issues": issues}


# ──────────────────────────────────────────────────────────────
# 节点 7：generate_summary — 准入结论
# ──────────────────────────────────────────────────────────────

async def generate_summary_node(state: SupplierAuditState) -> dict:
    scores = state.get("scores") or []
    issues = state.get("issues") or []
    weighted = round(sum(s["score"] * s["weight"] for s in scores) / 100, 1)

    data = await _llm_json("supplier", SUMMARY_PROMPT.format(
        supplier_name=state.get("supplier_name") or "未识别",
        weighted_score=weighted,
        scores=json.dumps(scores, ensure_ascii=False),
        issues=json.dumps(issues, ensure_ascii=False),
        pass_line=settings.supplier_pass_threshold,
        reject_line=settings.supplier_reject_threshold,
    ), temperature=0.1)

    has_blocker = any(i.get("level") == "blocker" for i in issues)

    if not data:
        # 规则兜底
        if weighted >= settings.supplier_pass_threshold and not has_blocker:
            verdict = "pass"
        elif weighted >= settings.supplier_reject_threshold:
            verdict = "conditional"
        else:
            verdict = "reject"
        data = {
            "verdict": verdict,
            "weighted_score": int(weighted),
            "headline": f"加权 {weighted} 分，结论：{_verdict_cn(verdict)}",
            "conditions": [i["fix"] for i in issues if i.get("level") == "blocker"][:3],
            "next_action": "按问题清单要求供应商补齐材料",
        }

    # 规则与模型结论冲突时以更严格的为准（风控优先）
    verdict = data.get("verdict", "conditional")
    if has_blocker and verdict == "pass":
        verdict = "conditional"
        logger.info("supplier_audit.verdict_downgraded", reason="has_blocker")
    data["verdict"] = verdict
    data["weighted_score"] = int(data.get("weighted_score", weighted) or weighted)

    logger.info(
        "supplier_audit.summary_done",
        verdict=verdict,
        score=data["weighted_score"],
    )
    return {"summary": data, "structured_output": {**data, "scores": scores, "issues": issues}}


def _verdict_cn(verdict: str) -> str:
    return {"pass": "通过", "conditional": "条件通过", "reject": "拒绝"}.get(verdict, "待定")


# ──────────────────────────────────────────────────────────────
# 节点 8：save_assessment — 落库
# ──────────────────────────────────────────────────────────────

async def save_assessment_node(state: SupplierAuditState) -> dict:
    summary = state.get("summary") or {}
    scores = state.get("scores") or []
    issues = state.get("issues") or []
    structured = state.get("structured_data") or {}

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            exists = (
                await db.execute(
                    text("SELECT id FROM supplier_assessments WHERE id = :id"),
                    {"id": state.get("assessment_id")},
                )
            ).fetchone()

            payload = {
                "structured": json.dumps(structured, ensure_ascii=False),
                "scores": json.dumps(scores, ensure_ascii=False),
                "issues": json.dumps(issues, ensure_ascii=False),
                "summary": json.dumps(summary, ensure_ascii=False),
                "verdict": summary.get("verdict"),
                "supplier": state.get("supplier_name"),
            }

            if exists:
                await db.execute(
                    text(
                        "UPDATE supplier_assessments SET structured_data = CAST(:structured AS JSONB), "
                        "scores = CAST(:scores AS JSONB), issues = CAST(:issues AS JSONB), "
                        "summary = CAST(:summary AS JSONB), verdict = :verdict, "
                        "supplier_name = COALESCE(:supplier, supplier_name), "
                        "status = 'done', updated_at = NOW() WHERE id = :id"
                    ),
                    {**payload, "id": state.get("assessment_id")},
                )
            else:
                await db.execute(
                    text(
                        "INSERT INTO supplier_assessments "
                        "(tenant_id, operator_id, supplier_name, doc_minio_path, structured_data, "
                        " scores, issues, summary, verdict, status) VALUES "
                        "(:tid, :op, :supplier, :path, CAST(:structured AS JSONB), CAST(:scores AS JSONB), "
                        " CAST(:issues AS JSONB), CAST(:summary AS JSONB), :verdict, 'done')"
                    ),
                    {
                        "tid": state.get("tenant_id", settings.default_tenant_id),
                        "op": state.get("operator_id"),
                        "path": state.get("doc_minio_path") or state.get("doc_local_path") or "",
                        **payload,
                    },
                )
            await db.commit()
    except Exception as e:
        logger.warning("supplier_audit.save_failed", error=str(e))

    content = (
        f"供应商「{state.get('supplier_name') or '未识别'}」准入评估完成："
        f"{summary.get('headline', _verdict_cn(summary.get('verdict', '')))}。\n"
        f"加权得分：{summary.get('weighted_score', 0)} / 100\n"
        f"下一步：{summary.get('next_action', '按要求补充材料')}"
    )
    if issues:
        content += "\n\n问题清单：\n" + "\n".join(
            f"- [{i.get('level')}] {i.get('dimension')}：{i.get('issue')}"
            for i in issues[:5]
        )

    logger.info("supplier_audit.saved", assessment=state.get("assessment_id"))
    return {
        "messages": [AIMessage(content=content)],
        "structured_output": {
            **summary,
            "scores": scores,
            "issues": issues,
            "supplier_name": state.get("supplier_name"),
            "fallback_used": state.get("fallback_used", False),
        },
    }
