# scripts/init_milvus.py
#
# 创建 Milvus Collection：knowledge_domain
# 字段与原项目一致，仅把 course_id 换成 shop_id（店铺级隔离）。
#
# 用法：
#     python scripts/init_milvus.py
#     python scripts/init_milvus.py --drop    # 重建（会删数据）

import argparse
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pymilvus import DataType, MilvusClient

from backend.config import get_settings

COLLECTION_NAME = "knowledge_domain"
DENSE_DIM = 1024


def create_collection(client: MilvusClient, drop: bool = False) -> None:
    if client.has_collection(COLLECTION_NAME):
        if not drop:
            print(f"✅ Collection 已存在：{COLLECTION_NAME}（加 --drop 可重建）")
            return
        client.drop_collection(COLLECTION_NAME)
        print(f"🗑  已删除旧 Collection：{COLLECTION_NAME}")

    schema = client.create_schema(auto_id=False, enable_dynamic_field=False)

    schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=64)
    schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=DENSE_DIM)
    schema.add_field("sparse_embedding", DataType.SPARSE_FLOAT_VECTOR)
    schema.add_field("content", DataType.VARCHAR, max_length=8192)
    schema.add_field("chunk_index", DataType.INT64)
    schema.add_field("document_id", DataType.VARCHAR, max_length=64)
    schema.add_field("shop_id", DataType.VARCHAR, max_length=64)
    schema.add_field("tenant_id", DataType.VARCHAR, max_length=64)
    schema.add_field("source_name", DataType.VARCHAR, max_length=512)
    schema.add_field("chunk_type", DataType.VARCHAR, max_length=16)
    schema.add_field("version", DataType.VARCHAR, max_length=32)
    schema.add_field("updated_at", DataType.INT64)

    index_params = client.prepare_index_params()
    # Dense：HNSW + COSINE（BGE-M3 向量已归一化）
    index_params.add_index(
        field_name="embedding",
        index_type="HNSW",
        metric_type="COSINE",
        params={"M": 16, "efConstruction": 200},
    )
    # Sparse：倒排索引 + IP（BGE-M3 lexical weights 标准度量）
    index_params.add_index(
        field_name="sparse_embedding",
        index_type="SPARSE_INVERTED_INDEX",
        metric_type="IP",
    )

    client.create_collection(
        collection_name=COLLECTION_NAME,
        schema=schema,
        index_params=index_params,
    )
    print(f"✅ 已创建 Collection：{COLLECTION_NAME}（dense={DENSE_DIM}, sparse=IP）")

    client.load_collection(COLLECTION_NAME)
    print("✅ Collection 已加载到内存")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--drop", action="store_true", help="先删除已有 Collection 再重建")
    args = parser.parse_args()

    settings = get_settings()
    uri = f"http://{settings.milvus_host}:{settings.milvus_port}"
    print(f"连接 Milvus：{uri}")

    client = MilvusClient(uri=uri)
    collections = client.list_collections()
    print(f"当前 Collection 列表：{collections}")

    create_collection(client, drop=args.drop)


if __name__ == "__main__":
    main()
