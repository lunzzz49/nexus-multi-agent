# backend/core/orchestrator.py
# Orchestrator：Agent 编排服务
# 职责：接收 API 层请求 → 意图路由 → 单 Agent 直达 / 多 Agent 串联 Pipeline

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from backend.core.exceptions import PipelineError
from backend.core.logger import get_logger
from backend.core.retry import with_retry

logger = get_logger(__name__)


class ExecutionMode(str, Enum):
    """执行模式：决定一个请求怎么跑。"""
    SINGLE   = "single"     # 单 Agent 直达（最常见）
    PIPELINE = "pipeline"   # 多 Agent 串联（如新品上架全链路）
    CLARIFY  = "clarify"    # 澄清对话（意图不明，需追问）


class AgentType(str, Enum):
    """六个 Agent 的类型标识（继承 str，可直接当字符串用）。"""
    CS_QA            = "cs_qa"             # 智能客服问答
    LISTING_REVIEW   = "listing_review"    # 商品上架合规审核
    SUPPLIER_AUDIT   = "supplier_audit"    # 供应商准入评估
    CS_TRAINING      = "cs_training"       # 客服话术陪练
    AFTERSALE_TICKET = "aftersale_ticket"  # 售后工单处置
    CAMPAIGN_COPY    = "campaign_copy"     # 营销文案生成


class AgentRequest(BaseModel):
    """所有 Agent 请求的统一入参 Schema"""
    operator_id:   str = Field(..., description="发起请求的运营 / 客服 ID")
    tenant_id:     str = Field(default="tenant_default", description="租户 ID")
    session_id:    str = Field(..., description="会话 ID，用于 thread_id 拼接")
    agent_type:    AgentType = Field(..., description="目标 Agent 类型")
    user_message:  str = Field(..., description="用户输入的原始文本")
    # 拓展字段：每个业务 Agent 自定义字段通过该字段传递（数据总线）
    context:       dict[str, Any] = Field(default_factory=dict, description="附加上下文（文件路径/订单号/商品 ID 等）")
    pipeline_mode: bool = Field(default=False, description="是否强制走串联 Pipeline")

    @property
    def thread_id(self) -> str:
        """LangGraph Checkpointer 使用的线程 ID（与各 Agent 的 build_thread_id 格式一致）"""
        return f"operator_{self.operator_id}_session_{self.session_id}"


class AgentResponse(BaseModel):
    """所有 Agent 响应的统一出参 Schema"""
    success:       bool = Field(..., description="执行是否成功")
    agent_type:    AgentType = Field(..., description="实际执行的 Agent 类型")
    content:       str = Field(default="", description="主要文本响应内容")
    structured:    Optional[dict[str, Any]] = Field(default=None, description="结构化数据（评分/报告等）")
    fallback_used: bool = Field(default=False, description="是否触发了降级处理")
    error_msg:     Optional[str] = Field(default=None, description="失败时的错误信息")
    metadata:      dict[str, Any] = Field(default_factory=dict, description="附加元数据")


class PipelineResult(BaseModel):
    """多 Agent 串联 Pipeline 的聚合结果"""
    steps:    list[AgentResponse] = Field(default_factory=list, description="各步骤结果列表")
    combined: dict[str, Any] = Field(default_factory=dict, description="聚合后的最终数据")


class Orchestrator:
    """
    Agent 编排服务。

    职责：
        - 单 Agent 模式：直接调用对应 Agent 的 LangGraph 图
        - 串联 Pipeline 模式：按顺序调用多个 Agent，前序输出注入后序输入
        - 澄清对话模式：返回结构化追问，等待用户补充信息后重新路由

    所有 Agent 图在首次使用时懒加载，避免启动时全量加载占用资源。
    """

    def __init__(self):
        # Agent 图注册表（懒加载，key=AgentType，value=编译后的 LangGraph）
        self._agent_graphs: dict[AgentType, Any] = {}

        # 串联 Pipeline 定义（触发条件 → Agent 执行顺序）
        self._pipelines: dict[str, list[AgentType]] = {
            # 新品上架全链路：先验供应商资质，再走上架合规，最后产文案
            "product_launch": [
                AgentType.SUPPLIER_AUDIT,
                AgentType.LISTING_REVIEW,
                AgentType.CAMPAIGN_COPY,
            ],
            # 售后闭环：客服先答，答不上来才转工单处置
            "after_sale_loop": [
                AgentType.CS_QA,
                AgentType.AFTERSALE_TICKET,
            ],
            # 内容返工：审核不合格的文案，直接进文案重写
            "content_refresh": [
                AgentType.LISTING_REVIEW,
                AgentType.CAMPAIGN_COPY,
            ],
        }

        logger.info("orchestrator.initialized", agents=len(AgentType), pipelines=len(self._pipelines))

    def _get_agent_graph(self, agent_type: AgentType) -> Any:
        """懒加载 Agent 的 LangGraph 编译图（首次访问时构建，之后复用缓存）。"""
        if agent_type not in self._agent_graphs:
            if agent_type == AgentType.CS_QA:
                from backend.agents.cs_qa.graph import build_cs_qa_graph
                self._agent_graphs[agent_type] = build_cs_qa_graph()

            elif agent_type == AgentType.LISTING_REVIEW:
                from backend.agents.listing_review.graph import build_listing_review_graph
                self._agent_graphs[agent_type] = build_listing_review_graph()

            elif agent_type == AgentType.SUPPLIER_AUDIT:
                from backend.agents.supplier_audit.graph import build_supplier_audit_graph
                self._agent_graphs[agent_type] = build_supplier_audit_graph()

            elif agent_type == AgentType.CS_TRAINING:
                from backend.agents.cs_training.graph import build_cs_training_graph
                self._agent_graphs[agent_type] = build_cs_training_graph()

            elif agent_type == AgentType.AFTERSALE_TICKET:
                from backend.agents.aftersale_ticket.graph import build_aftersale_ticket_graph
                self._agent_graphs[agent_type] = build_aftersale_ticket_graph()

            elif agent_type == AgentType.CAMPAIGN_COPY:
                from backend.agents.campaign_copy.graph import build_campaign_copy_graph
                self._agent_graphs[agent_type] = build_campaign_copy_graph()

            else:
                raise ValueError(f"未知 AgentType: {agent_type}")

            logger.info("orchestrator.agent_graph_loaded", agent_type=agent_type.value)

        return self._agent_graphs[agent_type]

    async def handle(self, request: AgentRequest) -> AgentResponse:
        """
        统一请求处理入口。

        流程：
            1. 判断执行模式（单 Agent / Pipeline）
            2. 分发到对应执行方法
            3. 返回统一格式的 AgentResponse
        """
        logger.info(
            "orchestrator.handle_start",
            agent_type=request.agent_type.value,
            operator_id=request.operator_id,
            pipeline_mode=request.pipeline_mode,
        )

        try:
            if request.pipeline_mode:
                result = await self._run_pipeline(request)
                return self._aggregate_pipeline(result, request)
            return await self._run_single_agent(request)

        except Exception as e:
            logger.error(
                "orchestrator.handle_failed",
                agent_type=request.agent_type.value,
                error=str(e),
                exc_info=True,
            )
            return AgentResponse(
                success=False,
                agent_type=request.agent_type,
                content="系统处理请求时遇到问题，请稍后再试。",
                error_msg=str(e),
            )

    async def _run_single_agent(self, request: AgentRequest) -> AgentResponse:
        """
        单 Agent 直达模式：直接调用目标 Agent 的 LangGraph 图。
        用 with_retry 包装，自动处理重试与降级。
        """
        graph = self._get_agent_graph(request.agent_type)

        # 读这个人的历史偏好，拼成一条系统消息放在最前。
        # 档案不可用时（数据库没起、没建表）静默跳过，不影响主流程。
        opening_messages = []
        try:
            from backend.core.user_profile import build_profile_message, load_profile
            profile = await load_profile(request.operator_id, request.tenant_id)
            profile_message = build_profile_message(profile)
            if profile_message:
                opening_messages.append(profile_message)
                logger.info("orchestrator.profile_injected", keys=list(profile.keys()))
        except Exception as exc:
            logger.warning("orchestrator.profile_load_skipped", error=str(exc))
        opening_messages.append(HumanMessage(content=request.user_message))

        # 构建 LangGraph 输入 State（统一三件套 + context 展开）
        initial_state = {
            "messages": opening_messages,
            "operator_id": request.operator_id,
            "tenant_id": request.tenant_id,
            "session_id": request.session_id,
            **request.context,
        }

        config = {"configurable": {"thread_id": request.thread_id}}

        @with_retry(agent_type=request.agent_type.value)
        async def _invoke():
            return await graph.ainvoke(initial_state, config=config)

        result_state = await _invoke()

        # 从这轮话里抽出稳定偏好存进档案（规则抽取，不调模型；失败不影响返回）
        try:
            from backend.core.user_profile import remember_from_text
            learned = await remember_from_text(
                request.operator_id, request.tenant_id, request.user_message
            )
            if learned:
                logger.info("orchestrator.profile_learned", prefs=learned)
        except Exception as exc:
            logger.warning("orchestrator.profile_save_skipped", error=str(exc))

        # 命中 interrupt（HitL）时 result_state 里没有 messages，只有 __interrupt__
        interrupt_info = result_state.get("__interrupt__") if isinstance(result_state, dict) else None
        if interrupt_info:
            payload = interrupt_info[0].value if isinstance(interrupt_info, (list, tuple)) else interrupt_info
            return AgentResponse(
                success=True,
                agent_type=request.agent_type,
                content="该流程需要人工确认后继续。",
                structured={
                    "status": "pending_human",
                    "interrupt": payload,
                },
                metadata={"thread_id": request.thread_id, "awaiting_human": True},
            )

        last_message = result_state.get("messages", [])[-1] if result_state.get("messages") else None
        content = ""
        if last_message is not None:
            content = last_message.text if hasattr(last_message, "text") else str(last_message.content)

        return AgentResponse(
            success=True,
            agent_type=request.agent_type,
            content=content,
            structured=result_state.get("structured_output"),
            fallback_used=result_state.get("fallback_used", False),
            metadata={
                "thread_id": request.thread_id,
                "fallback_used": result_state.get("fallback_used", False),
            },
        )

    async def _run_pipeline(self, request: AgentRequest) -> PipelineResult:
        """
        多 Agent 串联 Pipeline 模式。

        前序 Agent 的 structured_output 自动注入后序 Agent 的 context，
        并支持业务阈值中断（如前序评分不达标则不进入下一步）。
        """
        pipeline_key = request.context.get("pipeline_key", "product_launch")

        if pipeline_key not in self._pipelines:
            raise PipelineError(f"未知 Pipeline 类型: {pipeline_key}")

        agent_sequence = self._pipelines[pipeline_key]
        result = PipelineResult()
        current_context = dict(request.context)

        for idx, agent_type in enumerate(agent_sequence):
            step_request = AgentRequest(
                operator_id=request.operator_id,
                tenant_id=request.tenant_id,
                session_id=f"{request.session_id}_step{idx}",
                agent_type=agent_type,
                user_message=request.user_message,
                context=current_context,
                pipeline_mode=False,
            )

            logger.info(
                "orchestrator.pipeline_step_start",
                step=idx + 1, total=len(agent_sequence), agent_type=agent_type.value,
            )

            step_response = await self._run_single_agent(step_request)
            result.steps.append(step_response)

            if not step_response.success:
                logger.warning(
                    "orchestrator.pipeline_step_failed",
                    step=idx + 1, agent_type=agent_type.value, error=step_response.error_msg,
                )
                break

            if step_response.structured:
                current_context[f"{agent_type.value}_result"] = step_response.structured
                logger.info(
                    "orchestrator.pipeline_context_passed",
                    from_agent=agent_type.value,
                    keys=list(step_response.structured.keys())[:8],
                )

                # ★ 业务中断①：供应商资质不达标 → 不进入上架与营销
                if agent_type == AgentType.SUPPLIER_AUDIT:
                    score = step_response.structured.get("weighted_score", 100)
                    verdict = step_response.structured.get("verdict")
                    if verdict == "reject" or (isinstance(score, (int, float)) and score < 60):
                        logger.info(
                            "orchestrator.pipeline_threshold_not_met",
                            gate="supplier", score=score, verdict=verdict,
                        )
                        break

                # ★ 业务中断②：客服已直接解决 → 不需要转售后工单
                if agent_type == AgentType.CS_QA:
                    if not step_response.structured.get("pending_question_id"):
                        logger.info("orchestrator.pipeline_resolved_by_qa")
                        break
                    current_context.setdefault("ticket_text", request.user_message)
                    current_context.setdefault("order_no", request.context.get("order_no"))

                # ★ 业务中断③：上架审核已通过 → 无需返工文案
                if agent_type == AgentType.LISTING_REVIEW and pipeline_key == "content_refresh":
                    if step_response.structured.get("verdict") == "pass":
                        logger.info("orchestrator.pipeline_listing_passed")
                        break
                    current_context.setdefault("product_id", request.context.get("product_id"))

        return result

    def _aggregate_pipeline(
        self,
        pipeline_result: PipelineResult,
        request: AgentRequest,
    ) -> AgentResponse:
        """聚合 Pipeline 各步骤结果，返回统一 AgentResponse。"""
        combined = {}
        all_contents = []
        any_success = False

        for idx, step in enumerate(pipeline_result.steps):
            step_key = f"step_{idx + 1}"
            combined[step_key] = {
                "agent_type": step.agent_type.value,
                "success": step.success,
                "structured": step.structured,
            }
            if step.success:
                any_success = True
                if step.content:
                    all_contents.append(step.content)

        return AgentResponse(
            success=any_success,
            agent_type=request.agent_type,
            content="\n\n---\n\n".join(all_contents),
            structured=combined,
            fallback_used=any(s.fallback_used for s in pipeline_result.steps),
            metadata={"pipeline_steps": len(pipeline_result.steps)},
        )

    async def resume_human(self, request: AgentRequest, decision: dict[str, Any]) -> AgentResponse:
        """
        恢复被 interrupt 中断的流程（HitL 审批）。
        decision 结构由各 Agent 的 xxxDecision 定义。
        """
        from langgraph.types import Command

        graph = self._get_agent_graph(request.agent_type)
        config = {"configurable": {"thread_id": request.thread_id}}

        try:
            result_state = await graph.ainvoke(Command(resume=decision), config=config)
        except Exception as e:
            logger.error("orchestrator.resume_failed", error=str(e), exc_info=True)
            return AgentResponse(
                success=False,
                agent_type=request.agent_type,
                content="恢复流程失败，请重试。",
                error_msg=str(e),
            )

        last_message = result_state.get("messages", [])[-1] if result_state.get("messages") else None
        content = ""
        if last_message is not None:
            content = last_message.text if hasattr(last_message, "text") else str(last_message.content)

        logger.info("orchestrator.resumed", agent_type=request.agent_type.value)
        return AgentResponse(
            success=True,
            agent_type=request.agent_type,
            content=content,
            structured=result_state.get("structured_output"),
            fallback_used=result_state.get("fallback_used", False),
            metadata={"thread_id": request.thread_id, "resumed": True},
        )


# ──────────────────────────────────────────────────────────────
# 模块级单例（应用生命周期内复用）
# ──────────────────────────────────────────────────────────────
_orchestrator_instance: Optional[Orchestrator] = None


def get_orchestrator() -> Orchestrator:
    """获取 Orchestrator 单例（FastAPI 依赖注入使用）"""
    global _orchestrator_instance
    if _orchestrator_instance is None:
        _orchestrator_instance = Orchestrator()
    return _orchestrator_instance
