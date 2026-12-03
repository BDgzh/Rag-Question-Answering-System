"""解析器分发（模块 5）：按文件类型路由到具体解析器。

统一输出格式：[(page_number, text)]，其中 page_number 从 1 开始；
DOCX/TXT 无真实分页，返回 (1, 全文)，由切分层通过偏移映射统一处理。
"""
import logging
from pathlib import Path

from app.infra.parsers import docx as docx_parser
from app.infra.parsers import pdf as pdf_parser
from app.infra.parsers import txt as txt_parser

logger = logging.getLogger(__name__)

PageText = tuple[int, str]


def parse_document(file_path: str, file_type: str) -> list[PageText]:
    """按扩展名分发解析。不支持的类型/解析异常向上抛出，由流水线标记 failed。"""
    file_type = file_type.lower().lstrip(".")
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    if file_type == "pdf":
        pages = pdf_parser.parse_pdf(file_path)
    elif file_type == "docx":
        pages = docx_parser.parse_docx(file_path)
    elif file_type == "txt":
        pages = txt_parser.parse_txt(file_path)
    else:
        raise ValueError(f"不支持的文件类型: {file_type}")

    total_chars = sum(len(t) for _, t in pages)
    logger.info("解析完成: %s type=%s pages=%d chars=%d", path.name, file_type, len(pages), total_chars)
    return pages
