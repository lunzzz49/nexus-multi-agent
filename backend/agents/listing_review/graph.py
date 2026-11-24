# backend/agents/listing_review/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.listing_review.state import ListingReviewState
from backend.agents.listing_review.nodes import (
    parse_listing_doc_node,
    load_category_rules_node,
    run_three_tracks_node,
    aggregate_findings_node,
    analyze_risk_root_node,
    notify_operator_node,
    reviewer_review_node,
    apply_review_decision_node,
    publish_listing_status_node,
)
from backend.core.memory import get_memory_saver


def build_listing_review_graph():
    """
    构建并编译商品上架合规审核 Agent 的状态图。

    拓扑（与参考项目的批改图逐节点一一对应）：
        START → parse_listing_doc → load_category_rules → run_three_tracks
              → aggregate_findings → analyze_risk_root → notify_operator
              → reviewer_review（HitL 中断）→ apply_review_decision
              → publish_listing_status → END
    """
    builder = StateGraph(ListingReviewState)

    # ── 注册节点（9 个，与原 Exam 图一一对应）────────────────
    builder.add_node("parse_listing_doc",     parse_listing_doc_node)      # 原 parse_word
    builder.add_node("load_category_rules",   load_category_rules_node)    # 原 load_questions_meta
    builder.add_node("run_three_tracks",      run_three_tracks_node)       # 原 run_three_tracks
    builder.add_node("aggregate_findings",    aggregate_findings_node)     # 原 aggregate_results
    builder.add_node("analyze_risk_root",     analyze_risk_root_node)      # 原 analyze_weak_points
    builder.add_node("notify_operator",       notify_operator_node)        # 原 notify_teacher
    builder.add_node("reviewer_review",       reviewer_review_node)        # 原 teacher_review
    builder.add_node("apply_review_decision", apply_review_decision_node)  # 原 apply_teacher_decision
    builder.add_node("publish_listing_status", publish_listing_status_node)  # 原 publish_results

    # ── 固定边（线性流程，与原图完全一致）────────────────────
    builder.add_edge(START,                     "parse_listing_doc")
    builder.add_edge("parse_listing_doc",       "load_category_rules")
    builder.add_edge("load_category_rules",     "run_three_tracks")
    builder.add_edge("run_three_tracks",        "aggregate_findings")
    builder.add_edge("aggregate_findings",      "analyze_risk_root")
    builder.add_edge("analyze_risk_root",       "notify_operator")
    builder.add_edge("notify_operator",         "reviewer_review")
    builder.add_edge("reviewer_review",         "apply_review_decision")
    builder.add_edge("apply_review_decision",   "publish_listing_status")
    builder.add_edge("publish_listing_status",  END)

    # HitL 需要 checkpointer 才能在 interrupt 处暂停并恢复
    checkpointer = get_memory_saver("listing_review")
    return builder.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_listing_review_graph()
    graph.get_graph().print_ascii()
