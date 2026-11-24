# backend/agents/campaign_copy/nodes.py
#
# 营销文案生成 Agent 的 8 个节点实现。
#
# 业务闭环：
#   选商品 + 选渠道 → 读商品档案与历史转化 → 推断人群 → 挖卖点（必须有依据）
#     → 按渠道生成文案 → 关键词与合规校验（复用上架审核的违禁词库）
#     → A/B 多版本 → 运营确认（HitL）→ 存草稿
#
# 与「上架合规审核」的关系：
#   审核 Agent 是「事后拦截」，本 Agent 是「事前规避」——
#   复用同一套违禁词规则，把问题挡在生成阶段，减少返工。

import asyncio
import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from backend.agents.campaign_copy.prompts import (
    AUDIENCE_PROMPT,
    CHANNEL_NAMES,
    CHANNEL_RULES,
    COPY_PROMPT,
    REVIEW_SUMMARY_PROMPT,
    SELLING_POINT_PROMPT,
    SEO_PROMPT,
    VARIANT_PROMPT,
)
from backend.agents.campaign_copy.state import CampaignState
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger

logger = get_logger(__name__)
settings = get_settings()

# 复用上架审核 Agent 的违禁词库（同一套平台规则，避免两处维护）
from backend.agents.listing_review.nodes import _FALLBACK_BANNED  # noqa: E402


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


async def _llm_json(agent_type: str, prompt: str, temperature: float = 0.3) -> dict:
    try:
        llm = get_llm(agent_type, temperature=temperature)
        resp = await llm.ainvoke([HumanMessage(content=prompt)])
        return _extract_json(_msg_text(resp))
    except Exception as e:
        logger.warning("campaign.llm_failed", agent=agent_type, error=str(e))
        return {}


# ──────────────────────────────────────────────────────────────
# 节点 1：load_product_profile — 读商品档案与历史转化
# ──────────────────────────────────────────────────────────────

async def load_product_profile_node(state: CampaignState) -> dict:
    profile: dict = {}
    reviews_text = ""

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    text(
                        "SELECT sku_code, title, category_path, brand, price, cost, stock, "
                        "attributes, images, status FROM products WHERE id = :pid"
                    ),
                    {"pid": state.get("product_id")},
                )
            ).fetchone()
            if row:
                attrs = row[7] if isinstance(row[7], dict) else {}
                profile = {
                    "sku_code": row[0],
                    "title": row[1],
                    "category_path": row[2],
                    "brand": row[3],
                    "price": float(row[4] or 0),
                    "cost": float(row[5] or 0),
                    "stock": row[6],
                    "attributes": attrs,
                    "status": row[9],
                }

            # 历史转化（有 orders 就统计，没有则说明是新链接）
            conv = (
                await db.execute(
                    text(
                        "SELECT COUNT(*), COALESCE(SUM(amount),0) FROM orders "
                        "WHERE product_id = :pid AND created_at > NOW() - INTERVAL '30 days'"
                    ),
                    {"pid": state.get("product_id")},
                )
            ).fetchone()
            if conv:
                profile["orders_30d"] = int(conv[0] or 0)
                profile["gmv_30d"] = float(conv[1] or 0)
    except Exception as e:
        logger.warning("campaign.load_product_failed", error=str(e))

    # 评论 / 问大家：生产环境从评价表取，这里用商品属性兜底
    if profile.get("attributes"):
        reviews_text = json.dumps(profile["attributes"], ensure_ascii=False)[:1200]

    logger.info(
        "campaign.product_loaded",
        sku=profile.get("sku_code"),
        orders=profile.get("orders_30d", 0),
    )
    return {"product_profile": profile}


# ──────────────────────────────────────────────────────────────
# 节点 2：analyze_audience — 推断人群画像
# ──────────────────────────────────────────────────────────────

async def analyze_audience_node(state: CampaignState) -> dict:
    profile = state.get("product_profile") or {}

    data = await _llm_json("campaign", AUDIENCE_PROMPT.format(
        product=json.dumps(profile, ensure_ascii=False)[:2000],
        hint=state.get("audience_hint") or "（运营未指定，请根据商品推断）",
    ), temperature=0.4)

    if not data:
        data = {
            "persona": f"关注{profile.get('category_path') or '该类目'}的价格敏感型买家",
            "scenes": ["日常使用"],
            "motivations": ["性价比", "实用"],
            "objections": ["担心质量", "担心不合适"],
        }

    logger.info("campaign.audience_done", persona=str(data.get("persona"))[:60])
    return {"audience_profile": data}


# ──────────────────────────────────────────────────────────────
# 节点 3：mine_selling_points — 挖卖点
# ──────────────────────────────────────────────────────────────

async def mine_selling_points_node(state: CampaignState) -> dict:
    profile = state.get("product_profile") or {}
    audience = state.get("audience_profile") or {}

    data = await _llm_json("campaign", SELLING_POINT_PROMPT.format(
        product=json.dumps(profile, ensure_ascii=False)[:2000],
        audience=json.dumps(audience, ensure_ascii=False)[:1000],
        reviews=json.dumps(profile.get("attributes", {}), ensure_ascii=False)[:1000],
    ), temperature=0.3)

    points = data.get("selling_points") or []
    if not points:
        # 降级：从属性里挑前 3 个当卖点
        attrs = profile.get("attributes") or {}
        points = [
            {"point": f"{k}：{v}", "evidence": "商品参数", "priority": i + 1}
            for i, (k, v) in enumerate(list(attrs.items())[:3])
        ] or [{"point": profile.get("title", "商品本身"), "evidence": "商品标题", "priority": 1}]

    points.sort(key=lambda x: x.get("priority", 9))
    logger.info("campaign.selling_points_done", count=len(points))
    return {"selling_points": points}


# ──────────────────────────────────────────────────────────────
# 节点 4：generate_copy — 生成渠道文案
# ──────────────────────────────────────────────────────────────

async def generate_copy_node(state: CampaignState) -> dict:
    channel = state.get("channel") or "detail_page"
    profile = state.get("product_profile") or {}
    audience = state.get("audience_profile") or {}
    points = state.get("selling_points") or []

    data = await _llm_json("campaign", COPY_PROMPT.format(
        channel_name=CHANNEL_NAMES.get(channel, "详情页"),
        channel_rule=CHANNEL_RULES.get(channel, CHANNEL_RULES["detail_page"]),
        product=json.dumps(profile, ensure_ascii=False)[:1500],
        audience=json.dumps(audience, ensure_ascii=False)[:800],
        selling_points="\n".join(
            f"{i + 1}. {p['point']}（依据：{p.get('evidence', '')}）" for i, p in enumerate(points)
        ),
    ), temperature=0.6)

    if not data:
        data = {
            "title": profile.get("title", "")[:30],
            "body": f"{profile.get('title', '')}，{points[0]['point'] if points else ''}。",
            "cta": "点击查看详情",
        }
        logger.warning("campaign.copy_fallback")

    logger.info(
        "campaign.copy_done",
        channel=channel,
        title_len=len(str(data.get("title", ""))),
        body_len=len(str(data.get("body", ""))),
    )
    return {"copy_draft": data, "fallback_used": state.get("fallback_used", False) or not bool(data)}


# ──────────────────────────────────────────────────────────────
# 节点 5：seo_and_compliance_check — 关键词 + 合规校验
# ──────────────────────────────────────────────────────────────

def _scan_banned(text: str, section: str) -> list[dict]:
    """规则扫描违禁词（确定性，不依赖模型）。"""
    hits = []
    for vtype, words in _FALLBACK_BANNED.items():
        for w in words:
            if w and w in text:
                hits.append({
                    "word": w,
                    "type": vtype,
                    "position": section,
                    "suggestion": _suggest(w),
                })
    return hits


def _suggest(word: str) -> str:
    mapping = {
        "最": "改为「较」或直接删除",
        "第一": "改为「领先」或删除排名表述",
        "顶级": "改为「高规格」",
        "100%": "改为「高比例」并注明数据来源",
        "永久": "改为「长期」",
        "根治": "删除，改为描述使用感受",
        "无毒无害": "删除，改为「符合国标检测」",
        "国家级": "删除，需资质证明才可使用",
    }
    return mapping.get(word, f"删除「{word}」或改为客观描述")


async def seo_and_compliance_check_node(state: CampaignState) -> dict:
    """
    两道检查：
      1. 规则扫描违禁词（必过，不依赖模型）
      2. LLM 提取关键词覆盖与缺失
    """
    draft = state.get("copy_draft") or {}
    profile = state.get("product_profile") or {}

    title = str(draft.get("title", ""))
    body = str(draft.get("body", ""))
    cta = str(draft.get("cta", ""))

    hits = (
        _scan_banned(title, "标题")
        + _scan_banned(body, "正文")
        + _scan_banned(cta, "行动号召")
    )

    seo = await _llm_json("campaign", SEO_PROMPT.format(
        copy=f"标题：{title}\n正文：{body}\nCTA：{cta}",
        category=profile.get("category_path") or settings.default_category,
    ), temperature=0.2)

    covered = seo.get("covered") or []
    missing = seo.get("missing") or []
    keywords = list(dict.fromkeys(covered + missing))[:8]

    logger.info(
        "campaign.checked",
        compliance_hits=len(hits),
        keywords=len(keywords),
        missing=len(missing),
    )
    return {
        "compliance_hits": hits,
        "seo_keywords": keywords,
        "structured_output": {"seo_suggestion": seo.get("suggestion", ""), "seo_missing": missing},
    }


# ──────────────────────────────────────────────────────────────
# 节点 6：generate_variants — A/B 多版本
# ──────────────────────────────────────────────────────────────

async def generate_variants_node(state: CampaignState) -> dict:
    draft = state.get("copy_draft") or {}
    points = state.get("selling_points") or []
    audience = state.get("audience_profile") or {}

    data = await _llm_json("campaign", VARIANT_PROMPT.format(
        title=draft.get("title", ""),
        body=draft.get("body", ""),
        selling_points="\n".join(p["point"] for p in points[:5]),
        audience=json.dumps(audience, ensure_ascii=False)[:800],
    ), temperature=0.7)

    variants = data.get("variants") or []
    if not variants:
        variants = [{
            "name": "原版",
            "title": draft.get("title", ""),
            "body": draft.get("body", ""),
            "cta": draft.get("cta", ""),
            "predicted_ctr": "中：未经测试",
        }]

    # 对每个版本再做一次规则合规扫描，命中的直接标注
    for v in variants:
        v_hits = _scan_banned(str(v.get("title", "")) + str(v.get("body", "")), v.get("name", "版本"))
        v["compliance_hits"] = v_hits

    logger.info("campaign.variants_done", count=len(variants))
    return {"variants": variants}


# ──────────────────────────────────────────────────────────────
# 节点 7：human_review — HitL 运营确认
# ──────────────────────────────────────────────────────────────

async def human_review_node(state: CampaignState) -> dict:
    """
    中断点：把文案与合规命中交运营确认。
    恢复：graph.ainvoke(Command(resume={"action": "approve", "variant": 1, ...}))
    """
    from langgraph.types import interrupt

    draft = state.get("copy_draft") or {}
    variants = state.get("variants") or []
    hits = state.get("compliance_hits") or []

    summary_lines = [
        f"渠道：{CHANNEL_NAMES.get(state.get('channel') or 'detail_page', '详情页')}",
        f"标题：{draft.get('title', '')}",
        f"正文：{draft.get('body', '')[:200]}",
        f"合规命中：{len(hits)} 处" if hits else "合规命中：无",
    ]
    if hits:
        summary_lines += [f"  - {h['position']}「{h['word']}」→ {h['suggestion']}" for h in hits[:5]]
    summary_lines.append(f"共 {len(variants)} 个版本待选")

    decision = interrupt({
        "type": "campaign_review",
        "summary": "\n".join(summary_lines),
        "variants": variants,
        "compliance_hits": hits,
        "seo_keywords": state.get("seo_keywords") or [],
        "message": "请确认文案：approve 通过 / modify 修改 / reject 重写",
    })

    logger.info(
        "campaign.review_decision",
        action=(decision or {}).get("action"),
        variant=(decision or {}).get("variant"),
    )
    return {"review_decision": decision or {}}


# ──────────────────────────────────────────────────────────────
# 节点 8：save_draft — 存草稿
# ──────────────────────────────────────────────────────────────

async def save_draft_node(state: CampaignState) -> dict:
    decision = state.get("review_decision") or {}
    action = (decision.get("action") or "approve").lower()
    variants = state.get("variants") or []
    hits = state.get("compliance_hits") or []

    selected = decision.get("variant")
    if selected is None:
        # 默认选「合规命中最少」的版本
        selected = min(
            range(len(variants)),
            key=lambda i: len(variants[i].get("compliance_hits") or []),
        ) if variants else None

    status = {
        "approve": "approved",
        "modify": "pending_review",
        "reject": "rejected",
    }.get(action, "pending_review")

    draft_id = state.get("draft_id")
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            payload = {
                "tid": state.get("tenant_id", settings.default_tenant_id),
                "shop": state.get("shop_id"),
                "pid": state.get("product_id"),
                "ch": state.get("channel") or "detail_page",
                "aud": (state.get("audience_profile") or {}).get("persona", ""),
                "var": json.dumps(variants, ensure_ascii=False),
                "sel": selected,
                "kw": json.dumps(state.get("seo_keywords") or [], ensure_ascii=False),
                "hit": json.dumps(hits, ensure_ascii=False),
                "st": status,
                "rv": decision.get("reviewer_id") if _is_uuid(decision.get("reviewer_id")) else None,
            }

            if draft_id:
                await db.execute(
                    text(
                        "UPDATE campaign_drafts SET variants = CAST(:var AS JSONB), "
                        "selected_variant = :sel, seo_keywords = CAST(:kw AS JSONB), "
                        "compliance_hits = CAST(:hit AS JSONB), status = :st, "
                        "reviewed_by = :rv, reviewed_at = NOW(), updated_at = NOW() WHERE id = :id"
                    ),
                    {**payload, "id": draft_id},
                )
            else:
                row = (
                    await db.execute(
                        text(
                            "INSERT INTO campaign_drafts "
                            "(tenant_id, shop_id, product_id, channel, audience, variants, "
                            " selected_variant, seo_keywords, compliance_hits, status, reviewed_by, reviewed_at) "
                            "VALUES (:tid, :shop, :pid, :ch, :aud, CAST(:var AS JSONB), :sel, "
                            " CAST(:kw AS JSONB), CAST(:hit AS JSONB), :st, :rv, NOW()) RETURNING id"
                        ),
                        payload,
                    )
                ).fetchone()
                draft_id = str(row[0]) if row else None
            await db.commit()
    except Exception as e:
        logger.warning("campaign.save_failed", error=str(e))

    chosen = variants[selected] if variants and selected is not None and selected < len(variants) else {}
    content = (
        f"文案已生成并{'通过审核' if status == 'approved' else '待确认'}。\n"
        f"选定版本：{chosen.get('name', '-')}\n"
        f"标题：{chosen.get('title', '')}\n"
        f"正文：{chosen.get('body', '')}\n"
    )
    if hits:
        content += f"\n注意：仍有 {len(hits)} 处合规风险待处理。"
    if state.get("seo_keywords"):
        content += f"\n建议覆盖关键词：{'、'.join(state['seo_keywords'][:6])}"

    logger.info("campaign.saved", draft_id=draft_id, status=status)
    return {
        "draft_id": draft_id,
        "selected_variant": selected,
        "saved": True,
        "messages": [AIMessage(content=content)],
        "structured_output": {
            "draft_id": draft_id,
            "channel": state.get("channel"),
            "status": status,
            "selected_variant": selected,
            "selected": chosen,
            "variants": variants,
            "compliance_hits": hits,
            "seo_keywords": state.get("seo_keywords") or [],
            "audience": state.get("audience_profile") or {},
            "selling_points": state.get("selling_points") or [],
            "fallback_used": state.get("fallback_used", False),
        },
    }


def _is_uuid(value: Any) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
        return True
    except Exception:
        return False
