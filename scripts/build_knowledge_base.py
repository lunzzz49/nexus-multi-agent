# scripts/build_knowledge_base.py
#
# 把商品资料 / 店铺政策文档导入 Milvus 知识库。
#
# 用法：
#     python scripts/build_knowledge_base.py --file docs/商品手册.md --shop_id <uuid>
#     python scripts/build_knowledge_base.py --file docs/售后政策.pdf --shop_id <uuid> --doc_type policy
#
# 说明：
#   文档切分后每块做 BGE-M3 双向量编码（dense + sparse），写入 knowledge_domain。
#   同一 document_id 重复导入时先删后插，保证幂等。

import argparse
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.core.knowledge_base import (
    BGEMEmbedder,
    DocumentChunk,
    KnowledgeBaseClient,
)

CHUNK_SIZE = 600
CHUNK_OVERLAP = 80


def load_document(file_path: str) -> str:
    """按扩展名读取文档，返回纯文本。"""
    lower = file_path.lower()

    if lower.endswith(".pdf"):
        import fitz

        doc = fitz.open(file_path)
        text = "\n".join(page.get_text() for page in doc)
        doc.close()
        return text

    if lower.endswith(".docx"):
        from docx import Document

        doc = Document(file_path)
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)

    # 默认按 Markdown / 纯文本读
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()


def split_documents(text: str, source_name: str, doc_type: str) -> list[dict]:
    """
    按标题层级 + 长度切分。
    商品手册优先按二级标题切，政策文档按条款切。
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        separators=["\n## ", "\n### ", "\n\n", "\n", "。", "；", " "],
        keep_separator=True,
    )
    pieces = splitter.split_text(text)
    return [
        {
            "content": p.strip(),
            "source_name": f"{source_name} > 第{i + 1}段",
            "chunk_type": "policy" if doc_type == "policy" else "text",
            "chunk_index": i,
        }
        for i, p in enumerate(pieces)
        if p.strip()
    ]


def embed_chunks(
    chunks: list[dict],
    shop_id: str,
    document_id: str,
    tenant_id: str,
) -> list[DocumentChunk]:
    embedder = BGEMEmbedder.get_instance()
    texts = [c["content"] for c in chunks]
    dense_vecs, sparse_vecs = embedder.encode(texts)

    result = []
    for i, chunk in enumerate(chunks):
        result.append(DocumentChunk(
            id=KnowledgeBaseClient.generate_chunk_id(chunk["content"], document_id, chunk["chunk_index"]),
            content=chunk["content"],
            embedding=dense_vecs[i],
            sparse_embedding=sparse_vecs[i],
            shop_id=shop_id,
            document_id=document_id,
            source_name=chunk["source_name"],
            chunk_type=chunk["chunk_type"],
            chunk_index=chunk["chunk_index"],
            version="v1",
            tenant_id=tenant_id,
        ))
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True, help="文档路径（md / txt / pdf / docx）")
    parser.add_argument("--shop_id", required=True, help="店铺 UUID")
    parser.add_argument("--tenant_id", default="tenant_default", help="租户 ID")
    parser.add_argument("--doc_type", default="goods", choices=["goods", "policy"], help="文档类型")
    parser.add_argument("--document_id", default="", help="文档 ID，留空自动生成")
    args = parser.parse_args()

    document_id = args.document_id or str(uuid.uuid4())
    source_name = os.path.basename(args.file)

    print(f"读取文档：{args.file}")
    text = load_document(args.file)
    if len(text.strip()) < 50:
        print("❌ 文档内容过短或无法解析（扫描件需先 OCR）")
        return

    chunks = split_documents(text, source_name, args.doc_type)
    print(f"切分为 {len(chunks)} 个片段，开始编码（首次加载模型约 10~30 秒）")

    embedded = embed_chunks(chunks, args.shop_id, document_id, args.tenant_id)

    kb = KnowledgeBaseClient()
    kb.delete_document_chunks(document_id)
    count = kb.upsert_chunks(embedded)

    print(f"✅ 已写入 {count} 个片段")
    print(f"   document_id = {document_id}")
    print(f"   shop_id     = {args.shop_id}")
    print(f"   doc_type    = {args.doc_type}")


if __name__ == "__main__":
    main()
