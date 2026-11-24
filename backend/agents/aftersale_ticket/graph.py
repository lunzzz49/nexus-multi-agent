# backend/agents/aftersale_ticket/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.aftersale_ticket.state import AfterSaleState
from backend.agents.aftersale_ticket.nodes import (
    load_ticket_node,
    classify_ticket_node,
    load_order_context_node,
    retrieve_policy_node,
    assess_risk_node,
    propose_resolution_node,
    execute_action_node,
    notify_buyer_node,
    close_ticket_node,
)
from backend.core.memory import get_memory_saver


def build_aftersale_ticket_graph():
    """
    构建并编译售后工单处置 Agent 的状态图。

    拓扑（9 节点，与「商品上架审核」同为线性 + 单中断点结构）：
        START → load_ticket → classify_ticket → load_order_context → retrieve_policy
              → assess_risk → propose_resolution → execute_action（HitL 中断）
              → notify_buyer → close_ticket → END

    说明：
        本 Agent 是「动作型」Agent，与 listing_review 的差别在于中断点落在
        「执行动作」而不是「审核结论」——AI 可以给方案，但赔付必须人工点头。
    """
    builder = StateGraph(AfterSaleState)

    # ── 注册节点（9 个）──────────────────────────────────────
    builder.add_node("load_ticket",         load_ticket_node)
    builder.add_node("classify_ticket",     classify_ticket_node)
    builder.add_node("load_order_context",  load_order_context_node)
    builder.add_node("retrieve_policy",     retrieve_policy_node)
    builder.add_node("assess_risk",         assess_risk_node)
    builder.add_node("propose_resolution",  propose_resolution_node)
    builder.add_node("execute_action",      execute_action_node)
    builder.add_node("notify_buyer",        notify_buyer_node)
    builder.add_node("close_ticket",        close_ticket_node)

    # ── 固定边（线性流程）────────────────────────────────────
    builder.add_edge(START,                "load_ticket")
    builder.add_edge("load_ticket",        "classify_ticket")
    builder.add_edge("classify_ticket",    "load_order_context")
    builder.add_edge("load_order_context", "retrieve_policy")
    builder.add_edge("retrieve_policy",    "assess_risk")
    builder.add_edge("assess_risk",        "propose_resolution")
    builder.add_edge("propose_resolution", "execute_action")
    builder.add_edge("execute_action",     "notify_buyer")
    builder.add_edge("notify_buyer",       "close_ticket")
    builder.add_edge("close_ticket",       END)

    checkpointer = get_memory_saver("aftersale_ticket")
    return builder.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_aftersale_ticket_graph()
    graph.get_graph().print_ascii()
