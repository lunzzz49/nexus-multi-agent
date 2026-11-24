# backend/agents/cs_qa/nodes.py
#
# 智能客服问答 Agent 的 10 个节点实现。
# 设计要点：
#   1. 分类走「规则 → MiniLM → LLM」三级漏斗，成本从低到高
#   2. 检索走 Hybrid（dense+sparse）+ BGE-Reranker，置信度决定是否走外部兜底
#   3. 答不上来的问题不丢，沉到「待补充问题队列」由运营补知识

import asyncio
import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from sqlalchemy import text

from backend.agents.cs_qa.prompts import (
    ANSWER_DIRECT_PROMPT,
    ANSWER_KB_PROMPT,
    CHITCHAT_PROMPT,
    CLASSIFY_PROMPT,
    HYDE_PROMPT,
    PENDING_REASON_PROMPT,
    QUERY_EXPAND_PROMPT,
    SYSTEM_BASE,
)
from backend.agents.cs_qa.state import CSQAState
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger
from backend.core.memory import (
    build_thread_id,
    compress_to_summary,
    should_trigger_summary,
)
from backend.core.query_classifier import get_query_classifier
from backend.core.reranker import retrieve

logger = get_logger(__name__)
settings = get_settings()

# ── 常量 ────────────────────────────────────────────────────────
MAX_EXPAND_QUERIES = 3          # BROAD 分支最多拆几个子查询
HIGH_CONFIDENCE_THRESHOLD = 0.75  # 精排置信度阈值
MAX_RERANK_TOP_K = 4

# 买家明确要求联网 / 查平台规则时的触发词
_EXTERNAL_HINTS = (
    "联网", "上网", "网上查", "搜一下", "百度", "谷歌",
    "平台规则", "最新规定", "官网", "物流官网",
)

# 闲聊 / 打招呼（规则层直接判定，跳过模型）
_CHITCHAT_EXACT = {
    "你好", "您好", "hi", "hello", "嗨", "在吗", "在么",
    "谢谢", "谢谢你", "感谢", "thanks", "thank you",
    "再见", "拜拜", "bye", "好的", "ok", "收到",
}

# 强业务信号词：命中即认为是真实咨询，跳过 MiniLM
_BUSINESS_KEYWORDS = (
    "尺码", "尺寸", "材质", "颜色", "库存", "现货", "发货", "快递", "物流",
    "退", "换", "退款", "退货", "保修", "发票", "包邮", "优惠", "活动",
    "多少钱", "价格", "能用", "适配", "型号", "参数", "保质期", "成分",
)

_VAGUE_HINTS = ("这个", "那个", "它", "这款", "那款", "好用吗", "行不行")
_BROAD_HINTS = ("推荐", "有哪些", "哪个好", "有什么区别", "怎么选", "适合")


# ──────────────────────────────────────────────────────────────
# 小工具
# ──────────────────────────────────────────────────────────────

def _get_message_content(msg: Any) -> str:
    """兼容 LangChain 不同版本的消息取文本方式。"""
    if hasattr(msg, "text") and not callable(getattr(msg, "text")):
        try:
            return str(msg.text)
        except Exception:
            pass
    return str(getattr(msg, "content", ""))


def _format_history_for_prompt(messages: list[BaseMessage]) -> str:
    lines = []
    for m in messages:
        role = "买家" if isinstance(m, HumanMessage) else "客服"
        lines.append(f"{role}：{_get_message_content(m)}")
    return "\n".join(lines) if lines else "（无上文）"


def _build_system_content(summary: str | None = None) -> str:
    """拼装 SystemMessage：店铺信息 + 历史摘要。"""
    from datetime import datetime

    content = SYSTEM_BASE.format(
        shop_name=settings.default_shop_name,
        category=settings.default_category,
        now=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )
    if summary:
        content += f"\n\n【该买家本次会话的已知信息】\n{summary}"
    return content


def _extract_query_and_external_flag(raw: str) -> tuple[str, bool]:
    """
    识别买家是否要求联网/查平台规则，并把这句指令从问题里剥掉。
    例：「这个支持七天无理由吗，你可以上网查一下」→ ("这个支持七天无理由吗", True)
    """
    needs_external = any(h in raw for h in _EXTERNAL_HINTS)
    if not needs_external:
        return raw, False
    clean = re.sub(
        r"[，,。.？?！!\s]*(?:如果不知道|不知道的话|不清楚|你可以)?\s*(?:可以)?"
        r"(?:联网|上网|网上)?(?:查询|搜索|搜一下|查一下|百度|谷歌).*$",
        "",
        raw,
    ).strip()
    return (clean or raw), True


def _rule_is_chitchat(query: str) -> bool:
    q = query.strip().lower()
    if q in _CHITCHAT_EXACT:
        return True
    # 极短且无业务词 → 大概率是招呼 / 闲聊
    return len(q) <= 4 and not any(k in q for k in _BUSINESS_KEYWORDS)


def _rule_is_business(query: str) -> bool:
    q = query.lower()
    return any(k in q for k in _BUSINESS_KEYWORDS)


def _fast_granularity(query: str) -> str:
    """规则快判问题粒度（<1ms）。"""
    q = query.strip()
    if len(q) <= 10 and any(k in q for k in _VAGUE_HINTS):
        return "VAGUE"
    if any(k in q for k in _BROAD_HINTS):
        return "BROAD"
    return "PRECISE"


async def _judge_category_and_granularity(query: str) -> dict:
    """LLM 精判：返回 {category, granularity, need_kb, reason}。失败时给保守默认值。"""
    try:
        llm = get_llm("cs_qa", temperature=0)
        resp = await llm.ainvoke([HumanMessage(content=CLASSIFY_PROMPT.format(query=query))])
        raw = _get_message_content(resp).strip()
        # 去掉可能的 ```json 围栏
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
        import json

        data = json.loads(raw)
        category = str(data.get("category", "PRODUCT")).upper()
        granularity = str(data.get("granularity", "PRECISE")).upper()
        if category not in ("PRODUCT", "LOGISTICS", "POLICY", "PROMOTION", "CHITCHAT"):
            category = "PRODUCT"
        if granularity not in ("PRECISE", "VAGUE", "BROAD"):
            granularity = "PRECISE"
        return {
            "category": category,
            "granularity": granularity,
            "need_kb": bool(data.get("need_kb", True)),
            "reason": str(data.get("reason", "")),
        }
    except Exception as e:
        logger.warning("cs_qa.classify_llm_failed", error=str(e))
        return {
            "category": "PRODUCT",
            "granularity": _fast_granularity(query),
            "need_kb": True,
            "reason": "LLM 判定失败，走保守策略",
        }


# ──────────────────────────────────────────────────────────────
# 节点 1：classify_inquiry — 咨询分类 + 历史摘要加载
# ──────────────────────────────────────────────────────────────

async def classify_inquiry_node(state: CSQAState) -> dict:
    """
    判断买家这句话属于哪类咨询、粒度多细、是否需要查知识库。
    顺便从 DB 把本次会话的历史摘要读出来（合并了原 load_memory 节点）。

    inquiry_type 取值：
        CHITCHAT → 跳过检索，直接闲聊回应
        PRECISE  → 直接向量检索
        VAGUE    → 先 HyDE 补全语义再检索
        BROAD    → 先拆子查询再并行检索
    """
    messages = state.get("messages", [])
    raw_query = ""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            raw_query = _get_message_content(msg)
            break

    original_query, auto_external = _extract_query_and_external_flag(raw_query)

    # ── 加载历史摘要 ──────────────────────────────────────────
    existing_summary: str | None = None
    try:
        from backend.dependencies import AsyncSessionLocal

        thread_id = build_thread_id(state["operator_id"], state["session_id"])
        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    text("SELECT summary FROM cs_sessions WHERE thread_id = :tid"),
                    {"tid": thread_id},
                )
            ).fetchone()
            existing_summary = row[0] if row else None
    except Exception as e:
        logger.warning("cs_qa.load_memory_failed", error=str(e))

    base: dict = {
        "original_query": original_query,
        "existing_summary": existing_summary,
        "rewritten_queries": [],
        "hyde_document": None,
    }
    if auto_external and not state.get("enable_external_search", False):
        base["enable_external_search"] = True
        logger.info("cs_qa.external_auto_enabled", query=original_query[:50])

    # ── Layer 0a：规则 → 闲聊 ────────────────────────────────
    if _rule_is_chitchat(original_query):
        logger.info("cs_qa.chitchat_by_rule", query=original_query[:50])
        return {**base, "inquiry_type": "CHITCHAT"}

    # ── Layer 0b：强业务词 → 直接判粒度，跳过模型 ─────────────
    if _rule_is_business(original_query):
        granularity = await _judge_granularity_fast(original_query)
        logger.info("cs_qa.business_by_keyword", granularity=granularity)
        return {**base, "inquiry_type": granularity}

    # ── Layer 1：MiniLM 二分类（chitchat / business）──────────
    loop = asyncio.get_running_loop()
    label, confidence = await loop.run_in_executor(
        None, get_query_classifier().classify, original_query
    )
    if label == "general":  # 模型语料中 general ≈ 非业务闲聊
        logger.info(
            "cs_qa.chitchat_by_minilm",
            query=original_query[:50],
            confidence=round(confidence, 4),
        )
        return {**base, "inquiry_type": "CHITCHAT"}

    # ── Layer 2：LLM 精判类别与粒度 ─────────────────────────
    verdict = await _judge_category_and_granularity(original_query)
    logger.info(
        "cs_qa.classified",
        category=verdict["category"],
        granularity=verdict["granularity"],
        reason=verdict["reason"][:60],
    )
    return {
        **base,
        "inquiry_type": verdict["granularity"],
        "inquiry_category": verdict["category"],
    }


async def _judge_granularity_fast(query: str) -> str:
    """
    两阶段粒度判定：
    ① 规则快判 → PRECISE 直接返回，不调 LLM
    ② 规则判为 VAGUE/BROAD 且句子较长（≥18 字）→ LLM 校正，避免误判
    ③ 句子很短 → 相信规则
    """
    strategy = _fast_granularity(query)
    if strategy == "PRECISE":
        return strategy
    if len(query.strip()) >= 18:
        verdict = await _judge_category_and_granularity(query)
        return verdict["granularity"]
    return strategy


# ──────────────────────────────────────────────────────────────
# 节点 2：hyde_generate — 模糊问题补全语义（VAGUE 分支）
# ──────────────────────────────────────────────────────────────

async def hyde_generate_node(state: CSQAState) -> dict:
    """
    「这个能带上飞机吗」这类指代不明的问题，先让模型写一段假设性说明，
    用说明去检索，比用原话检索命中率高得多。
    """
    query = state["original_query"]
    messages = state.get("messages", [])
    history_text = _format_history_for_prompt(messages[-6:])

    llm = get_llm("cs_qa", temperature=0.3)
    resp = await llm.ainvoke([HumanMessage(content=HYDE_PROMPT.format(
        query=query, history=history_text,
    ))])
    hyde_doc = _get_message_content(resp).strip()

    logger.info("cs_qa.hyde_done", query=query[:50], length=len(hyde_doc))
    return {"hyde_document": hyde_doc}


# ──────────────────────────────────────────────────────────────
# 节点 3：query_expand — 宽泛问题拆子查询（BROAD 分支）
# ──────────────────────────────────────────────────────────────

async def query_expand_node(state: CSQAState) -> dict:
    """
    「有什么适合送女朋友的」这类宽泛问题，拆成 3 个角度的子查询并行检索。
    """
    query = state["original_query"]
    messages = state.get("messages", [])

    last_ai_text = ""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            last_ai_text = _get_message_content(msg)
            break

    llm = get_llm("cs_qa", temperature=0.3)
    resp = await llm.ainvoke([HumanMessage(content=QUERY_EXPAND_PROMPT.format(
        query=query,
    ))])
    raw = _get_message_content(resp).strip()
    expanded = [
        line.lstrip("0123456789.-）)、 ").strip()
        for line in raw.split("\n")
        if line.strip() and len(line.strip()) > 3
    ][:MAX_EXPAND_QUERIES]

    if not expanded:
        expanded = [query]

    logger.info("cs_qa.query_expanded", original=query, count=len(expanded), queries=expanded)
    return {"rewritten_queries": expanded}


# ──────────────────────────────────────────────────────────────
# 节点 4：retrieve — Hybrid 召回 + 精排
# ──────────────────────────────────────────────────────────────

async def retrieve_node(state: CSQAState) -> dict:
    """
    三条路径共用：
      PRECISE → 原话检索
      VAGUE   → 用 HyDE 生成的说明检索
      BROAD   → 多个子查询并行检索后去重合并

    检索范围受 shop_id 限制，避免串店。
    """
    original = state["original_query"]
    hyde_doc = state.get("hyde_document")
    rewritten = state.get("rewritten_queries") or []

    if hyde_doc:
        queries = [hyde_doc]
        primary_query = original  # 精排仍用原话，HyDE 只用于召回
    elif rewritten:
        queries = [original] + rewritten
        primary_query = original
    else:
        queries = [original]
        primary_query = original

    loop = asyncio.get_running_loop()

    def _search(q: str):
        return retrieve(
            query=q,
            tenant_id=state["tenant_id"],
            shop_id=state.get("shop_id"),
            recall_top_k=10,
            rerank_top_k=MAX_RERANK_TOP_K,
        )

    try:
        results = await asyncio.gather(
            *[loop.run_in_executor(None, _search, q) for q in queries],
            return_exceptions=True,
        )
    except Exception as e:
        logger.error("cs_qa.retrieve_failed", error=str(e))
        results = []

    # ── 合并去重（按 content 前 80 字）────────────────────────
    merged: list[dict] = []
    seen: set[str] = set()
    best_confidence = 0.0

    for item in results:
        if isinstance(item, Exception) or not item:
            continue
        docs, conf = item
        best_confidence = max(best_confidence, conf)
        for doc in docs:
            key = doc.content[:80]
            if key in seen:
                continue
            seen.add(key)
            merged.append({
                "content": doc.content,
                "score": doc.score,
                "metadata": doc.metadata,
            })

    merged.sort(key=lambda x: x["score"], reverse=True)
    ranked = merged[:MAX_RERANK_TOP_K]
    is_high = best_confidence >= HIGH_CONFIDENCE_THRESHOLD

    sources = []
    for d in ranked:
        name = (d.get("metadata") or {}).get("source_name")
        if name and name not in sources:
            sources.append(name)

    logger.info(
        "cs_qa.retrieve_done",
        candidates=len(merged),
        kept=len(ranked),
        confidence=round(best_confidence, 4),
        high=is_high,
    )
    return {
        "ranked_chunks": ranked,
        "confidence": best_confidence,
        "is_high_confidence": is_high,
        "sources": sources,
    }


# ──────────────────────────────────────────────────────────────
# 节点 5：answer_with_kb — 基于知识库生成话术
# ──────────────────────────────────────────────────────────────

async def answer_with_kb_node(state: CSQAState) -> dict:
    """知识命中质量高，直接用片段生成可发送的客服话术。"""
    query = state["original_query"]
    chunks = state.get("ranked_chunks") or []

    context = "\n\n".join(
        f"[片段{i + 1}｜来源：{(c.get('metadata') or {}).get('source_name', '未知')}]\n{c['content']}"
        for i, c in enumerate(chunks)
    ) or "（无可用片段）"

    messages = state.get("messages", [])
    system = SystemMessage(content=_build_system_content(state.get("existing_summary")))
    history = messages[-6:] if messages else []

    llm = get_llm("cs_qa", temperature=0.3)
    try:
        resp = await llm.ainvoke(
            [system, *history, HumanMessage(content=ANSWER_KB_PROMPT.format(
                query=query, context=context,
            ))]
        )
        answer = _get_message_content(resp).strip()
    except Exception as e:
        logger.error("cs_qa.answer_kb_failed", error=str(e))
        # 降级：直接把最相关片段摘要给出去，至少不空手
        top = chunks[0]["content"][:200] if chunks else ""
        answer = (
            f"您问的这个问题，我们查到相关信息：{top}\n如还有疑问可以继续问我。"
            if top else "这个问题我帮您确认一下，稍后回复您。"
        )
        return {
            "answer": answer,
            "answer_mode": "kb",
            "fallback_used": True,
            "structured_output": {
                "answer_mode": "kb",
                "confidence": state.get("confidence", 0.0),
                "sources": state.get("sources", []),
                "fallback_used": True,
            },
        }

    return {
        "answer": answer,
        "answer_mode": "kb",
        "structured_output": {
            "answer_mode": "kb",
            "confidence": round(state.get("confidence", 0.0), 4),
            "sources": state.get("sources", []),
            "chunks_used": len(chunks),
            "fallback_used": False,
        },
    }


# ──────────────────────────────────────────────────────────────
# 节点 6：search_external — 外部检索（低置信度 / 闲聊补充）
# ──────────────────────────────────────────────────────────────

async def search_external_node(state: CSQAState) -> dict:
    """
    知识库答不上来时，检索平台规则、物流时效等外部信息。
    走 MCP Web Search，失败不阻断主流程。
    """
    query = state["original_query"]
    results: list[dict] = []
    try:
        from backend.mcp.client import call_mcp_tool

        raw = await call_mcp_tool(
            server_url=settings.web_search_mcp_url,
            tool_name="web_search",
            arguments={"query": query, "max_results": 3},
            timeout=20.0,
        )
        if isinstance(raw, list):
            results = [
                {"title": r.get("title", ""), "snippet": r.get("snippet", "") or r.get("content", ""),
                 "url": r.get("url", "")}
                for r in raw if isinstance(r, dict)
            ]
    except Exception as e:
        logger.warning("cs_qa.external_search_failed", error=str(e))

    logger.info("cs_qa.external_search_done", count=len(results))
    return {"external_results": results}


# ──────────────────────────────────────────────────────────────
# 节点 7：answer_direct — 无知识依据时的保守直答
# ──────────────────────────────────────────────────────────────

async def answer_direct_node(state: CSQAState) -> dict:
    """知识库没命中，给保守答复，并明确下一步动作（转确认 / 转人工）。"""
    query = state["original_query"]
    external = state.get("external_results") or []
    external_context = "\n".join(
        f"- {r.get('title', '')}：{r.get('snippet', '')}" for r in external
    ) or "（无外部检索结果）"

    messages = state.get("messages", [])
    system = SystemMessage(content=_build_system_content(state.get("existing_summary")))

    llm = get_llm("cs_qa", temperature=0.3)
    try:
        resp = await llm.ainvoke(
            [system, *messages[-4:], HumanMessage(content=ANSWER_DIRECT_PROMPT.format(
                query=query, external_context=external_context,
            ))]
        )
        answer = _get_message_content(resp).strip()
        fallback = False
    except Exception as e:
        logger.error("cs_qa.answer_direct_failed", error=str(e))
        answer = "您这个问题我需要和仓库确认一下，稍后给您准确答复。方便的话把订单号发我，我直接帮您查。"
        fallback = True

    return {
        "answer": answer,
        "answer_mode": "external" if external else "direct",
        "fallback_used": fallback,
        "structured_output": {
            "answer_mode": "external" if external else "direct",
            "confidence": round(state.get("confidence", 0.0), 4),
            "external_hits": len(external),
            "fallback_used": fallback,
        },
    }


# ──────────────────────────────────────────────────────────────
# 节点 8：answer_chitchat — 闲聊兜底
# ──────────────────────────────────────────────────────────────

async def answer_chitchat_node(state: CSQAState) -> dict:
    query = state["original_query"]
    llm = get_llm("cs_qa", temperature=0.6)
    try:
        resp = await llm.ainvoke([HumanMessage(content=CHITCHAT_PROMPT.format(query=query))])
        answer = _get_message_content(resp).strip()
    except Exception as e:
        logger.warning("cs_qa.chitchat_failed", error=str(e))
        answer = "您好，在的～有什么可以帮您看看的？"

    return {
        "answer": answer,
        "answer_mode": "chitchat",
        "structured_output": {"answer_mode": "chitchat", "fallback_used": False},
    }


# ──────────────────────────────────────────────────────────────
# 节点 9：create_pending_question — 沉入待补充队列
# ──────────────────────────────────────────────────────────────

async def create_pending_question_node(state: CSQAState) -> dict:
    """
    知识库答不上来的问题不丢，写进「待补充问题队列」，
    并让模型给出缺失点与补充建议，运营可以直接照做。
    """
    query = state["original_query"]
    confidence = round(float(state.get("confidence", 0.0)), 4)

    reason = ""
    try:
        llm = get_llm("cs_qa", temperature=0)
        resp = await llm.ainvoke([HumanMessage(content=PENDING_REASON_PROMPT.format(
            query=query, confidence=confidence,
        ))])
        reason = _get_message_content(resp).strip()
    except Exception as e:
        logger.warning("cs_qa.pending_reason_failed", error=str(e))

    pending_id = None
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    text(
                        "INSERT INTO cs_pending_questions "
                        "(tenant_id, question, operator_id, confidence, status) "
                        "VALUES (:tid, :q, :op, :c, 'pending') RETURNING id"
                    ),
                    {
                        "tid": state.get("tenant_id", settings.default_tenant_id),
                        "q": query if not reason else f"{query}\n【补充建议】{reason}",
                        "op": state.get("operator_id"),
                        "c": confidence,
                    },
                )
            ).fetchone()
            await db.commit()
            pending_id = str(row[0]) if row else None
    except Exception as e:
        logger.warning("cs_qa.pending_enqueue_failed", error=str(e))

    logger.info("cs_qa.pending_created", pending_id=pending_id, confidence=confidence)
    return {"pending_question_id": pending_id}


# ──────────────────────────────────────────────────────────────
# 节点 10：save_memory — 摘要压缩 + 对话历史落库
# ──────────────────────────────────────────────────────────────

async def save_memory_node(state: CSQAState) -> dict:
    """
    把本轮问答写回 cs_sessions：
      - 轮数超过阈值时压缩成摘要（增量压缩，不重复记录）
      - 会话首次出现时插入记录
    """
    messages = state.get("messages", [])
    answer = state.get("answer", "")

    # 把本轮 AI 回复补进 messages（若还没有）
    msgs = list(messages)
    if answer and not (msgs and isinstance(msgs[-1], AIMessage) and _get_message_content(msgs[-1]) == answer):
        msgs.append(AIMessage(content=answer))

    should_summarize = should_trigger_summary(msgs, threshold=8)
    summary = state.get("existing_summary")
    if should_summarize:
        try:
            summary = await compress_to_summary(msgs[-16:], existing_summary=summary)
        except Exception as e:
            logger.warning("cs_qa.summary_failed", error=str(e))

    try:
        from backend.dependencies import AsyncSessionLocal

        thread_id = build_thread_id(state["operator_id"], state["session_id"])
        async with AsyncSessionLocal() as db:
            existing = (
                await db.execute(
                    text("SELECT id, summary_version FROM cs_sessions WHERE thread_id = :tid"),
                    {"tid": thread_id},
                )
            ).fetchone()
            if existing:
                await db.execute(
                    text(
                        "UPDATE cs_sessions SET summary = :s, "
                        "summary_version = summary_version + :inc, updated_at = NOW() "
                        "WHERE thread_id = :tid"
                    ),
                    {"s": summary, "inc": 1 if should_summarize else 0, "tid": thread_id},
                )
            else:
                await db.execute(
                    text(
                        "INSERT INTO cs_sessions "
                        "(tenant_id, shop_id, operator_id, thread_id, summary, summary_version) "
                        "VALUES (:tid, :shop, :op, :th, :s, :v)"
                    ),
                    {
                        "tid": state.get("tenant_id", settings.default_tenant_id),
                        "shop": state.get("shop_id"),
                        "op": state.get("operator_id"),
                        "th": thread_id,
                        "s": summary,
                        "v": 1 if should_summarize else 0,
                    },
                )
            await db.commit()
    except Exception as e:
        logger.warning("cs_qa.save_memory_failed", error=str(e))

    logger.info(
        "cs_qa.memory_saved",
        summarized=should_summarize,
        messages=len(msgs),
    )
    return {
        "messages": [AIMessage(content=answer)] if answer else [],
        "existing_summary": summary,
        "should_summarize": should_summarize,
    }
