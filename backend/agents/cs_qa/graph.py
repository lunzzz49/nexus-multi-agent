# backend/agents/cs_qa/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.cs_qa.state import CSQAState
from backend.agents.cs_qa.nodes import (
    classify_inquiry_node,
    hyde_generate_node,
    query_expand_node,
    retrieve_node,
    answer_with_kb_node,
    search_external_node,
    answer_direct_node,
    answer_chitchat_node,
    create_pending_question_node,
    save_memory_node,
)
from backend.core.memory import get_memory_saver


def _route_by_inquiry_type(state: CSQAState) -> str:
    """
    classify_inquiry 之后的路由：根据问题粒度和外部检索开关分流。

    CHITCHAT + enable_external_search=True  → "CHITCHAT_WEB"：先外部检索再回应
    CHITCHAT + enable_external_search=False → "CHITCHAT"：直接闲聊回应
    PRECISE / VAGUE / BROAD                 → 进对应检索分支
    """
    it = state.get("inquiry_type", "PRECISE").upper()
    if it == "CHITCHAT" and state.get("enable_external_search", False):
        return "CHITCHAT_WEB"
    return it


def _route_by_confidence(state: CSQAState) -> str:
    """
    retrieve 之后的路由：按知识命中质量分流。

    is_high_confidence=True              → "high"：直接用知识库话术回答
    is_high_confidence=False
      + enable_external_search=True      → "low_web"：先外部检索补充再答
      + enable_external_search=False     → "low_direct"：保守直答并转人工确认
    """
    if state.get("is_high_confidence", False):
        return "high"
    if state.get("enable_external_search", False):
        return "low_web"
    return "low_direct"


def _route_after_external_search(state: CSQAState) -> str:
    """
    search_external 被两条路径共用，走完检索后区分去向：
      - 来自 CHITCHAT_WEB 路径（inquiry_type=CHITCHAT）→ answer_chitchat
      - 来自低置信度路径                              → answer_direct
    """
    if state.get("inquiry_type", "").upper() == "CHITCHAT":
        return "answer_chitchat"
    return "answer_direct"


def build_cs_qa_graph():
    """
    构建并编译智能客服问答 Agent 的状态图。

    拓扑（与参考项目的问答图逐节点一一对应）：
        START → classify_inquiry
                   ├─(CHITCHAT)     → answer_chitchat ─┐
                   ├─(CHITCHAT_WEB) → search_external ──┤
                   ├─(PRECISE)      → retrieve ─────────┤
                   ├─(VAGUE)        → hyde_generate → retrieve
                   └─(BROAD)        → query_expand  → retrieve
        retrieve ├─(high)       → answer_with_kb → save_memory → END
                 ├─(low_web)    → search_external → answer_direct → create_pending_question → save_memory
                 └─(low_direct) → answer_direct → create_pending_question → save_memory
    """
    builder = StateGraph(CSQAState)

    # ── 注册节点 ──────────────────────────────────────────────
    builder.add_node("classify_inquiry",        classify_inquiry_node)
    builder.add_node("hyde_generate",           hyde_generate_node)
    builder.add_node("query_expand",            query_expand_node)
    builder.add_node("retrieve",                retrieve_node)
    builder.add_node("answer_with_kb",          answer_with_kb_node)
    builder.add_node("search_external",         search_external_node)
    builder.add_node("answer_direct",           answer_direct_node)
    builder.add_node("answer_chitchat",         answer_chitchat_node)
    builder.add_node("create_pending_question", create_pending_question_node)
    builder.add_node("save_memory",             save_memory_node)

    # ── 入口固定边 ────────────────────────────────────────────
    builder.add_edge(START, "classify_inquiry")

    # ── 条件边①：咨询类型路由 ────────────────────────────────
    builder.add_conditional_edges(
        "classify_inquiry",
        _route_by_inquiry_type,
        {
            "CHITCHAT":     "answer_chitchat",
            "CHITCHAT_WEB": "search_external",
            "PRECISE":      "retrieve",
            "VAGUE":        "hyde_generate",
            "BROAD":        "query_expand",
        },
    )

    # VAGUE / BROAD 预处理完成后汇入 retrieve
    builder.add_edge("hyde_generate", "retrieve")
    builder.add_edge("query_expand",  "retrieve")

    # ── 条件边②：置信度路由 ──────────────────────────────────
    builder.add_conditional_edges(
        "retrieve",
        _route_by_confidence,
        {
            "high":       "answer_with_kb",
            "low_web":    "search_external",
            "low_direct": "answer_direct",
        },
    )

    # ── 条件边③：search_external 出口路由 ────────────────────
    builder.add_conditional_edges(
        "search_external",
        _route_after_external_search,
        {
            "answer_chitchat": "answer_chitchat",
            "answer_direct":   "answer_direct",
        },
    )

    # ── 固定边：各生成节点 → 收尾节点 ────────────────────────
    builder.add_edge("answer_with_kb",          "save_memory")
    builder.add_edge("answer_chitchat",         "save_memory")
    builder.add_edge("answer_direct",           "create_pending_question")
    builder.add_edge("create_pending_question", "save_memory")
    builder.add_edge("save_memory",             END)

    # ── 编译（绑定 MemorySaver 实现多轮记忆）────────────────
    checkpointer = get_memory_saver("cs_qa")
    return builder.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_cs_qa_graph()
    graph.get_graph().print_ascii()
