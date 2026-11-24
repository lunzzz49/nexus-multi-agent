# backend/agents/listing_review/nodes.py
#
# 商品上架合规审核 Agent 的 9 个节点实现。
#
# 业务闭环：
#   商家提交商品资料包（Word/Excel）
#     → 解析条目 + 加载类目规则
#     → 三轨并行审核（标题 / 详情 / 参数资质）
#     → 汇总风险分 + 归因
#     → 通知运营 → 审核员复核（HitL）
#     → 应用复核结论 → 回写商品状态（准予上架 / 打回整改）

import asyncio
import json
import re
from typing import Any, Optional

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from backend.agents.listing_review.prompts import (
    ATTRIBUTE_TRACK_PROMPT,
    DETAIL_TRACK_PROMPT,
    NOTIFY_OPERATOR_PROMPT,
    REVIEWER_DISPLAY_PROMPT,
    RISK_ANALYSIS_PROMPT,
    TITLE_TRACK_PROMPT,
)
from backend.agents.listing_review.state import ListingReviewState
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()

RISK_THRESHOLD = settings.compliance_risk_threshold  # 超过该分数必须人工复核
LOW_CONFIDENCE = 0.70                                 # 低于该置信度标记人工必看

# 内置违禁词兜底（知识库不可用时不至于完全失守）
_FALLBACK_BANNED = {
    "极限词": ["最", "第一", "顶级", "极致", "国家级", "绝无仅有", "100%", "永久", "万能", "唯一"],
    "虚假承诺": ["根治", "立刻见效", "永不", "终身免费", "无毒无害", "零风险"],
    "资质暗示": ["医用", "药用", "治疗", "疗效", "处方"],
}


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
    """从 LLM 输出里抠出第一个完整 JSON 对象，失败返回空 dict。"""
    raw = raw.strip()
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
    """调用大模型并解析 JSON，失败返回空 dict（由调用方降级）。"""
    try:
        llm = get_llm(agent_type, temperature=temperature)
        resp = await llm.ainvoke([HumanMessage(content=prompt)])
        return _extract_json(_msg_text(resp))
    except Exception as e:
        logger.warning("listing_review.llm_json_failed", agent=agent_type, error=str(e))
        return {}


def _sync_parse_package(path: str) -> list[dict]:
    """
    解析商家提交的商品资料包。

    约定格式（Word）：每个商品以「商品N」开头，下面用「标题：」「详情：」「参数：」「资质：」
    这类标签行给出各字段。解析成条目列表，供三轨审核使用。
    """
    items: list[dict] = []
    try:
        from docx import Document

        doc = Document(path)
        blocks: list[list[str]] = []
        current: list[str] = []
        for para in doc.paragraphs:
            line = para.text.strip()
            if not line:
                continue
            if re.match(r"^商品\s*\d+", line):
                if current:
                    blocks.append(current)
                current = [line]
            elif current:
                current.append(line)
        if current:
            blocks.append(current)

        for idx, block in enumerate(blocks, start=1):
            body = "\n".join(block)
            title = _pick_field(block, ("标题", "商品标题", "名称"))
            detail = _pick_field(block, ("详情", "卖点", "描述"))
            attrs = _pick_field(block, ("参数", "规格", "属性"))
            qual = _pick_field(block, ("资质", "认证", "报告"))

            base = {"item_no": idx, "raw": body, "title": title,
                    "detail": detail, "attributes": attrs, "qualifications": qual}
            if title:
                items.append({**base, "check_type": "title", "content": title})
            if detail:
                items.append({**base, "check_type": "detail", "content": detail})
            if attrs or qual:
                items.append({**base, "check_type": "attribute",
                              "content": f"参数：{attrs}\n凭证：{qual}"})
    except Exception as e:
        logger.warning("listing_review.parse_doc_failed", error=str(e))
    return items


def _pick_field(block: list[str], names: tuple[str, ...]) -> str:
    """从段落块中提取「标签：值」形式的内容。"""
    for line in block:
        for name in names:
            m = re.match(rf"^{name}\s*[：:]\s*(.+)$", line)
            if m:
                return m.group(1).strip()
    return ""


# ──────────────────────────────────────────────────────────────
# 节点 1：parse_listing_doc — 解析商品资料包
# ──────────────────────────────────────────────────────────────

async def parse_listing_doc_node(state: ListingReviewState) -> dict:
    """
    把商家提交的资料包解析成待审条目。
    解析不出来时回退到 DB 里已登记的 listing_items，保证流程不断。
    """
    doc_path = state.get("doc_file_path") or ""
    parsed: list[dict] = []

    if doc_path:
        loop = asyncio.get_running_loop()
        parsed = await loop.run_in_executor(None, _sync_parse_package, doc_path)

    if not parsed:
        try:
            from backend.dependencies import AsyncSessionLocal

            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        text(
                            "SELECT id, item_no, check_type, content, expected, weight, rule_tag "
                            "FROM listing_items WHERE batch_id = :bid ORDER BY item_no"
                        ),
                        {"bid": state.get("batch_id")},
                    )
                ).fetchall()
                parsed = [
                    {
                        "item_id": str(r[0]),
                        "item_no": r[1],
                        "check_type": r[2],
                        "content": r[3],
                        "expected": r[4],
                        "weight": r[5],
                        "rule_tag": r[6],
                    }
                    for r in rows
                ]
        except Exception as e:
            logger.warning("listing_review.load_items_failed", error=str(e))

    for i, item in enumerate(parsed, start=1):
        item.setdefault("item_no", i)
        item.setdefault("weight", 10)
        item.setdefault("check_type", "detail")

    # ── 回填 DB 中的 item_id ──────────────────────────────────
    # 从 Word 解析出的条目没有主键，需要按 (item_no, check_type) 对上批次里已登记的条目，
    # 否则后续复核结果无法写回 listing_reviews。
    if parsed and any(not item.get("item_id") for item in parsed):
        try:
            from backend.dependencies import AsyncSessionLocal

            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        text(
                            "SELECT id, item_no, check_type FROM listing_items "
                            "WHERE batch_id = :bid"
                        ),
                        {"bid": state.get("batch_id")},
                    )
                ).fetchall()
                mapping = {(r[1], r[2]): str(r[0]) for r in rows}

                # 若批次里还没有条目（纯上传场景），把解析结果登记进去
                if not mapping:
                    for item in parsed:
                        new_id = (
                            await db.execute(
                                text(
                                    "INSERT INTO listing_items "
                                    "(tenant_id, batch_id, item_no, check_type, content, weight) "
                                    "VALUES (:t, :b, :no, :ct, :c, :w) RETURNING id"
                                ),
                                {
                                    "t": state.get("tenant_id", settings.default_tenant_id),
                                    "b": state.get("batch_id"),
                                    "no": item.get("item_no"),
                                    "ct": item.get("check_type"),
                                    "c": item.get("content", "")[:4000],
                                    "w": item.get("weight", 10),
                                },
                            )
                        ).fetchone()
                        if new_id:
                            item["item_id"] = str(new_id[0])
                    await db.commit()
                else:
                    for item in parsed:
                        key = (item.get("item_no"), item.get("check_type"))
                        if not item.get("item_id") and key in mapping:
                            item["item_id"] = mapping[key]
        except Exception as e:
            logger.warning("listing_review.link_items_failed", error=str(e))

    logger.info(
        "listing_review.parsed",
        count=len(parsed),
        linked=sum(1 for i in parsed if i.get("item_id")),
        source="doc" if doc_path else "db",
    )
    return {"parsed_items": parsed}


# ──────────────────────────────────────────────────────────────
# 节点 2：load_category_rules — 加载类目规则与检核点
# ──────────────────────────────────────────────────────────────

async def load_category_rules_node(state: ListingReviewState) -> dict:
    """
    为每个条目补齐检核点与规则片段。
    规则优先从知识库检索（类目规范文档），检索不到用内置违禁词兜底。
    """
    items = state.get("parsed_items") or []
    if not items:
        return {"parsed_items": []}

    # ── 从 DB 读检核点 ────────────────────────────────────────
    checkpoints_map: dict[str, list[dict]] = {}
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT item_id, id, point_desc, point_weight "
                        "FROM review_checkpoints WHERE is_active = TRUE"
                    )
                )
            ).fetchall()
            for r in rows:
                checkpoints_map.setdefault(str(r[0]), []).append({
                    "point_id": str(r[1]),
                    "point_desc": r[2],
                    "point_weight": r[3],
                })
    except Exception as e:
        logger.warning("listing_review.load_checkpoints_failed", error=str(e))

    # ── 从知识库检索类目规则 ──────────────────────────────────
    rules_text = ""
    try:
        loop = asyncio.get_running_loop()
        from backend.core.reranker import retrieve

        category = state.get("category") or settings.default_category
        docs, _ = await loop.run_in_executor(
            None,
            lambda: retrieve(
                query=f"{category} 类目 商品发布 违规 审核规则",
                tenant_id=state.get("tenant_id", settings.default_tenant_id),
                shop_id=None,
                recall_top_k=8,
                rerank_top_k=3,
            ),
        )
        rules_text = "\n".join(d.content for d in docs)[:3000]
    except Exception as e:
        logger.warning("listing_review.retrieve_rules_failed", error=str(e))

    if not rules_text:
        rules_text = "\n".join(
            f"{k}：" + "、".join(v) for k, v in _FALLBACK_BANNED.items()
        )

    enriched = []
    for item in items:
        cp = checkpoints_map.get(str(item.get("item_id")), [])
        if not cp:
            cp = [{
                "point_id": f"default-{item.get('item_no')}",
                "point_desc": "文案真实、无违禁表述、参数与凭证一致",
                "point_weight": item.get("weight", 10),
            }]
        enriched.append({**item, "checkpoints": cp, "rules": rules_text})

    logger.info(
        "listing_review.rules_loaded",
        items=len(enriched),
        total_checkpoints=sum(len(i["checkpoints"]) for i in enriched),
        rule_chars=len(rules_text),
    )
    return {"parsed_items": enriched}


# ──────────────────────────────────────────────────────────────
# 节点 3：run_three_tracks — 三轨并行审核
# ──────────────────────────────────────────────────────────────

async def _run_title_track(items: list[dict]) -> list[dict]:
    """标题轨：先用规则扫违禁词，命中严重词直接给高分风险，再让 LLM 补充判断。"""
    results = []
    for item in items:
        content = item.get("content", "")
        hits = []
        for vtype, words in _FALLBACK_BANNED.items():
            for w in words:
                if w in content:
                    hits.append({"word": w, "type": vtype, "suggestion": f"删除「{w}」"})

        rule_score = min(100, len(hits) * 25)
        if hits and rule_score >= 50:
            results.append({
                "item_id": item.get("item_id"),
                "item_no": item.get("item_no"),
                "risk_score": rule_score,
                "confidence": 0.95,
                "violations": hits,
                "comment": f"规则命中 {len(hits)} 处违禁表述",
            })
            continue

        data = await _llm_json("listing_text", TITLE_TRACK_PROMPT.format(
            title=content,
            category=settings.default_category,
            rules=item.get("rules", "")[:2000],
        ))
        violations = data.get("violations") or hits
        score = int(data.get("risk_score", rule_score) or rule_score)
        results.append({
            "item_id": item.get("item_id"),
            "item_no": item.get("item_no"),
            "risk_score": max(0, min(100, score)),
            "confidence": 0.85 if data else 0.5,
            "violations": violations,
            "comment": data.get("comment", "规则初判完成"),
        })
    return results


async def _review_one_detail(item: dict) -> dict:
    """详情页轨：逐检核点评分。"""
    cps = item.get("checkpoints") or []
    cp_text = "\n".join(
        f"- {c['point_id']}｜{c['point_desc']}（{c['point_weight']}分）" for c in cps
    )
    data = await _llm_json("listing_text", DETAIL_TRACK_PROMPT.format(
        item_no=item.get("item_no"),
        item_id=item.get("item_id") or f"tmp-{item.get('item_no')}",
        content=item.get("content", ""),
        checkpoints=cp_text,
        rules=item.get("rules", "")[:2000],
    ))

    point_results = data.get("point_results") or []
    if not point_results:
        # LLM 失败：全部标为待人工确认，风险分给中位值
        point_results = [
            {
                "point_id": c["point_id"],
                "point_desc": c["point_desc"],
                "point_weight": c["point_weight"],
                "passed": False,
                "evidence": "",
                "fix_suggestion": "AI 判定失败，需人工确认",
            }
            for c in cps
        ]

    total_weight = sum(c["point_weight"] for c in cps) or 1
    lost = sum(
        p.get("point_weight", 0)
        for p in point_results
        if not p.get("passed", False)
    )
    score = int(round(lost / total_weight * 100)) if lost else int(data.get("risk_score", 0) or 0)

    return {
        "item_id": item.get("item_id"),
        "item_no": item.get("item_no"),
        "risk_score": max(0, min(100, score)),
        "confidence": float(data.get("confidence", 0.5) or 0.5),
        "point_results": point_results,
        "comment": data.get("overall_comment", ""),
    }


async def _run_detail_track(items: list[dict]) -> list[dict]:
    """详情页轨：条目间并发，降低整体耗时。"""
    if not items:
        return []
    return list(await asyncio.gather(*[_review_one_detail(i) for i in items]))


async def _run_attribute_track(items: list[dict]) -> list[dict]:
    """参数资质轨：核对自洽性与凭证覆盖。"""
    results = []
    for item in items:
        data = await _llm_json("listing_attr", ATTRIBUTE_TRACK_PROMPT.format(
            item_no=item.get("item_no"),
            content=item.get("content", ""),
            attributes=item.get("content", ""),
            qualifications=item.get("expected", "") or "（资料未提供凭证）",
        ))
        issues = data.get("issues") or []
        if not data:
            issues = [{
                "field": "整体", "problem": "缺失",
                "detail": "AI 未能完成核对", "suggestion": "人工核对参数与资质",
            }]
        results.append({
            "item_id": item.get("item_id"),
            "item_no": item.get("item_no"),
            "risk_score": max(0, min(100, int(data.get("risk_score", 50) or 50))),
            "confidence": float(data.get("confidence", 0.5) or 0.5),
            "issues": issues,
            "comment": data.get("comment", ""),
        })
    return results


async def run_three_tracks_node(state: ListingReviewState) -> dict:
    """
    三轨并行审核。任一轨异常不影响另外两轨（各自兜底）。
    """
    items = state.get("parsed_items") or []
    title_items = [i for i in items if i.get("check_type") == "title"]
    detail_items = [i for i in items if i.get("check_type") == "detail"]
    attr_items = [i for i in items if i.get("check_type") == "attribute"]

    title_task = _run_title_track(title_items)
    detail_task = _run_detail_track(detail_items)
    attr_task = _run_attribute_track(attr_items)

    try:
        title_res, detail_res, attr_res = await asyncio.gather(
            title_task, detail_task, attr_task, return_exceptions=True
        )
    except Exception as e:
        logger.error("listing_review.tracks_failed", error=str(e))
        title_res, detail_res, attr_res = [], [], []

    def _safe(v) -> list:
        return v if isinstance(v, list) else []

    logger.info(
        "listing_review.tracks_done",
        title=len(_safe(title_res)),
        detail=len(_safe(detail_res)),
        attribute=len(_safe(attr_res)),
    )
    return {
        "title_results": _safe(title_res),
        "detail_results": _safe(detail_res),
        "attribute_results": _safe(attr_res),
    }


# ──────────────────────────────────────────────────────────────
# 节点 4：aggregate_findings — 汇总三轨结果
# ──────────────────────────────────────────────────────────────

async def aggregate_findings_node(state: ListingReviewState) -> dict:
    """
    把三轨结果按条目合并，算出总分风险分与需要人工复核的条目。
    风险分取「该条目各轨最高分」，避免一轨通过就掩盖另一轨的严重问题。
    """
    by_item: dict[str, dict] = {}

    def _merge(rows: list[dict], track: str):
        for r in rows or []:
            key = str(r.get("item_id") or f"no-{r.get('item_no')}")
            entry = by_item.setdefault(key, {
                "item_id": r.get("item_id"),
                "item_no": r.get("item_no"),
                "tracks": {},
                "risk_score": 0,
                "confidence": 1.0,
                "needs_review": False,
            })
            entry["tracks"][track] = r
            entry["risk_score"] = max(entry["risk_score"], int(r.get("risk_score", 0) or 0))
            entry["confidence"] = min(entry["confidence"], float(r.get("confidence", 1.0) or 1.0))
            if r.get("confidence", 1.0) < LOW_CONFIDENCE:
                entry["needs_review"] = True

    _merge(state.get("title_results"), "title")
    _merge(state.get("detail_results"), "detail")
    _merge(state.get("attribute_results"), "attribute")

    items = sorted(by_item.values(), key=lambda x: x["risk_score"], reverse=True)
    for it in items:
        if it["risk_score"] >= RISK_THRESHOLD:
            it["needs_review"] = True

    total = len(items)
    avg = round(sum(i["risk_score"] for i in items) / total, 1) if total else 0.0
    blocking = [i for i in items if i["risk_score"] >= RISK_THRESHOLD]
    review_needed = [i for i in items if i["needs_review"]]

    summary = {
        "total_items": total,
        "avg_risk_score": avg,
        "max_risk_score": max((i["risk_score"] for i in items), default=0),
        "blocking_count": len(blocking),
        "needs_review_count": len(review_needed),
        "verdict": (
            "block" if blocking else
            "manual_review" if review_needed else
            "pass"
        ),
        "by_item": items,
    }

    logger.info(
        "listing_review.aggregated",
        total=total, avg=avg, blocking=len(blocking), verdict=summary["verdict"],
    )
    return {"pre_review_summary": summary}


# ──────────────────────────────────────────────────────────────
# 节点 5：analyze_risk_root — 风险归因
# ──────────────────────────────────────────────────────────────

async def analyze_risk_root_node(state: ListingReviewState) -> dict:
    """
    把逐条结果交给 LLM 做归因：这家店最高发的违规类型是什么、该怎么批量修。
    """
    summary = state.get("pre_review_summary") or {}
    items = summary.get("by_item") or []

    compact = []
    for it in items[:20]:
        detail = it["tracks"].get("detail", {})
        title = it["tracks"].get("title", {})
        attr = it["tracks"].get("attribute", {})
        compact.append({
            "item_no": it.get("item_no"),
            "risk_score": it.get("risk_score"),
            "title_violations": [v.get("type") for v in title.get("violations", [])],
            "detail_failed": [
                p.get("point_desc") for p in detail.get("point_results", [])
                if not p.get("passed")
            ],
            "attr_issues": [i.get("problem") for i in attr.get("issues", [])],
        })

    data = await _llm_json("listing_text", RISK_ANALYSIS_PROMPT.format(
        results=json.dumps(compact, ensure_ascii=False, indent=1),
    ), temperature=0.2)

    risk_points = data.get("risk_points")
    overall = data.get("overall_summary", "")

    if not risk_points:
        # 降级：按轨统计命中数，自己算归因
        counter: dict[str, list[int]] = {}
        for it in items:
            for v in it["tracks"].get("title", {}).get("violations", []):
                counter.setdefault(v.get("type", "标题违规"), []).append(it.get("item_no"))
            for p in it["tracks"].get("detail", {}).get("point_results", []):
                if not p.get("passed"):
                    counter.setdefault(p.get("point_desc", "详情缺失"), []).append(it.get("item_no"))
        risk_points = [
            {
                "tag": tag,
                "hit_count": len(set(nos)),
                "total_count": len(items),
                "item_nos": sorted({n for n in nos if n is not None}),
                "suggestion": f"针对「{tag}」建立统一话术/模板，提交前自检",
            }
            for tag, nos in sorted(counter.items(), key=lambda x: len(x[1]), reverse=True)[:5]
        ]
        overall = overall or "按规则命中统计生成的风险归因"

    logger.info("listing_review.risk_analyzed", points=len(risk_points))
    return {
        "risk_points": risk_points,
        "risk_points_summary": overall,
        "fallback_used": not bool(data),
    }


# ──────────────────────────────────────────────────────────────
# 节点 6：notify_operator — 通知运营
# ──────────────────────────────────────────────────────────────

async def notify_operator_node(state: ListingReviewState) -> dict:
    """
    生成通知文案并更新提交单状态为 pending_review。
    通知本身走站内信/日志，不做外部推送（避免演示环境误发）。
    """
    summary = state.get("pre_review_summary") or {}
    risk_summary = state.get("risk_points_summary") or ""

    prompt = NOTIFY_OPERATOR_PROMPT.format(
        submission_id=state.get("submission_id", ""),
        risk_score=summary.get("avg_risk_score", 0),
        risk_summary=risk_summary[:500],
    )
    try:
        llm = get_llm("listing_text", temperature=0.3)
        resp = await llm.ainvoke([HumanMessage(content=prompt)])
        notice = _msg_text(resp).strip()
    except Exception as e:
        logger.warning("listing_review.notify_failed", error=str(e))
        notice = (
            f"批次审核完成：平均风险分 {summary.get('avg_risk_score', 0)}，"
            f"待整改 {summary.get('blocking_count', 0)} 条。"
        )

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "UPDATE listing_submissions SET status = 'pending_review', "
                    "risk_points = CAST(:rp AS JSONB), risk_points_summary = :rs, "
                    "updated_at = NOW() WHERE id = :sid"
                ),
                {
                    "rp": json.dumps(state.get("risk_points") or [], ensure_ascii=False),
                    "rs": risk_summary,
                    "sid": state.get("submission_id"),
                },
            )
            await db.commit()
    except Exception as e:
        logger.warning("listing_review.update_submission_failed", error=str(e))

    logger.info("listing_review.operator_notified", submission=state.get("submission_id"))
    return {"reviewer_notified": False, "messages": [AIMessage(content=notice)]}


# ──────────────────────────────────────────────────────────────
# 节点 7：reviewer_review — HitL 人工复核
# ──────────────────────────────────────────────────────────────

async def reviewer_review_node(state: ListingReviewState) -> dict:
    """
    中断点：把复核清单交给审核员，等待人工决策。
    恢复方式：graph.ainvoke(Command(resume=decision), config=...)

    decision 结构（ReviewerDecision）：
        {"action": "approve" | "modify" | "reject",
         "modifications": [{"item_id": ..., "new_risk_score": 30, "comment": "..."}],
         "reviewer_id": "..."}
    """
    from langgraph.types import interrupt

    summary = state.get("pre_review_summary") or {}
    display = _build_reviewer_display(summary, state.get("risk_points") or [])

    decision = interrupt({
        "type": "listing_review_confirmation",
        "submission_id": state.get("submission_id"),
        "risk_summary": display,
        "pre_review_summary": summary,
        "risk_points": state.get("risk_points") or [],
        "message": "请审核 AI 判定结果：approve 采纳 / modify 改判 / reject 驳回整改",
    })

    logger.info(
        "listing_review.reviewer_decision",
        action=(decision or {}).get("action"),
        modifications=len((decision or {}).get("modifications") or []),
    )
    return {"reviewer_decision": decision or {}, "reviewer_notified": True}


def _build_reviewer_display(summary: dict, risk_points: list[dict]) -> str:
    """构造给审核员看的复核清单文本（不调 LLM，保证中断前响应快）。"""
    lines = [
        f"提交单：{summary.get('total_items', 0)} 个条目，"
        f"平均风险分 {summary.get('avg_risk_score', 0)}，"
        f"结论：{summary.get('verdict', 'pass')}",
        "",
        "【需人工确认的条目】",
    ]
    for it in (summary.get("by_item") or [])[:10]:
        if not it.get("needs_review"):
            continue
        tracks = it.get("tracks") or {}
        hits = []
        for v in tracks.get("title", {}).get("violations", [])[:2]:
            hits.append(f"标题-{v.get('type')}「{v.get('word')}」")
        for p in tracks.get("detail", {}).get("point_results", [])[:2]:
            if not p.get("passed"):
                hits.append(f"详情-{p.get('point_desc')}")
        for i in tracks.get("attribute", {}).get("issues", [])[:2]:
            hits.append(f"参数-{i.get('field')}{i.get('problem')}")
        lines.append(
            f"- 条目{it.get('item_no')}｜风险分 {it.get('risk_score')}｜"
            + ("；".join(hits) if hits else "置信度低需人工判断")
        )

    if risk_points:
        lines.append("")
        lines.append("【高发风险】")
        for rp in risk_points[:3]:
            lines.append(f"- {rp.get('tag')}（{rp.get('hit_count')} 条）：{rp.get('suggestion')}")

    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────
# 节点 8：apply_review_decision — 应用复核结论
# ──────────────────────────────────────────────────────────────

async def apply_review_decision_node(state: ListingReviewState) -> dict:
    """
    把审核员的决策落到逐条结果上：
      approve → 保留 AI 判定
      modify  → 用人工分数覆盖
      reject  → 整批判为不通过，风险分置顶
    """
    decision = state.get("reviewer_decision") or {}
    action = (decision.get("action") or "approve").lower()
    modifications = decision.get("modifications") or []
    reviewer_id = decision.get("reviewer_id")

    mod_map = {str(m.get("item_id") or m.get("item_no")): m for m in modifications}
    summary = dict(state.get("pre_review_summary") or {})
    items = list(summary.get("by_item") or [])

    final_results = []
    for it in items:
        key = str(it.get("item_id") or f"no-{it.get('item_no')}")
        mod = mod_map.get(key)
        ai_score = int(it.get("risk_score", 0))

        if action == "reject":
            final_score = 100
            comment = "人工驳回：整批整改后重新提交"
        elif mod:
            final_score = int(mod.get("new_risk_score", ai_score))
            comment = mod.get("comment", "人工改判")
        else:
            final_score = ai_score
            comment = "采纳 AI 判定"

        final_results.append({
            **it,
            "ai_risk_score": ai_score,
            "final_score": final_score,
            "reviewer_comment": comment,
            "reviewed_by": reviewer_id,
        })

    summary["by_item"] = final_results
    summary["reviewer_action"] = action
    summary["max_final_score"] = max((r["final_score"] for r in final_results), default=0)
    summary["final_verdict"] = (
        "reject" if action == "reject"
        else "pass" if summary["max_final_score"] < RISK_THRESHOLD
        else "fix_required"
    )

    # ── 回写逐条审核结果（先删后插，保证幂等）─────────────────
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            for r in final_results:
                if not r.get("item_id"):
                    continue
                await db.execute(
                    text(
                        "DELETE FROM listing_reviews "
                        "WHERE submission_id = :sid AND item_id = :iid"
                    ),
                    {"sid": state.get("submission_id"), "iid": r.get("item_id")},
                )
                tracks = r.get("tracks") or {}
                detail = tracks.get("detail") or {}
                title = tracks.get("title") or {}
                attr = tracks.get("attribute") or {}

                feedback = (
                    detail.get("comment")
                    or title.get("comment")
                    or attr.get("comment")
                    or ""
                )
                await db.execute(
                    text(
                        "INSERT INTO listing_reviews "
                        "(submission_id, item_id, check_type, rule_tag, ai_risk_score, ai_feedback, "
                        " ai_raw_result, final_score, reviewer_comment, needs_review, reviewed_by, reviewed_at) "
                        "VALUES (:sid, :iid, :ct, :tag, :ai, :fb, CAST(:raw AS JSONB), :fs, :rc, :nr, :rb, NOW())"
                    ),
                    {
                        "sid": state.get("submission_id"),
                        "iid": r.get("item_id"),
                        "ct": (tracks.get("title") and "title")
                        or (tracks.get("detail") and "detail")
                        or (tracks.get("attribute") and "attribute")
                        or "detail",
                        "tag": None,
                        "ai": r["ai_risk_score"],
                        "fb": feedback[:2000],
                        "raw": json.dumps(tracks, ensure_ascii=False)[:8000],
                        "fs": r["final_score"],
                        "rc": r["reviewer_comment"],
                        "nr": bool(r.get("needs_review")),
                        "rb": reviewer_id if _is_uuid(reviewer_id) else None,
                    },
                )
            await db.commit()
    except Exception as e:
        logger.warning("listing_review.apply_decision_db_failed", error=str(e))

    logger.info("listing_review.decision_applied", action=action, items=len(final_results))
    return {"final_results": final_results, "pre_review_summary": summary}


def _is_uuid(value: Any) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
        return True
    except Exception:
        return False


# ──────────────────────────────────────────────────────────────
# 节点 9：publish_listing_status — 发布审核结论
# ──────────────────────────────────────────────────────────────

async def publish_listing_status_node(state: ListingReviewState) -> dict:
    """
    发布结论：
      pass        → listing_submissions.status = published，商品 status = online
      fix_required→ status = reviewed，商品 status = rejected（待整改）
      reject      → status = reviewed，商品 status = rejected
    """
    summary = state.get("pre_review_summary") or {}
    verdict = summary.get("final_verdict", "fix_required")
    submission_id = state.get("submission_id")

    product_status = "online" if verdict == "pass" else "rejected"
    submission_status = "published" if verdict == "pass" else "reviewed"

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "UPDATE listing_submissions SET status = :st, published_at = NOW(), "
                    "updated_at = NOW() WHERE id = :sid"
                ),
                {"st": submission_status, "sid": submission_id},
            )
            await db.execute(
                text(
                    "UPDATE products p SET status = :ps, updated_at = NOW() "
                    "FROM listing_items li "
                    "WHERE li.batch_id = (SELECT batch_id FROM listing_submissions WHERE id = :sid) "
                    "AND p.sku_code = li.rule_tag"
                ),
                {"ps": product_status, "sid": submission_id},
            )
            await db.commit()
    except Exception as e:
        logger.warning("listing_review.publish_failed", error=str(e))

    fixed = [r for r in (state.get("final_results") or []) if r["final_score"] >= RISK_THRESHOLD]
    content = (
        f"审核已完成，结论：{_verdict_cn(verdict)}。\n"
        f"共 {len(state.get('final_results') or [])} 个条目，"
        f"需整改 {len(fixed)} 条。"
    )
    if fixed:
        content += "\n优先处理：" + "；".join(
            f"条目{r.get('item_no')}（风险 {r['final_score']}）" for r in fixed[:5]
        )

    logger.info("listing_review.published", verdict=verdict, submission=submission_id)
    return {
        "published": True,
        "messages": [AIMessage(content=content)],
        "structured_output": {
            "submission_id": submission_id,
            "verdict": verdict,
            "verdict_cn": _verdict_cn(verdict),
            "avg_risk_score": summary.get("avg_risk_score", 0),
            "max_final_score": summary.get("max_final_score", 0),
            "blocking_items": [
                {"item_no": r.get("item_no"), "final_score": r["final_score"],
                 "comment": r.get("reviewer_comment")}
                for r in fixed
            ],
            "risk_points": state.get("risk_points") or [],
            "fallback_used": state.get("fallback_used", False),
        },
    }


def _verdict_cn(verdict: str) -> str:
    return {
        "pass": "准予上架",
        "fix_required": "整改后可上架",
        "reject": "驳回，需重新提交",
    }.get(verdict, "待复核")
