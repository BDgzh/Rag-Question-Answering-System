"""P2 单元测试：解析器、清洗、切分（纯函数，无网络无 DB）。"""
import pytest
from fpdf import FPDF


def _make_pdf(pages_text: list[str]) -> bytes:
    """用 fpdf2 生成多页 PDF（ASCII 文本）。"""
    pdf = FPDF()
    for text in pages_text:
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


class TestParsers:
    def test_pdf_multipage_page_numbers(self, tmp_path):
        """PDF 多页解析：逐页提取且页码保留。"""
        from app.infra.parsers import parse_document

        p = tmp_path / "multi.pdf"
        p.write_bytes(_make_pdf(["Page one content about apples.", "Page two content about bananas."]))
        pages = parse_document(str(p), "pdf")
        assert len(pages) == 2
        assert pages[0][0] == 1 and pages[1][0] == 2
        assert "apples" in pages[0][1]
        assert "bananas" in pages[1][1]

    def test_txt_utf8_chinese(self, tmp_path):
        from app.infra.parsers import parse_document

        p = tmp_path / "a.txt"
        p.write_text("这是一段中文测试文本。\n第二行内容。", encoding="utf-8")
        pages = parse_document(str(p), "txt")
        assert pages[0][0] == 1
        assert "中文测试" in pages[0][1]

    def test_txt_gbk(self, tmp_path):
        """GBK 编码 TXT 应正确解码。"""
        from app.infra.parsers import parse_document

        p = tmp_path / "gbk.txt"
        p.write_bytes("GBK编码的中文内容，用于测试。".encode("gbk"))
        pages = parse_document(str(p), "txt")
        assert "GBK编码" in pages[0][1]

    def test_docx_paragraphs(self, tmp_path):
        from docx import Document as DocxDocument

        from app.infra.parsers import parse_document

        p = tmp_path / "a.docx"
        d = DocxDocument()
        d.add_paragraph("第一段落：知识库问答。")
        d.add_paragraph("第二段落：向量检索。")
        d.save(str(p))
        pages = parse_document(str(p), "docx")
        assert "第一段落" in pages[0][1]
        assert "第二段落" in pages[0][1]

    def test_broken_pdf_raises(self, tmp_path):
        """损坏 PDF（魔数正确但结构损坏）应抛异常而非静默返回空。"""
        from app.infra.parsers import parse_document

        p = tmp_path / "broken.pdf"
        p.write_bytes(b"%PDF-1.4\nthis is not a real pdf body")
        with pytest.raises(Exception):
            parse_document(str(p), "pdf")

    def test_unsupported_type_raises(self, tmp_path):
        from app.infra.parsers import parse_document

        p = tmp_path / "a.exe"
        p.write_bytes(b"MZ fake")
        with pytest.raises(ValueError, match="不支持的文件类型"):
            parse_document(str(p), "exe")


class TestCleaning:
    def test_compress_whitespace_and_newlines(self):
        from app.infra.cleaning import clean_text

        raw = "标题\r\n\n\n\n\n正文  内容\t更多   空格\n\n\n\n结尾\u200b"
        cleaned = clean_text(raw)
        assert "\r" not in cleaned
        assert "\n\n\n" not in cleaned  # 空行压缩
        assert "正文 内容 更多 空格" in cleaned  # 行内空白压缩、正文保留
        assert "\u200b" not in cleaned

    def test_keep_structure(self):
        """不过度清洗：段落分隔与句读保留。"""
        from app.infra.cleaning import clean_text

        raw = "第一段第一句。第一段第二句。\n\n第二段内容。"
        cleaned = clean_text(raw)
        assert "第一段第一句。第一段第二句。" in cleaned
        assert "\n\n" in cleaned  # 段落间隔保留


class TestChunking:
    def _long_text(self) -> str:
        return "。".join(f"第{i}句这是用于测试切分的重复内容填充到足够长度" for i in range(60)) + "。"

    def test_basic_size_and_overlap(self):
        from app.infra.chunking import split_text

        text = self._long_text()
        chunks = split_text([(1, text)], chunk_size=500, chunk_overlap=50)
        assert len(chunks) > 1
        for c in chunks:
            assert len(c.content) <= 500 + 50  # 内容 ≤ size（overlap 前缀另计）
            assert c.content.strip()
        # 连续 chunk 存在 overlap：后者的开头片段出现在前者中
        for a, b in zip(chunks, chunks[1:]):
            assert b.content[:15] in a.content

    def test_chunk_index_continuous(self):
        from app.infra.chunking import split_text

        chunks = split_text([(1, self._long_text())])
        assert [c.chunk_index for c in chunks] == list(range(len(chunks)))

    def test_cross_page_page_numbers(self):
        """页码映射：起始偏移所在页。第 2 页的 chunk 页码为 2。"""
        from app.infra.chunking import split_text

        page1 = "。".join(f"第一页句子{i}内容" for i in range(40))
        page2 = "。".join(f"第二页句子{i}内容" for i in range(40))
        chunks = split_text([(1, page1), (2, page2)], chunk_size=300, chunk_overlap=30)
        assert chunks, "应产生 chunk"
        assert any(c.page_number == 1 for c in chunks)
        assert any(c.page_number == 2 for c in chunks)

    def test_short_text_single_chunk(self):
        from app.infra.chunking import split_text

        chunks = split_text([(1, "短文本不需要切分。")])
        assert len(chunks) == 1
        assert chunks[0].chunk_index == 0
        assert chunks[0].page_number == 1

    def test_empty_text(self):
        from app.infra.chunking import split_text

        assert split_text([(1, "")]) == []
        assert split_text([(1, "   \n\n  ")]) == []

    def test_overlap_must_be_smaller(self):
        from app.infra.chunking import split_text

        with pytest.raises(ValueError):
            split_text([(1, "abc")], chunk_size=10, chunk_overlap=10)
