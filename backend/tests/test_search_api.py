"""P3 检索测试：真实检索链路 + 参数校验 + 异常处理 + 分数换算。

隔离性：conftest 将 DATA_DIR 指向临时目录；真实 Embedding API 调用不产生持久化污染。
"""
import pytest

pytestmark = pytest.mark.filterwarnings("ignore")


def _create_kb(client, name: str | None = None) -> dict:
    import uuid

    resp = client.post("/api/kbs", json={"name": name or f"P3测试库-{uuid.uuid4().hex[:8]}"})
    assert resp.status_code == 201
    return resp.json()


def _upload_txt(client, kb_id: int, filename: str, text: str) -> dict:
    resp = client.post(
        f"/api/kbs/{kb_id}/documents",
        files={"file": (filename, text.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    # 等待后台流水线完成（TestClient 同步执行 BackgroundTasks）
    doc = client.get(f"/api/kbs/{kb_id}/documents/{doc['id']}").json()
    assert doc["status"] == "ready", f"error={doc['error_message']}"
    return doc


def _search(client, kb_id: int, query: str, **payload_extra):
    return client.post(f"/api/kbs/{kb_id}/search", json={"query": query, **payload_extra})


class TestScoreConversion:
    """距离空间与分数换算正确性（纯函数单测）。"""

    def test_cosine_conversion(self):
        from app.services.retrieval import _distance_to_similarity

        assert _distance_to_similarity("cosine", 0.4) == pytest.approx(0.6)
        assert _distance_to_similarity("cosine", 0.0) == pytest.approx(1.0)
        assert _distance_to_similarity("cosine", 1.0) == pytest.approx(0.0)

    def test_ip_conversion(self):
        from app.services.retrieval import _distance_to_similarity

        assert _distance_to_similarity("ip", 0.3) == pytest.approx(0.7)

    def test_l2_conversion_is_monotonic_bounded(self):
        """l2 使用 1/(1+d) 换算：单调递减、有界 (0,1]，但不是余弦相似度。"""
        from app.services.retrieval import _distance_to_similarity

        assert _distance_to_similarity("l2", 0) == pytest.approx(1.0)
        s1 = _distance_to_similarity("l2", 1)
        s2 = _distance_to_similarity("l2", 4)
        assert s2 < s1  # 单调
        assert 0 < s2 <= 1

    def test_unknown_space_returns_none(self):
        """未知距离空间不做臆造换算，similarity 必须为 None。"""
        from app.services.retrieval import _distance_to_similarity

        assert _distance_to_similarity("manhattan", 0.5) is None


class TestSearchReal:
    """真实检索链路（真实 Embedding API）。"""

    def test_normal_search_sorted_with_sources(self, client):
        """正常检索：排序正确、similarity=1-distance、来源信息完整。"""
        kb = _create_kb(client)
        _upload_txt(
            client, kb["id"],
            "ai.txt",
            "。".join(f"机器学习第{i}条：神经网络通过反向传播算法训练模型参数" for i in range(30)),
        )

        resp = _search(client, kb["id"], "什么是神经网络")
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # 响应结构
        assert body["query"] == "什么是神经网络"
        assert body["kb_id"] == kb["id"]
        assert body["distance_space"] == "cosine"
        assert body["similarity_note"]
        assert body["embedding_model"] == "text-embedding-v4"
        assert body["took_ms"] > 0

        results = body["results"]
        assert 0 < len(results) <= 5  # 默认 TOP_K=5
        # 排序正确：distance 非降序（相似度递减）
        distances = [r["distance"] for r in results]
        assert distances == sorted(distances)
        # cosine 空间：similarity = 1 - distance
        for r in results:
            assert r["similarity"] == pytest.approx(1 - r["distance"], abs=1e-5)
        # 来源信息完整性
        for r in results:
            assert r["document_name"] == "ai.txt"
            assert r["document_id"] is not None
            assert r["chunk_id"] is not None
            assert r["page_number"] == 1
            assert r["chunk_index"] is not None
            assert r["content"]
            assert r["vector_id"]

    def test_top_1_semantic_match(self, client):
        """top_k=1：最高相似结果确实来自语义最相关的内容。"""
        kb = _create_kb(client)
        _upload_txt(
            client, kb["id"],
            "mixed.txt",
            "红烧肉是一道经典中式菜肴，需要五花肉和冰糖炒糖色。"
            "。向量数据库用于存储文本的语义表示并支持相似度检索。"
            "。今天的天气非常适合户外运动和散步。"
            * 10,
        )
        resp = _search(client, kb["id"], "如何做红烧肉", top_k=1)
        assert resp.status_code == 200
        results = resp.json()["results"]
        assert len(results) == 1
        assert "红烧肉" in results[0]["content"]
        assert results[0]["similarity"] > 0.5  # 语义相关

    def test_kb_isolation(self, client):
        """知识库隔离：A 库检索绝无 B 库文档的结果。"""
        kb_a = _create_kb(client, name="P3隔离测试A")
        kb_b = _create_kb(client, name="P3隔离测试B")
        _upload_txt(client, kb_a["id"], "doc_a.txt", "。".join(f"云计算文档A第{i}条内容" for i in range(20)))
        _upload_txt(client, kb_b["id"], "doc_b.txt", "。".join(f"美食菜谱文档B第{i}条内容" for i in range(20)))

        resp = _search(client, kb_a["id"], "云服务器部署")
        assert resp.status_code == 200
        results = resp.json()["results"]
        assert results, "A 库应能命中自身文档"
        for r in results:
            assert r["document_name"] == "doc_a.txt"  # B 库文档绝不出现

    def test_empty_kb_returns_empty(self, client):
        """空知识库检索：空结果而非报错。"""
        kb = _create_kb(client)
        resp = _search(client, kb["id"], "任意问题")
        assert resp.status_code == 200
        assert resp.json()["results"] == []

    def test_kb_not_found_404(self, client):
        resp = _search(client, 9999999, "问题")
        assert resp.status_code == 404


class TestSearchValidation:
    """参数校验。"""

    def test_top_k_respected(self, client):
        kb = _create_kb(client)
        # 文本拉长确保切出多个 chunk（短文本只有 1 个 chunk 时 top_k 无法验证）
        _upload_txt(client, kb["id"], "tk.txt", "。".join(f"参数测试第{i}句内容用于检索排序，补充更多文字填充长度" for i in range(120)))
        for k, expect in ((1, 1), (3, 3)):
            body = _search(client, kb["id"], "参数测试内容", top_k=k).json()
            assert len(body["results"]) == expect
            assert body["top_k"] == k

    def test_top_k_out_of_range_422(self, client):
        kb = _create_kb(client)
        assert _search(client, kb["id"], "问题", top_k=0).status_code == 422
        assert _search(client, kb["id"], "问题", top_k=51).status_code == 422

    def test_empty_and_blank_query_422(self, client):
        kb = _create_kb(client)
        assert _search(client, kb["id"], "").status_code == 422
        assert _search(client, kb["id"], "   \n\t  ").status_code == 422

    def test_query_too_long_422(self, client):
        kb = _create_kb(client)
        resp = _search(client, kb["id"], "长" * 2001)
        assert resp.status_code == 422


class TestSearchFailure:
    """Embedding API 异常处理。"""

    def test_embedding_failure_502(self, client, monkeypatch):
        from app.services import retrieval

        def boom(text):
            raise RuntimeError("模拟 Embedding API 故障")

        # retrieval.py 通过 from-import 引入 embed_query，需 patch 其命名空间
        monkeypatch.setattr(retrieval, "embed_query", boom)
        kb = _create_kb(client)
        resp = _search(client, kb["id"], "任意问题")
        assert resp.status_code == 502
        data = resp.json()
        assert data["code"] == "EMBEDDING_FAILED"
        assert data["message"]


class TestDistanceSpace:
    """距离空间配置正确性。"""

    def test_new_collection_is_cosine(self, client):
        """新建 collection 必须显式使用 cosine 距离空间。"""
        from app.infra import vector_store

        kb = _create_kb(client)
        assert vector_store.get_distance_space(kb["id"]) == "cosine"
        col = vector_store.get_client().get_collection(vector_store.collection_name(kb["id"]))
        assert col.configuration["hnsw"]["space"] == "cosine"

    def test_collection_metadata_records_model(self, client):
        """约束 3：collection metadata 记录 Embedding 模型与维度。"""
        from app.infra import vector_store

        kb = _create_kb(client)
        meta = vector_store.get_client().get_collection(vector_store.collection_name(kb["id"])).metadata
        assert meta["embedding_model"] == "text-embedding-v4"
        assert meta["embedding_dim"] == 1024
