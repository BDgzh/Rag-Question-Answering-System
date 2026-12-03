"""DOCX 解析器：使用 python-docx 提取段落文本。

DOCX 没有固定分页概念，返回单页 [(1, 全文)]，page_number 置 None 语义由上层处理。
段落间用换行连接，保留正文结构。
"""
import logging

import docx as python_docx

logger = logging.getLogger(__name__)


def parse_docx(file_path: str) -> list[tuple[int, str]]:
    """提取 DOCX 全部段落文本（含表格单元格，按行序拼接）。"""
    document = python_docx.Document(file_path)
    parts: list[str] = []

    for para in document.paragraphs:
        text = para.text.strip()
        if text:
            parts.append(text)

    # 表格内容也属于正文，按「单元格 | 单元格」拼行，避免表格信息丢失
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))

    return [(1, "\n".join(parts))]
