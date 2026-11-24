# backend/agents/campaign_copy/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.campaign_copy.state import CampaignState
from backend.agents.campaign_copy.nodes import (
    load_product_profile_node,
    analyze_audience_node,
    mine_selling_points_node,
    generate_copy_node,
    seo_and_compliance_check_node,
    generate_variants_node,
    human_review_node,
    save_draft_node,
)
from backend.core.memory import get_memory_saver


def build_campaign_copy_graph():
    """
    构建并编译营销文案生成 Agent 的状态图。

    拓扑（8 节点，与「供应商准入」同为线性结构，中断点在第 7 节点）：
        START → load_product_profile → analyze_audience → mine_selling_points
              → generate_copy → seo_and_compliance_check → generate_variants
              → human_review（HitL）→ save_draft → END
    """
    builder = StateGraph(CampaignState)

    # ── 注册节点（8 个）──────────────────────────────────────
    builder.add_node("load_product_profile",     load_product_profile_node)
    builder.add_node("analyze_audience",         analyze_audience_node)
    builder.add_node("mine_selling_points",      mine_selling_points_node)
    builder.add_node("generate_copy",            generate_copy_node)
    builder.add_node("seo_and_compliance_check", seo_and_compliance_check_node)
    builder.add_node("generate_variants",        generate_variants_node)
    builder.add_node("human_review",             human_review_node)
    builder.add_node("save_draft",               save_draft_node)

    # ── 固定边（线性流程）────────────────────────────────────
    builder.add_edge(START,                     "load_product_profile")
    builder.add_edge("load_product_profile",    "analyze_audience")
    builder.add_edge("analyze_audience",        "mine_selling_points")
    builder.add_edge("mine_selling_points",     "generate_copy")
    builder.add_edge("generate_copy",           "seo_and_compliance_check")
    builder.add_edge("seo_and_compliance_check", "generate_variants")
    builder.add_edge("generate_variants",       "human_review")
    builder.add_edge("human_review",            "save_draft")
    builder.add_edge("save_draft",              END)

    checkpointer = get_memory_saver("campaign_copy")
    return builder.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_campaign_copy_graph()
    graph.get_graph().print_ascii()
