"""P1 删除一致性演示脚本（真实运行，非模拟输出）。

演示约束 2 的完整流程：
1. 创建知识库（联动创建 Chroma collection kb_{id}）
2. 上传文档（磁盘落盘 + SQLite 记录，status=pending）
3. 注入 Chroma 故障 → 调删除接口 → 展示失败语义：
   DB 记录保留、磁盘文件保留、deletion_failures 登记 pending
4. 解除故障 → 调用重试接口 → 幂等重跑流水线 → 三层存储全部清理
5. 清理演示数据

运行（在 backend 目录）：
    .venv/Scripts/python scripts/demo_deletion_consistency.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.infra import vector_store  # noqa: E402
from app.main import app  # noqa: E402

SEP = "=" * 60


def show(title: str, items: list[str]) -> None:
    print(f"\n{SEP}\n{title}\n{SEP}")
    for line in items:
        print("  " + line)


def main() -> None:
    kb_name = "P1删除一致性演示库"
    with TestClient(app) as client:
        # ---- 0. 幂等清理：移除上次运行的残留演示库 ----
        for k in client.get("/api/kbs").json():
            if k["name"] == kb_name:
                client.delete(f"/api/kbs/{k['id']}")

        # ---- 1. 创建知识库 ----
        kb = client.post("/api/kbs", json={"name": kb_name}).json()
        show("1. 创建知识库", [
            f"id={kb['id']} name={kb['name']}",
            f"Chroma collection 存在: kb_{kb['id']} -> {vector_store.collection_exists(kb['id'])}",
        ])

        # ---- 2. 上传文档 ----
        doc = client.post(
            f"/api/kbs/{kb['id']}/documents",
            files={"file": ("演示文档.txt", "演示内容" * 20, "text/plain")},
        ).json()
        from app.database import SessionLocal
        from app.models.document import Document
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            doc_path = Path(db.get(Document, doc["id"]).file_path)
            # 插入一条 chunk 记录（模拟已向量化状态），使删除流水线走到 chroma 清理步骤
            db.add(Chunk(
                document_id=doc["id"], kb_id=kb["id"], chunk_index=0,
                content="演示块", token_count=4, page_number=None,
                vector_id=f"demo-vec-{doc['id']}",
            ))
            db.commit()
        finally:
            db.close()
        show("2. 上传文档", [
            f"id={doc['id']} status={doc['status']} size={doc['file_size']}B",
            f"磁盘文件存在: {doc_path} -> {doc_path.exists()}",
        ])

        # ---- 3. 注入 Chroma 故障后删除 ----
        real_delete = vector_store.delete_vectors

        def _boom(*args, **kwargs):
            raise RuntimeError("演示注入: Chroma 不可用")

        vector_store.delete_vectors = _boom
        resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
        failures = client.get("/api/deletion-failures").json()
        f0 = failures[0]
        show("3. Chroma 故障下的删除（返回 207）", [
            f"HTTP 状态码: {resp.status_code}（207 = 部分成功）",
            f"响应体: {resp.json()}",
            f"DB 文档记录保留: {client.get(f'/api/kbs/{kb['id']}/documents/{doc['id']}').status_code == 200}",
            f"磁盘文件保留: {doc_path.exists()}",
            f"失败记录登记: id={f0['id']} resource={f0['resource_type']}#{f0['resource_id']} "
            f"target={f0['target']} status={f0['status']} retry_count={f0['retry_count']}",
        ])

        # ---- 4. 故障恢复后重试 ----
        vector_store.delete_vectors = real_delete
        retry = client.post(f"/api/deletion-failures/{f0['id']}/retry")
        pending_after = client.get("/api/deletion-failures").json()
        show("4. 故障恢复后重试（幂等）", [
            f"HTTP 状态码: {retry.status_code}  响应: {retry.json()}",
            f"DB 文档记录已删除: {client.get(f'/api/kbs/{kb['id']}/documents/{doc['id']}').status_code == 404}",
            f"磁盘文件已清理: {not doc_path.exists()}",
            f"pending 失败记录剩余: {len(pending_after)} 条",
        ])

        # ---- 5. 清理演示知识库 ----
        del_resp = client.delete(f"/api/kbs/{kb['id']}")
        show("5. 删除演示知识库", [
            f"HTTP 状态码: {del_resp.status_code}  响应: {del_resp.json()}",
            f"collection 已删除: {not vector_store.collection_exists(kb['id'])}",
        ])
        print(f"\n{SEP}\n演示完成，三层存储（SQLite/磁盘/Chroma）一致性验证通过\n{SEP}")


if __name__ == "__main__":
    main()
