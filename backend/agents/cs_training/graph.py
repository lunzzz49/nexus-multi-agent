# backend/agents/cs_training/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.cs_training.state import TrainingStage, TrainingState
from backend.agents.cs_training.nodes import (
    load_context_node,
    check_stage_node,
    evaluate_reply_node,
    generate_customer_reply_node,
    generate_report_node,
    save_report_node,
    save_memory_node,
)
from backend.core.memory import get_memory_saver


def _route_after_check_stage(state: TrainingState) -> str:
    """
    check_stage 后的条件路由：
        - 已进入 FINISHED → 生成能力报告
        - 其他阶段        → 正常对话（先评估再出买家下一句）
    """
    if state.get("current_stage") == TrainingStage.FINISHED.value:
        return "generate_report"
    return "evaluate_reply"


def build_cs_training_graph():
    """
    构建并编译客服话术陪练 Agent 的状态图。

    拓扑（与参考项目的面试陪练图逐节点一一对应）：
        START → load_context → check_stage
                                   ├─(finished)→ generate_report → save_report → save_memory → END
                                   └─(else)    → evaluate_reply → generate_customer_reply → save_memory → END
    """
    builder = StateGraph(TrainingState)

    # 注册节点（7 个，与原 Interview 图一一对应）
    builder.add_node("load_context",            load_context_node)             # 原 load_context
    builder.add_node("check_stage",             check_stage_node)              # 原 check_stage
    builder.add_node("evaluate_reply",          evaluate_reply_node)           # 原 evaluate_answer
    builder.add_node("generate_customer_reply", generate_customer_reply_node)  # 原 generate_response
    builder.add_node("generate_report",         generate_report_node)          # 原 generate_report
    builder.add_node("save_report",             save_report_node)              # 原 save_report
    builder.add_node("save_memory",             save_memory_node)              # 原 save_memory

    # 固定边
    builder.add_edge(START,          "load_context")
    builder.add_edge("load_context", "check_stage")

    # 条件分支
    builder.add_conditional_edges(
        "check_stage",
        _route_after_check_stage,
        {
            "generate_report": "generate_report",
            "evaluate_reply":  "evaluate_reply",
        },
    )

    # 正常对话路径
    builder.add_edge("evaluate_reply",          "generate_customer_reply")
    builder.add_edge("generate_customer_reply", "save_memory")
    builder.add_edge("save_memory",             END)

    # 报告生成路径
    builder.add_edge("generate_report", "save_report")
    builder.add_edge("save_report",     "save_memory")

    # 多轮对话必须挂 checkpointer，否则每次请求都从零开始
    checkpointer = get_memory_saver("cs_training")
    return builder.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_cs_training_graph()
    graph.get_graph().print_ascii()
