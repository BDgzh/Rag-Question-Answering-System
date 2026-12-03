"""跨存储孤儿数据审计脚本（运维工具，对真实 data/ 只读）。

检查维度：
1. 每个 KB：chunk 行 ↔ Chroma 向量 双向对账（孤儿 chunk / 孤儿向量）
2. collection ↔ KB 行（孤儿 collection / 缺失 collection）
3. 磁盘文件 ↔ document 行（孤儿文件 / 缺失文件）
4. failed/pending 文档清单（可选重处理）
5. deletion_failures 表 pending 记录清单

运行：cd backend && .venv/Scripts/python.exe scripts/audit_consistency.py
退出码：0 = 全部一致；1 = 存在不一致（输出详情）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.orm import Session  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.infra import vector_store  # noqa: E402
from app.models.chunk import Chunk  # noqa: E402
from app.models.deletion_failure import DeletionFailure  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.knowledge_base import KnowledgeBase  # noqa: E402

issues: list[str] = []


def main() -> None:
    db: Session = SessionLocal()
    try:
        kbs = db.query(KnowledgeBase).all()
        print(f"知识库总数: {len(kbs)}")
        col_names = vector_store.list_collections()
        kb_col_names = {f"kb_{kb.id}" for kb in kbs}

        # 孤儿 collection：存在 collection 但无 KB 行
        for cn in col_names:
            if cn not in kb_col_names:
                issues.append(f"孤儿 collection: {cn}（无对应 knowledge_base 行）")

        for kb in kbs:
            kb_id = kb.id
            docs = db.query(Document).filter(Document.kb_id == kb_id).all()
            chunks = db.query(Chunk).filter(Chunk.kb_id == kb_id).all()
            db_vec_ids = [c.vector_id for c in chunks]

            # collection 存在性与向量对账
            if not vector_store.collection_exists(kb_id):
                if db_vec_ids:
                    issues.append(f"kb_{kb_id}: 有 {len(db_vec_ids)} 个 chunk 行但 collection 不存在")
            else:
                col = vector_store.get_client().get_collection(vector_store.collection_name(kb_id))
                col_ids = set(col.get(include=[]).get("ids", []))
                orphan_chunks = [v for v in db_vec_ids if v not in col_ids]
                orphan_vectors = col_ids - set(db_vec_ids)
                if orphan_chunks:
                    issues.append(f"kb_{kb_id}: 孤儿 chunk 行（DB 有/Chroma 无）x{len(orphan_chunks)}: {orphan_chunks[:3]}...")
                if orphan_vectors:
                    issues.append(f"kb_{kb_id}: 孤儿向量（Chroma 有/DB 无）x{len(orphan_vectors)}: {list(orphan_vectors)[:3]}...")
                # metadata 模型对账（约束 3）
                meta = col.metadata or {}
                if meta.get("embedding_model") != kb.embedding_model:
                    issues.append(f"kb_{kb_id}: embedding_model 不一致 collection={meta.get('embedding_model')} db={kb.embedding_model}")

            # 磁盘文件对账
            for d in docs:
                if not Path(d.file_path).exists():
                    issues.append(f"kb_{kb_id}/doc_{d.id}: 磁盘文件缺失 {d.file_path}")
            upload_dir = Path(docs[0].file_path).parent if docs else None
            if upload_dir and upload_dir.exists():
                disk_files = {p.name for p in upload_dir.glob("*")}
                db_files = {Path(d.file_path).name for d in docs}
                for extra in disk_files - db_files:
                    issues.append(f"kb_{kb_id}: 孤儿磁盘文件 {upload_dir / extra}")

            # 状态统计
            failed = [d.id for d in docs if d.status == "failed"]
            processing = [d.id for d in docs if d.status == "processing"]
            if processing:
                issues.append(f"kb_{kb_id}: 存在 processing 状态文档 {processing}（应重启恢复或重处理）")
            print(f"  kb_{kb_id} [{kb.name}]: docs={len(docs)} chunks={len(chunks)} vectors={vector_store.count_vectors(kb_id)} failed={failed}")

        # 失败记录
        pending = db.query(DeletionFailure).filter(DeletionFailure.status == "pending").all()
        for f in pending:
            issues.append(f"deletion_failure pending: id={f.id} {f.resource_type}#{f.resource_id} target={f.target}")
    finally:
        db.close()

    print()
    if issues:
        print(f"发现 {len(issues)} 个一致性问题:")
        for i in issues:
            print(f"  - {i}")
        sys.exit(1)
    print("审计通过：SQLite / 磁盘 / Chroma 三层无孤儿数据。")


if __name__ == "__main__":
    main()
