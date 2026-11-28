# backend/agents/cs_training/nodes.py
#
# 客服话术陪练 Agent 的 7 个节点实现。
#
# 角色约定：
#   HumanMessage = 受训坐席（客服）说的话
#   AIMessage   = AI 扮演的买家说的话
#
# 业务闭环：
#   加载坐席画像与商品资料 → 判断阶段是否推进 → 评估上一句客服回复（双轨）
#     → 生成买家下一句 → （结束则）出能力报告 → 落库 → 记忆压缩

import asyncio
import json
import re
from typing import Any, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from sqlalchemy import text

from backend.agents.cs_training.prompts import (
    CUSTOMER_PERSONA,
    EVALUATE_PROMPT,
    REPORT_PROMPT,
    SESSION_REVIEW_PROMPT,
    SCENE_PRESETS,
    STAGE_GOAL,
)
from backend.agents.cs_training.state import (
    STAGE_MIN_ROUNDS,
    STAGE_ORDER,
    TrainingStage,
    TrainingState,
)
from backend.config import get_settings
from backend.core.llm_factory import get_llm
from backend.core.logger import get_logger
from backend.core.memory import build_thread_id, compress_to_summary, should_trigger_summary

logger = get_logger(__name__)
settings = get_settings()

MAX_TOTAL_ROUNDS = 14  # 总轮数上限，防止无限陪练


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
        logger.warning("cs_training.llm_failed", agent=agent_type, error=str(e))
        return {}


def _next_stage(current: str) -> str:
    try:
        idx = [s.value for s in STAGE_ORDER].index(current)
    except ValueError:
        return TrainingStage.GREETING.value
    return STAGE_ORDER[min(idx + 1, len(STAGE_ORDER) - 1)].value


def _last_human(messages: list[BaseMessage]) -> str:
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            return _msg_text(m)
    return ""


def _last_ai_before_last_human(messages: list[BaseMessage]) -> str:
    """取最后一条客服消息之前的那句买家话（作为评估上下文）。"""
    seen_human = False
    for m in reversed(messages):
        if isinstance(m, HumanMessage) and not seen_human:
            seen_human = True
            continue
        if seen_human and isinstance(m, AIMessage):
            return _msg_text(m)
    return ""


# ──────────────────────────────────────────────────────────────
# 节点 1：load_context — 加载坐席画像 / 商品资料 / 场景
# ──────────────────────────────────────────────────────────────

async def load_context_node(state: TrainingState) -> dict:
    """
    一次性把陪练需要的上下文准备齐：
      - 历史摘要（本会话已有）
      - 商品关键信息（用于判断客服回答是否准确）
      - 上次陪练报告的薄弱项
      - 场景预设（买家身份与诉求）
    """
    existing_summary = state.get("existing_summary")
    product_brief = state.get("product_brief")
    weak_points = list(state.get("weak_points") or [])

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            thread_id = build_thread_id(state["operator_id"], state["session_id"])
            row = (
                await db.execute(
                    text("SELECT summary FROM training_sessions WHERE thread_id = :tid"),
                    {"tid": thread_id},
                )
            ).fetchone()
            existing_summary = row[0] if row else existing_summary

            if state.get("product_id"):
                prow = (
                    await db.execute(
                        text(
                            "SELECT sku_code, title, category_path, price, stock, attributes "
                            "FROM products WHERE id = :pid"
                        ),
                        {"pid": state["product_id"]},
                    )
                ).fetchone()
                if prow:
                    product_brief = (
                        f"SKU：{prow[0]}｜标题：{prow[1]}｜类目：{prow[2] or '-'}｜"
                        f"价格：{prow[3]}｜库存：{prow[4]}｜参数：{prow[5]}"
                    )

            # 上一次已完成的陪练报告里的 must_fix
            prev = (
                await db.execute(
                    text(
                        "SELECT report FROM training_sessions "
                        "WHERE operator_id = :op AND status = 'finished' "
                        "ORDER BY finished_at DESC LIMIT 1"
                    ),
                    {"op": state["operator_id"]},
                )
            ).fetchone()
            if prev and prev[0]:
                report = prev[0] if isinstance(prev[0], dict) else json.loads(prev[0])
                weak_points = list(report.get("must_fix") or [])[:3]
    except Exception as e:
        logger.warning("cs_training.load_context_failed", error=str(e))

    scene_key = state.get("scene_type") or "general"
    scene = SCENE_PRESETS.get(scene_key, SCENE_PRESETS["general"])

    stage = state.get("current_stage") or TrainingStage.GREETING.value
    logger.info(
        "cs_training.context_loaded",
        scene=scene_key,
        stage=stage,
        has_product=bool(product_brief),
        weak_points=len(weak_points),
    )
    return {
        "existing_summary": existing_summary,
        "product_brief": product_brief,
        "weak_points": weak_points,
        "current_stage": stage,
        "stage_round": state.get("stage_round", 0),
        "total_round": state.get("total_round", 0),
        "evaluations": state.get("evaluations") or [],
    }


# ──────────────────────────────────────────────────────────────
# 节点 2：check_stage — 阶段推进判断
# ──────────────────────────────────────────────────────────────

async def check_stage_node(state: TrainingState) -> dict:
    """
    判断是否推进/结束：
      1. 坐席主动说「结束陪练」→ FINISHED
      2. 总轮数超过上限       → FINISHED
      3. 当前阶段轮数达标且出现推进信号 → 下一阶段
      4. 否则原地继续
    """
    messages = state.get("messages") or []
    stage = state.get("current_stage") or TrainingStage.GREETING.value
    stage_round = int(state.get("stage_round", 0) or 0)
    total_round = int(state.get("total_round", 0) or 0)

    if stage == TrainingStage.FINISHED.value:
        return {"current_stage": stage}

    agent_reply = _last_human(messages)
    total_round += 1
    stage_round += 1

    # ── 结束条件 ──────────────────────────────────────────────
    if any(k in agent_reply for k in ("结束陪练", "结束面试", "结束训练", "不练了")):
        logger.info("cs_training.finished_by_user", round=total_round)
        return {
            "current_stage": TrainingStage.FINISHED.value,
            "total_round": total_round,
            "stage_round": stage_round,
        }

    if total_round >= MAX_TOTAL_ROUNDS:
        logger.info("cs_training.finished_by_limit", round=total_round)
        return {
            "current_stage": TrainingStage.FINISHED.value,
            "total_round": total_round,
            "stage_round": stage_round,
        }

    # ── 推进条件 ──────────────────────────────────────────────
    min_rounds = STAGE_MIN_ROUNDS.get(stage, 2)
    latest = state.get("latest_evaluation") or {}
    quality_ok = (
        int(latest.get("compliance_score", 0) or 0) >= 60
        and not (latest.get("flags") or [])
    )

    if stage_round >= min_rounds and quality_ok:
        nxt = _next_stage(stage)
        if nxt == TrainingStage.FINISHED.value:
            logger.info("cs_training.finished_all_stages", round=total_round)
            return {
                "current_stage": TrainingStage.FINISHED.value,
                "total_round": total_round,
                "stage_round": 0,
            }
        logger.info(
            "cs_training.stage_advanced",
            from_stage=stage, to_stage=nxt, round=total_round,
        )
        return {"current_stage": nxt, "stage_round": 0, "total_round": total_round}

    logger.info("cs_training.stage_hold", stage=stage, stage_round=stage_round)
    return {"stage_round": stage_round, "total_round": total_round}


# ──────────────────────────────────────────────────────────────
# 节点 3：evaluate_reply — 双轨评估
# ──────────────────────────────────────────────────────────────

async def evaluate_reply_node(state: TrainingState) -> dict:
    """
    对新入的一句客服回复做双轨评分：话术规范 + 情绪安抚。
    低分不会阻断流程，只记录到 evaluations，最后进报告。
    """
    messages = state.get("messages") or []
    agent_reply = _last_human(messages)
    if not agent_reply.strip():
        return {"latest_evaluation": {}, "fallback_used": state.get("fallback_used", False)}

    buyer_message = _last_ai_before_last_human(messages)
    stage = state.get("current_stage") or TrainingStage.GREETING.value

    data = await _llm_json("training", EVALUATE_PROMPT.format(
        stage=stage,
        stage_goal=STAGE_GOAL.get(stage, ""),
        buyer_message=buyer_message or "（开场，买家还没说话）",
        agent_reply=agent_reply,
    ), temperature=0.1)

    if not data:
        # 降级：给中位分，标记需人工回看
        data = {
            "compliance_score": 60,
            "empathy_score": 60,
            "strengths": [],
            "improvements": ["AI 评估失败，建议回看本次对话"],
            "flags": ["评估降级"],
        }

    evaluation = {
        "round": state.get("total_round", 0),
        "stage": stage,
        "buyer_message": buyer_message[:200],
        "agent_reply": agent_reply[:400],
        "compliance_score": int(data.get("compliance_score", 60) or 60),
        "empathy_score": int(data.get("empathy_score", 60) or 60),
        "strengths": data.get("strengths") or [],
        "improvements": data.get("improvements") or [],
        "flags": data.get("flags") or [],
    }

    evaluations = list(state.get("evaluations") or [])
    evaluations.append(evaluation)

    logger.info(
        "cs_training.evaluated",
        round=evaluation["round"],
        compliance=evaluation["compliance_score"],
        empathy=evaluation["empathy_score"],
        flags=len(evaluation["flags"]),
    )
    return {"latest_evaluation": evaluation, "evaluations": evaluations}


# ──────────────────────────────────────────────────────────────
# 节点 4：generate_customer_reply — AI 扮演买家
# ──────────────────────────────────────────────────────────────

def _build_persona_system(state: TrainingState) -> str:
    scene = SCENE_PRESETS.get(state.get("scene_type") or "general", SCENE_PRESETS["general"])
    stage = state.get("current_stage") or TrainingStage.GREETING.value

    known = scene["known_facts"]
    if state.get("product_brief"):
        known += f"；商品信息：{state['product_brief'][:200]}"

    content = CUSTOMER_PERSONA.format(
        buyer_role=scene["buyer_role"],
        buyer_goal=scene["buyer_goal"],
        persona=scene["persona"],
        known_facts=known,
    )
    content += f"\n\n【当前对话阶段】{stage}——{STAGE_GOAL.get(stage, '')}"
    if state.get("existing_summary"):
        content += f"\n\n【你已经透露过的信息】\n{state['existing_summary']}"
    return content


def _stage_hint(stage: str) -> str:
    return {
        TrainingStage.GREETING.value: "现在刚开始对话，你说出进店的第一句话（打招呼并提出一个模糊需求）。",
        TrainingStage.PRODUCT.value: "就商品的具体参数/适配/库存追问一个细节，看客服答得准不准。",
        TrainingStage.OBJECTION.value: "找一个明确的不购买理由施压（价格/质量/竞品/时效），看客服怎么接。",
        TrainingStage.CLOSING.value: "你已经被说服得差不多了，给一个临门一脚的机会（比如问优惠、问什么时候发货），看他会不会推进成交。",
    }.get(stage, "继续按角色回应。")


async def generate_customer_reply_node(state: TrainingState) -> dict:
    """
    生成买家下一句话。
    这是「陪练」的核心：客服说一句，AI 立刻以买家身份回一句，
    难度随阶段递进（开场 → 参数 → 异议 → 成交）。
    """
    messages = state.get("messages") or []
    stage = state.get("current_stage") or TrainingStage.GREETING.value

    system = SystemMessage(content=_build_persona_system(state))
    history = messages[-8:]

    llm = get_llm("training", temperature=0.7, streaming=True)
    try:
        resp = await llm.ainvoke(
            [system, *history, HumanMessage(content=f"（内部提示，不要直接复述）{_stage_hint(stage)}")]
        )
        reply = _msg_text(resp).strip()
    except Exception as e:
        logger.error("cs_training.generate_reply_failed", error=str(e))
        reply = "嗯……你这么说我还是有点犹豫，能再具体说说吗？"

    # 去掉模型可能带出的舞台说明
    reply = re.sub(r"^[（(].*?[）)]\s*", "", reply).strip() or reply

    logger.info("cs_training.reply_generated", stage=stage, length=len(reply))
    return {"messages": [AIMessage(content=reply)], "fallback_used": state.get("fallback_used", False)}


# ──────────────────────────────────────────────────────────────
# 节点 5：generate_report — 生成能力报告
# ──────────────────────────────────────────────────────────────

async def generate_report_node(state: TrainingState) -> dict:
    """汇总逐轮评估，生成四维能力报告。"""
    evaluations = state.get("evaluations") or []
    compact = [
        {
            "stage": e.get("stage"),
            "compliance": e.get("compliance_score"),
            "empathy": e.get("empathy_score"),
            "strengths": e.get("strengths"),
            "improvements": e.get("improvements"),
            "flags": e.get("flags"),
            "agent_reply": e.get("agent_reply", "")[:120],
        }
        for e in evaluations
    ]

    data = await _llm_json("training", REPORT_PROMPT.format(
        operator_id=state.get("operator_id"),
        scene_type=state.get("scene_type") or "general",
        total_round=state.get("total_round", len(evaluations)),
        evaluations=json.dumps(compact, ensure_ascii=False, indent=1),
    ), temperature=0.2)

    if not data or not data.get("dimensions"):
        # 降级：用双轨均分拼四维
        comp = [e.get("compliance_score", 60) for e in evaluations] or [60]
        emp = [e.get("empathy_score", 60) for e in evaluations] or [60]
        data = {
            "dimensions": [
                {"name": "需求挖掘", "score": int(sum(emp) / len(emp)), "evidence": "按情绪安抚分估算"},
                {"name": "商品专业度", "score": int(sum(comp) / len(comp)), "evidence": "按话术规范分估算"},
                {"name": "异议处理", "score": int(sum(comp) / len(comp)), "evidence": "按话术规范分估算"},
                {"name": "成交推进", "score": int(sum(emp) / len(emp)), "evidence": "按情绪安抚分估算"},
            ],
            "overall_score": int((sum(comp) / len(comp) + sum(emp) / len(emp)) / 2),
            "must_fix": ["评估降级，建议人工回看本次对话"],
            "scripts": [],
            "summary": "本次为降级报告，仅供参考",
        }

    overall = int(data.get("overall_score", 0) or 0)
    if not overall:
        dims = data.get("dimensions") or []
        overall = int(sum(d.get("score", 0) for d in dims) / max(len(dims), 1))

    report = {**data, "overall_score": overall, "scene_type": state.get("scene_type")}
    logger.info(
        "cs_training.report_generated",
        overall=overall,
        dimensions=len(report.get("dimensions") or []),
    )
    return {"report": report, "overall_score": overall, "fallback_used": state.get("fallback_used", False)}


# ──────────────────────────────────────────────────────────────
# 节点 6：save_report — 报告落库
# ──────────────────────────────────────────────────────────────

async def save_report_node(state: TrainingState) -> dict:
    report = state.get("report") or {}
    overall = int(report.get("overall_score", state.get("overall_score", 0)) or 0)

    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            thread_id = build_thread_id(state["operator_id"], state["session_id"])
            exists = (
                await db.execute(
                    text("SELECT id FROM training_sessions WHERE thread_id = :tid"),
                    {"tid": thread_id},
                )
            ).fetchone()

            if exists:
                await db.execute(
                    text(
                        "UPDATE training_sessions SET report = CAST(:r AS JSONB), overall_score = :s, "
                        "status = 'finished', finished_at = NOW(), updated_at = NOW() "
                        "WHERE thread_id = :tid"
                    ),
                    {"r": json.dumps(report, ensure_ascii=False), "s": overall, "tid": thread_id},
                )
            else:
                await db.execute(
                    text(
                        "INSERT INTO training_sessions "
                        "(tenant_id, operator_id, session_id, thread_id, scene_type, product_id, "
                        " report, overall_score, status, finished_at) VALUES "
                        "(:tid, :op, :sid, :th, :scene, :pid, CAST(:r AS JSONB), :s, 'finished', NOW())"
                    ),
                    {
                        "tid": state.get("tenant_id", settings.default_tenant_id),
                        "op": state.get("operator_id"),
                        "sid": state.get("session_id"),
                        "th": thread_id,
                        "scene": state.get("scene_type") or "general",
                        "pid": state.get("product_id"),
                        "r": json.dumps(report, ensure_ascii=False),
                        "s": overall,
                    },
                )
            await db.commit()
    except Exception as e:
        logger.warning("cs_training.save_report_failed", error=str(e))

    dims = report.get("dimensions") or []
    content = f"陪练结束，综合得分 {overall} 分。\n"
    if dims:
        content += "\n".join(f"- {d.get('name')}：{d.get('score')} 分" for d in dims)
    if report.get("must_fix"):
        content += "\n\n必须改掉：\n" + "\n".join(f"- {m}" for m in report["must_fix"][:3])
    if report.get("scripts"):
        content += "\n\n可直接用的话术：\n" + "\n".join(f"- {s}" for s in report["scripts"][:3])

    logger.info("cs_training.report_saved", overall=overall)
    return {
        "report_saved": True,
        "messages": [AIMessage(content=content)],
        "structured_output": {
            "overall_score": overall,
            "dimensions": dims,
            "must_fix": report.get("must_fix") or [],
            "scripts": report.get("scripts") or [],
            "summary": report.get("summary", ""),
            "scene_type": state.get("scene_type"),
        },
    }


# ──────────────────────────────────────────────────────────────
# 节点 7：save_memory — 记忆压缩
# ──────────────────────────────────────────────────────────────

async def save_memory_node(state: TrainingState) -> dict:
    messages = state.get("messages") or []
    summary = state.get("existing_summary")
    should = should_trigger_summary(messages, threshold=8)
    if should:
        try:
            summary = await compress_to_summary(messages[-16:], existing_summary=summary)
        except Exception as e:
            logger.warning("cs_training.summary_failed", error=str(e))

    if summary:
        try:
            from backend.dependencies import AsyncSessionLocal

            async with AsyncSessionLocal() as db:
                thread_id = build_thread_id(state["operator_id"], state["session_id"])
                await db.execute(
                    text(
                        "UPDATE training_sessions SET summary = :s, updated_at = NOW() "
                        "WHERE thread_id = :tid"
                    ),
                    {"s": summary, "tid": thread_id},
                )
                await db.commit()
        except Exception as e:
            logger.warning("cs_training.save_memory_failed", error=str(e))

    logger.info("cs_training.memory_saved", summarized=should, messages=len(messages))
    return {"existing_summary": summary}


# ──────────────────────────────────────────────────────────────
# 抽检模式：读真实会话 + 整段质检
# ──────────────────────────────────────────────────────────────

async def load_conversation_node(state: TrainingState) -> dict:
    """
    抽检模式入口：从 conversations 表读一段真实会话。

    角色映射与演练模式保持一致（HumanMessage = 客服，AIMessage = 买家），
    这样下游"取最后一条客服发言"的评分逻辑可以原样复用。
    """
    sid = state.get("inspect_session_id") or state.get("session_id")
    rows = []
    try:
        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            res = await db.execute(
                text("SELECT question, answer FROM conversations WHERE session_id = :sid ORDER BY id"),
                {"sid": sid},
            )
            rows = res.fetchall()
    except Exception as e:
        logger.warning("cs_training.load_conversation_failed", error=str(e))

    if not rows:
        logger.info("cs_training.inspect_empty", session_id=sid)
        return {"review_mode": "inspect", "messages": [], "total_round": 0, "fallback_used": True}

    messages: list[BaseMessage] = []
    for question, answer in rows:
        messages.append(AIMessage(content=question or ""))    # 买家
        messages.append(HumanMessage(content=answer or ""))   # 客服

    logger.info("cs_training.inspect_loaded", session_id=sid, rounds=len(rows))
    return {
        "review_mode": "inspect",
        "messages": messages,
        "total_round": len(rows),
        "scene_type": state.get("scene_type") or "inspect",
    }


async def evaluate_session_node(state: TrainingState) -> dict:
    """对整段真实会话打一次分，产出与逐轮评估同结构的记录，供报告节点复用"""
    messages = state.get("messages") or []
    if not messages:
        return {"evaluations": [], "latest_evaluation": None, "fallback_used": True}

    lines = []
    for m in messages:
        role = "客服" if isinstance(m, HumanMessage) else "买家"
        content = m.content if isinstance(m.content, str) else str(m.content)
        lines.append(f"{role}：{content}")

    data = await _llm_json("training",
                           SESSION_REVIEW_PROMPT.format(conversation="\n".join(lines)),
                           temperature=0.1)
    if not data:
        data = {
            "compliance_score": 60,
            "empathy_score": 60,
            "strengths": [],
            "improvements": ["质检未完成，建议人工回看"],
            "flags": [],
            "summary": "自动质检失败",
        }

    evaluation = {
        "stage": "会话整体",
        "compliance_score": data.get("compliance_score", 60),
        "empathy_score": data.get("empathy_score", 60),
        "strengths": data.get("strengths", []),
        "improvements": data.get("improvements", []),
        "flags": data.get("flags", []),
        "agent_reply": "\n".join(lines)[:120],
    }
    logger.info("cs_training.session_scored",
                compliance=evaluation["compliance_score"],
                empathy=evaluation["empathy_score"])
    return {"evaluations": [evaluation], "latest_evaluation": evaluation}
