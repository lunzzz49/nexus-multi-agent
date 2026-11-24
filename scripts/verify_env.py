# scripts/verify_env.py
#
# 环境自检：启动前先跑一遍，把能提前发现的问题都暴露出来。
#
# 用法：python scripts/verify_env.py

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OK = "✅"
FAIL = "❌"
WARN = "⚠️ "

# (名称, 是否通过, 说明, 是否可选项)
results: list[tuple[str, bool, str, bool]] = []


def record(name: str, ok: bool, detail: str = "", optional: bool = False) -> None:
    results.append((name, ok, detail, optional))
    if ok:
        print(f"{OK} {name}" + (f" — {detail}" if detail else ""))
    elif optional:
        print(f"{WARN} {name}" + (f" — {detail}" if detail else "") + "（可忽略）")
    else:
        print(f"{FAIL} {name}" + (f" — {detail}" if detail else ""))


async def check_config() -> None:
    try:
        from backend.config import get_settings

        s = get_settings()
        record("配置加载", True, f"DB={s.db_type if hasattr(s, 'db_type') else s.db_name} port={s.db_port}")
        record("DeepSeek API Key", bool(s.deepseek_api_key.strip()),
               "已配置" if s.deepseek_api_key.strip() else "缺少 DEEPSEEK_API_KEY")
        record("JWT 密钥", bool(s.jwt_secret_key.strip()),
               "已配置" if s.jwt_secret_key.strip() else "缺少 JWT_SECRET_KEY")
    except Exception as e:
        record("配置加载", False, str(e))


async def check_postgres() -> None:
    try:
        from sqlalchemy import text

        from backend.dependencies import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            row = (await db.execute(text("SELECT current_database(), version()"))).fetchone()
            record("PostgreSQL 连接", True, f"{row[0]}")

            tables = (await db.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'"
            ))).fetchall()
            names = {t[0] for t in tables}
            expected = {
                "users", "shops", "products", "orders",
                "listing_batches", "listing_items", "review_checkpoints",
                "listing_submissions", "listing_reviews",
                "supplier_assessments", "cs_sessions", "cs_pending_questions",
                "training_scenarios", "training_sessions",
                "tickets", "ticket_actions", "campaign_drafts",
            }
            missing = expected - names
            record("业务表完整", not missing,
                   f"{len(expected) - len(missing)}/{len(expected)} 张" + (f"，缺：{missing}" if missing else ""))
    except Exception as e:
        record("PostgreSQL 连接", False, str(e)[:160])


async def check_milvus() -> None:
    try:
        from pymilvus import MilvusClient

        from backend.config import get_settings

        s = get_settings()
        client = MilvusClient(uri=f"http://{s.milvus_host}:{s.milvus_port}")
        cols = client.list_collections()
        record("Milvus 连接", True, f"collections={cols}")
        record("知识库 Collection 存在", "knowledge_domain" in cols,
               "已就绪" if "knowledge_domain" in cols else "请先运行 python scripts/init_milvus.py")
    except Exception as e:
        record("Milvus 连接", False, str(e)[:160])


async def check_minio() -> None:
    """MinIO 仅在生产架构（文件走对象存储）使用；本地模式只做端口探测。"""
    try:
        import httpx

        from backend.config import get_settings

        s = get_settings()
        host = getattr(s, "minio_host", "localhost")
        port = getattr(s, "minio_api_port", 9002)
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as c:
            r = await c.get(f"http://{host}:{port}/minio/health/live")
            record("MinIO 服务", r.status_code == 200, f"status={r.status_code}", optional=True)
    except Exception as e:
        # 本地开发模式文件不落对象存储，容器也常不映射 9002 端口，因此视为可选项
        record("MinIO 服务", False, "本地模式未映射端口，上传节点走空跑", optional=True)


async def check_models() -> None:
    from backend.config import get_settings

    s = get_settings()
    # 配置里的模型路径是相对 backend/ 的，这里以 backend/ 为基准
    backend_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"
    )

    for name, path in [
        ("BGE-M3 嵌入模型", s.bge_m3_model_path),
        ("BGE-Reranker 精排模型", s.reranker_model_path),
        ("MiniLM 意图分类模型", s.classifier_model_path),
    ]:
        full = os.path.join(backend_dir, path)
        exists = os.path.isdir(full) and any(
            f.endswith((".bin", ".safetensors", ".json")) for f in os.listdir(full)
        ) if os.path.isdir(full) else False
        record(name, exists, full if exists else f"缺失：{full}")


async def check_agents() -> None:
    """逐个构建 Agent 图，确认节点数与拓扑正确。"""
    expected_nodes = {
        "cs_qa": 10,
        "listing_review": 9,
        "supplier_audit": 8,
        "cs_training": 7,
        "aftersale_ticket": 9,
        "campaign_copy": 8,
    }
    try:
        from backend.core.orchestrator import AgentType, get_orchestrator

        orch = get_orchestrator()
        for agent in AgentType:
            try:
                graph = orch._get_agent_graph(agent)
                nodes = [n for n in graph.get_graph().nodes if n not in ("__start__", "__end__")]
                want = expected_nodes.get(agent.value, 0)
                record(
                    f"Agent 图构建 · {agent.value}",
                    len(nodes) == want,
                    f"{len(nodes)} 个节点" + ("" if len(nodes) == want else f"（预期 {want}）"),
                )
            except Exception as e:
                record(f"Agent 图构建 · {agent.value}", False, str(e)[:160])
    except Exception as e:
        record("Agent 图构建", False, str(e)[:200])


async def main() -> None:
    print("=" * 62)
    print("EcomAgent 环境自检")
    print("=" * 62)

    await check_config()
    await check_postgres()
    await check_milvus()
    await check_minio()
    await check_models()
    await check_agents()

    print("\n" + "=" * 62)
    failed = [r for r in results if not r[1] and not r[3]]
    skipped = [r for r in results if not r[1] and r[3]]
    if failed:
        print(f"{WARN} {len(failed)} 项未通过：")
        for name, _, detail, _ in failed:
            print(f"   - {name}：{detail}")
    if skipped:
        print(f"{WARN} {len(skipped)} 项为可选项，未启用：")
        for name, _, detail, _ in skipped:
            print(f"   - {name}：{detail}")
    if not failed:
        print(f"{OK} 必检项全部通过（共 {len(results)} 项，含 {len(skipped)} 项可选）")
    print("=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
