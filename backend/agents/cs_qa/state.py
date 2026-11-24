# backend/agents/cs_qa/state.py

from typing import Annotated, Optional
from typing_extensions import TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage


class CSQAState(TypedDict):
    """
    智能客服问答 Agent 的完整状态定义。

    业务定位：买家咨询（商品参数 / 库存物流 / 售后政策 / 优惠活动 / 闲聊）
    进来后，先用店铺知识库 + 政策库做 RAG，置信度不足再走外部检索兜底，
    仍然答不上来的沉到「待补充问题队列」，由运营补充成标准话术。
    """

    # ── ① 消息历史（LangGraph 核心，add_messages reducer）────────
    messages: Annotated[list[BaseMessage], add_messages]

    # ── ② 请求上下文（Orchestrator 注入，节点只读）───────────────
    operator_id: str            # 发起会话的坐席 / 运营 ID
    tenant_id:   str            # 租户 ID（Milvus / DB 多租户隔离）
    session_id:  str            # 会话 ID（用于构造 thread_id）
    shop_id:     Optional[str]  # 店铺 ID，限制检索范围；None = 全租户检索

    # ── ③ 咨询处理中间结果────────────────────────────────────────
    original_query:    str         # 买家原始输入，全程不变
    inquiry_type:      str         # PRECISE / VAGUE / BROAD / CHITCHAT
    inquiry_category:  str         # PRODUCT / LOGISTICS / POLICY / PROMOTION / CHITCHAT
    rewritten_queries: list[str]   # BROAD 分支：多路改写后的子查询
    hyde_document:     Optional[str]  # VAGUE 分支：HyDE 生成的假设商品说明

    # ── ④ 检索与精排结果─────────────────────────────────────────
    ranked_chunks:      list[dict]   # BGE-Reranker 精排后的 Top-K 片段
    confidence:         float        # 精排置信度 [0, 1]
    is_high_confidence: bool         # confidence >= 0.75
    external_results:   list[dict]   # 外部检索结果（低置信度时填充）

    # ── ⑤ 生成结果 & 控制标记──────────────────────────────────────
    answer:            str           # 最终回复话术
    sources:           list[str]     # 知识来源标注（商品页 / 政策条款）
    answer_mode:       str           # "kb" / "direct" / "external" / "chitchat"
    existing_summary:  Optional[str] # 当前会话的历史摘要（从 DB 读取）
    should_summarize:  bool          # 是否触发摘要压缩
    enable_external_search: bool     # True = 低置信度时先走外部检索再兜底
    fallback_used:     bool          # 是否触发了降级处理
    pending_question_id: Optional[str]  # 沉入待补充队列后的记录 ID
    structured_output: Optional[dict]   # 传给 Orchestrator 的结构化数据
