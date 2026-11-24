# backend/core/user_profile.py
"""
用户偏好的「小档案」

解决的问题：
    MemorySaver 记的是「这次对话」，会话结束就没了。
    但运营是天天来的，他习惯用表格看结论、习惯按万元报价，这些不该每次重说。

做法（刻意做轻，不做三层记忆那套）：
    一张表，一个人一份，记几条稳定习惯。
    写入时不覆盖旧值，只把旧值标成失效，所以能查历史。
    抽取用规则，不调模型——省钱、可测、可解释。

失败策略：任何异常都吞掉并返回空，档案不可用不影响主流程。
"""
import re
from typing import Optional

from langchain_core.messages import SystemMessage
from sqlalchemy import text

from backend.core.logger import get_logger

logger = get_logger(__name__)

# ── 认识哪些偏好 ────────────────────────────────────────────────
# 结构：偏好名 -> {归一化取值: [用户可能说的说法]}
PREFERENCE_RULES: dict[str, dict[str, list[str]]] = {
    "输出格式": {
        "表格": ["表格", "用表", "表格式"],
        "列表": ["列表", "分条", "逐条"],
        "图表": ["图表", "柱状图", "饼图", "折线图"],
        "纯文本": ["纯文本", "一段话", "别用表格"],
    },
    "金额单位": {
        "万元": ["万元", "按万", "以万为单位"],
        "元": ["按元", "精确到元"],
    },
    "详细程度": {
        "简洁": ["简洁", "简短", "简要", "别啰嗦"],
        "详细": ["详细", "展开讲", "说细一点"],
    },
}

# 否定词：出现在说法前面就不算数（「不要表格」不能被识别成喜欢表格）
_NEGATION = ("不", "别", "勿", "无需", "不用", "不需要")


def extract_preferences(text: str) -> dict[str, str]:
    """
    从用户这句话里抽稳定偏好。抽不到返回空字典。

    只做「说法 → 归一化取值」的映射，不做理解。
    例：「以后结论都用表格，金额按万元」→ {"输出格式": "表格", "金额单位": "万元"}
    """
    if not text:
        return {}

    found: dict[str, str] = {}
    for pref_name, options in PREFERENCE_RULES.items():
        for value, aliases in options.items():
            for alias in aliases:
                idx = text.find(alias)
                if idx < 0:
                    continue
                # 检查前面两三个字符里有没有否定词
                head = text[max(0, idx - 3):idx]
                if any(neg in head for neg in _NEGATION):
                    continue
                found[pref_name] = value
                break
            if pref_name in found:
                break
    return found


def build_profile_message(prefs: dict[str, str]) -> Optional[SystemMessage]:
    """把档案拼成一句背景说明；没有档案就返回 None，不占上下文"""
    if not prefs:
        return None
    items = "，".join(f"{k}偏好{ v }" for k, v in prefs.items())
    return SystemMessage(content=f"【这位同事的历史偏好】{items}。在满足当前要求的前提下沿用这些偏好。")


# ── 存储 ───────────────────────────────────────────────────────
async def ensure_table() -> bool:
    """建表，幂等。数据库不可用返回 False，调用方据此跳过档案功能"""
    from backend.dependencies import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_profiles (
                    id            BIGSERIAL PRIMARY KEY,
                    user_id       VARCHAR(64)  NOT NULL,
                    tenant_id     VARCHAR(64)  NOT NULL,
                    pref_key      VARCHAR(64)  NOT NULL,
                    pref_value    VARCHAR(128) NOT NULL,
                    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
                    invalidated_at TIMESTAMPTZ
                )
            """))
            await session.execute(text("""
                CREATE INDEX IF NOT EXISTS idx_user_profiles_lookup
                ON user_profiles (user_id, tenant_id, invalidated_at)
            """))
            await session.commit()
        return True
    except Exception as exc:
        logger.warning("profile.ensure_table_failed", error=str(exc))
        return False


async def load_profile(user_id: str, tenant_id: str) -> dict[str, str]:
    """读这个人当前生效的偏好；读不到就返回空字典"""
    from backend.dependencies import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT pref_key, pref_value
                FROM user_profiles
                WHERE user_id = :uid AND tenant_id = :tid AND invalidated_at IS NULL
                ORDER BY updated_at DESC
            """), {"uid": user_id, "tid": tenant_id})
            return {r[0]: r[1] for r in rows.fetchall()}
    except Exception as exc:
        logger.warning("profile.load_failed", error=str(exc))
        return {}


async def save_preferences(user_id: str, tenant_id: str, prefs: dict[str, str]) -> int:
    """
    存偏好。同一个偏好有新值时，旧的那条标成失效而不是删掉，
    这样能回答「他三个月前习惯用什么格式」。

    返回实际写入的条数。
    """
    if not prefs:
        return 0

    from backend.dependencies import AsyncSessionLocal

    written = 0
    try:
        async with AsyncSessionLocal() as session:
            current = await session.execute(text("""
                SELECT pref_key, pref_value
                FROM user_profiles
                WHERE user_id = :uid AND tenant_id = :tid AND invalidated_at IS NULL
            """), {"uid": user_id, "tid": tenant_id})
            current_map = {r[0]: r[1] for r in current.fetchall()}

            for key, value in prefs.items():
                if current_map.get(key) == value:
                    continue   # 没变化，不产生新版本

                # 旧值标失效
                await session.execute(text("""
                    UPDATE user_profiles SET invalidated_at = NOW()
                    WHERE user_id = :uid AND tenant_id = :tid
                      AND pref_key = :k AND invalidated_at IS NULL
                """), {"uid": user_id, "tid": tenant_id, "k": key})

                await session.execute(text("""
                    INSERT INTO user_profiles (user_id, tenant_id, pref_key, pref_value)
                    VALUES (:uid, :tid, :k, :v)
                """), {"uid": user_id, "tid": tenant_id, "k": key, "v": value})
                written += 1

            await session.commit()
        if written:
            logger.info("profile.saved", user_id=user_id, keys=list(prefs.keys()), count=written)
        return written
    except Exception as exc:
        logger.warning("profile.save_failed", error=str(exc))
        return 0


async def remember_from_text(user_id: str, tenant_id: str, text_content: str) -> dict[str, str]:
    """从一句话里抽偏好并落库；这是编排层唯一需要调用的写入口"""
    prefs = extract_preferences(text_content)
    if prefs:
        await save_preferences(user_id, tenant_id, prefs)
    return prefs


if __name__ == "__main__":
    cases = [
        "以后结论都用表格，金额按万元",
        "别用表格，我要纯文本，简洁一点",
        "这个供应商怎么样",
        "详细说一下，用柱状图展示",
    ]
    for c in cases:
        print(c, "→", extract_preferences(c))
