# backend/core/retry.py
# 三层兜底机制：自动重试 → Agent 级降级 → 系统级兜底

import asyncio                                   # 异步：用于超时控制和等待
import time
from functools import wraps                      # @wraps：装饰器里保留原函数的名字/文档
from typing import Callable, Any, Optional       # 类型注解：可调用对象 / 任意 / 可选

from backend.core.exceptions import (            # 引入 3.3 定义的异常（已去掉 Judge0 的 Sandbox 异常）
    LLMAPIError,
    MilvusConnectionError,
    InvalidInputError,
    AuthenticationError,
)
from backend.core.logger import get_logger,configure_logging
logger = get_logger(__name__)

# ── 异常分类 ───────────────────────────────────────────────
# 可重试：多半是短暂故障（网络抖动、超时），重试一下可能就好
RETRYABLE_ERRORS = (
    LLMAPIError,
    MilvusConnectionError,
    TimeoutError,
    ConnectionError,
)
# 不可重试：重试也没用（输入非法、认证失败），应立即抛出
NON_RETRYABLE_ERRORS = (
    InvalidInputError,
    AuthenticationError,
)

MAX_RETRIES = 2                  # 最多重试 2 次（加上首次 = 共 3 次尝试）
RETRY_DELAYS = [1.0, 3.0]        # 第 1 次重试前等 1 秒，第 2 次前等 3 秒
TIMEOUT_PER_ATTEMPT = 5*60       # 单次调用最多等 30 秒，超时算失败

# 带参装饰器  特点：嵌套了三层
# 无参装饰器   特点：嵌套了两层


def with_retry(agent_type: str = ""):
    """三层兜底装饰器工厂。给异步函数套上「重试 → 降级 → 系统兜底」三层保护。

    用法：
        @with_retry(agent_type="qa")
        async def _invoke():
            return await graph.ainvoke(state, config=config)
    """
    def decorator(func: Callable) -> Callable:       # 中间层：接收被装饰的函数
        @wraps(func)                                 # 保留原函数的元信息（名字、docstring）
        async def wrapper(*args, **kwargs) -> Any:   # 最内层：真正的执行逻辑

            # ── 第一层：自动重试 ──────────────────────────
            # last_error可以为Exception类型，也可以为None
            last_error: Optional[Exception] = None   # 记录最后一次的错误，留给后面降级用
            # 系统不会出异常
            # 系统直接崩溃了不可修复
            for attempt in range(MAX_RETRIES + 1):   # 循环 3 次：attempt = 0, 1, 2
                try:
                    """
                        asyncio.wait_for： 给单次函数调用套一个超时；超过 5分钟 秒就抛 TimeoutError
                        在运行的过程如果函数出现相应的异常，也会被抛出来，函数在5分钟时间内执行就会拿到
                        函数的返回结果
                    """
                    result = await asyncio.wait_for(
                        func(*args, **kwargs),  # 被装饰的函数
                        timeout=TIMEOUT_PER_ATTEMPT,
                    )
                    if attempt > 0:                  # 如果是重试后成功的，记一条日志
                        logger.info("retry.succeeded", agent_type=agent_type, attempt=attempt + 1)
                    return result                    # 成功，直接返回，结束

                except NON_RETRYABLE_ERRORS as e:    # 不可重试异常：立即抛出，不再重试
                    logger.warning("retry.non_retryable_error", agent_type=agent_type, error=str(e))
                    raise                            # 原样抛出，交给上层处理

                except Exception as e:               # 其它（可重试）异常
                    last_error = e                   # 记下来
                    if attempt < MAX_RETRIES:        # 还没到上限：等待后重试
                        delay = RETRY_DELAYS[attempt] # 根据尝试次数获取等待时间
                        logger.warning(
                            "retry.attempt_failed", agent_type=agent_type,
                            attempt=attempt + 1, max_retries=MAX_RETRIES, delay=delay, error=str(e),
                        )
                        await asyncio.sleep(delay)   # 等 1s 或 3s 再重试
                    else:                            # 到上限了：记录失败，跳出循环去降级
                        logger.error("retry.all_attempts_failed", agent_type=agent_type, error=str(e))

            # ── 第二层：Agent 级降级 ──────────────────────
            # 客服问答：跳过知识库直接给保守话术并转人工
            # 上架审核/售后工单：一律转人工，不擅自给结论
            # 供应商评估/陪练/文案：提示服务不可用并保留现场
            try:
                fallback_result = await AgentFallbackHandler.handle(  # 按 agent_type 找降级策略
                    agent_type=agent_type, original_error=last_error,
                )
                logger.info("retry.fallback_succeeded", agent_type=agent_type)
                return fallback_result               # 降级成功，返回降级结果
            except Exception as fallback_error:      # 连降级都失败
                logger.error("retry.fallback_failed", agent_type=agent_type, error=str(fallback_error))

            # ── 第三层：系统级兜底 ────────────────────────
            logger.error("retry.system_fallback", agent_type=agent_type, original_error=str(last_error))
            return _system_fallback_response(agent_type)  # 最后的保底，永远不会再失败
        return wrapper
    return decorator



class AgentFallbackHandler:
    """第二层降级：各 Agent 的专项降级策略（尽量保留核心功能，退化为更简单的实现）。"""

    @classmethod
    async def handle(cls, agent_type: str, original_error: Exception) -> Any:
        """根据 agent_type 选择对应的降级策略。"""
        fallback_map = {                              # 类型 → 降级方法 的映射表
            "cs_qa":             cls._cs_qa_fallback,
            "listing_review":    cls._listing_fallback,
            "supplier_audit":    cls._supplier_fallback,
            "cs_training":       cls._training_fallback,
            "aftersale_ticket":  cls._aftersale_fallback,
            "campaign_copy":     cls._campaign_fallback,
        }
        handler = fallback_map.get(agent_type)        # 查表
        if handler:
            return await handler()
        raise original_error                          # 没有对应降级策略，原样抛出（交给系统兜底）

    @classmethod
    async def _cs_qa_fallback(cls) -> dict:
        """客服问答降级：知识库或模型不可用，给保守话术并转人工。"""
        logger.info("fallback.cs_qa_service_unavailable")
        content = "您好，这个问题我需要和仓库确认后回复您，您方便留一下订单号吗？我直接帮您查。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {"answer_mode": "direct", "fallback_used": True},
        }

    @classmethod
    async def _listing_fallback(cls) -> dict:
        """上架审核降级：无法自动审核，整批转人工。"""
        logger.info("fallback.listing_manual_review")
        content = "AI 审核服务暂时不可用，本批次已转人工审核，请审核员按类目规则逐条核对。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {
                "verdict": "fix_required",
                "fallback_used": True,
                "blocking_items": [{"comment": "AI 服务不可用，需人工全量审核"}],
            },
        }

    @classmethod
    async def _supplier_fallback(cls) -> dict:
        """供应商评估降级：提示检查材料，不给出错误结论。"""
        logger.info("fallback.supplier_service_unavailable")
        content = "供应商评估服务暂时不可用。请确认上传的 PDF 是否完整可读（扫描件需先转文字），稍后重试。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {
                "verdict": "conditional",
                "weighted_score": 0,
                "headline": "评估服务不可用，需人工核验",
                "fallback_used": True,
            },
        }

    @classmethod
    async def _training_fallback(cls) -> dict:
        """陪练降级：保留对话记录，给基础反馈。"""
        logger.info("fallback.training_basic_feedback")
        content = "陪练评估服务暂时不可用，本次对话已保存。建议先复盘：是否正面回应了买家诉求、有没有擅自承诺。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {"overall_score": 0, "dimensions": [], "fallback_used": True},
        }

    @classmethod
    async def _aftersale_fallback(cls) -> dict:
        """售后工单降级：不擅自承诺，一律转人工。"""
        logger.info("fallback.aftersale_manual")
        content = "工单已受理，处置方案需人工确认后回复您，我们会在 2 小时内联系您。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {"status": "escalated", "fallback_used": True},
        }

    @classmethod
    async def _campaign_fallback(cls) -> dict:
        """文案生成降级：返回基于商品标题的保守版本，不编造卖点。"""
        logger.info("fallback.campaign_basic")
        content = "文案生成服务暂时不可用，已保留商品信息，请稍后重试或先手工写一版基础标题。"
        return {
            "fallback_used": True,
            "content": content,
            "messages": [_ai_message(content)],
            "structured_output": {"status": "pending_review", "variants": [], "fallback_used": True},
        }


def _ai_message(content: str):
    """构造一条 AIMessage，供 Orchestrator 从最终 State 取文本。"""
    from langchain_core.messages import AIMessage

    return AIMessage(content=content)


def _system_fallback_response(agent_type: str) -> dict:
    """第三层：系统级兜底。所有降级都失败后返回它，保证用户始终能收到响应。"""
    messages = {                                      # 按 agent_type 给不同的友好提示
        "cs_qa":            "非常抱歉，客服问答服务暂时不可用，请稍后再试，或先转人工处理。",
        "listing_review":   "非常抱歉，上架审核服务暂时不可用，提交单已保存，服务恢复后可重新发起。",
        "supplier_audit":   "非常抱歉，供应商评估服务暂时不可用，请稍后重新上传材料。",
        "cs_training":      "非常抱歉，陪练服务暂时不可用，本次对话已保存，请稍后重新开始。",
        "aftersale_ticket": "非常抱歉，工单处置服务暂时不可用，工单已记录，请人工跟进。",
        "campaign_copy":    "非常抱歉，文案生成服务暂时不可用，请稍后重试。",
    }
    content = messages.get(agent_type, "服务暂时不可用，请稍后再试。")  # 找不到就用通用提示
    return {
        "messages": [_ai_message(content)],
        "content": content,
        "fallback_used": True,
        "system_fallback": True,                      # 标记：走到了最后一层系统兜底
        "structured_output": None,
    }

"""
    无参装饰器模板：不改变内部函数代码情况下增加功能
"""
# def decorator(func):
#     def wrapper(*args, **kwargs):
#         start_time = time.time()
#         ret = func(*args, **kwargs)
#         end_time = time.time()
#         print(f"耗时: {end_time - start_time} 秒")
#         return ret
#     return wrapper

"""
   带参装饰器模板：按传进来的参数去选择要装饰的功能
"""

def decorator_with_param(param):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            if param=='time':
                start_time = time.time()
                ret = func(*args, **kwargs)
                end_time = time.time()
                print(f"耗时: {end_time - start_time} 秒")
                return ret
            elif param=='auth':
                user = input("user>>")
                pwd  = input("password>>")
                if user=="admin" and pwd=="123456":
                    ret = func(*args, **kwargs)
                    print("用户验证成功")
                    return ret
                else:
                    print("用户认证失败")
                    return None
            else:
                return None
        return wrapper
    return decorator


# 记录函数执行时间
@decorator_with_param('auth')
def pay():
    time.sleep(2)
    print("支付成功")

if __name__ == '__main__':
    print(pay.__name__)
    # pay()