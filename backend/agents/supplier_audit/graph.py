# backend/agents/supplier_audit/graph.py

from langgraph.graph import StateGraph, START, END

from backend.agents.supplier_audit.state import SupplierAuditState
from backend.agents.supplier_audit.nodes import (
    upload_docs_node,
    download_docs_node,
    extract_text_node,
    extract_structured_node,
    run_six_dimensions_node,
    diagnose_issues_node,
    generate_summary_node,
    save_assessment_node,
)


def build_supplier_audit_graph():
    """
    构建并编译供应商准入资质评估 Agent 的状态图。

    拓扑（与参考项目的审查图逐节点一一对应）：
        START → upload_docs → download_docs → extract_text → extract_structured
              → run_six_dimensions → diagnose_issues → generate_summary → save_assessment → END
    """
    builder = StateGraph(SupplierAuditState)  # 用 SupplierAuditState 作为图的状态类型

    # ── 注册节点（8 个，与原 Resume 图一一对应）──────────────
    builder.add_node("upload_docs",        upload_docs_node)         # 原 upload_to_minio
    builder.add_node("download_docs",      download_docs_node)       # 原 download_pdf
    builder.add_node("extract_text",       extract_text_node)        # 原 extract_text
    builder.add_node("extract_structured", extract_structured_node)  # 原 extract_structured
    builder.add_node("run_six_dimensions", run_six_dimensions_node)  # 原 run_six_dimensions
    builder.add_node("diagnose_issues",    diagnose_issues_node)     # 原 diagnose_issues
    builder.add_node("generate_summary",   generate_summary_node)    # 原 generate_summary
    builder.add_node("save_assessment",    save_assessment_node)     # 原 save_results

    # ── 固定边（线性流程）────────────────────────────────────
    builder.add_edge(START,                "upload_docs")
    builder.add_edge("upload_docs",        "download_docs")
    builder.add_edge("download_docs",      "extract_text")
    builder.add_edge("extract_text",       "extract_structured")
    builder.add_edge("extract_structured", "run_six_dimensions")
    builder.add_edge("run_six_dimensions", "diagnose_issues")
    builder.add_edge("diagnose_issues",    "generate_summary")
    builder.add_edge("generate_summary",   "save_assessment")
    builder.add_edge("save_assessment",    END)

    # 本 Agent 为单次任务型（无多轮对话），无需 checkpointer
    return builder.compile()


if __name__ == "__main__":
    graph = build_supplier_audit_graph()
    graph.get_graph().print_ascii()
