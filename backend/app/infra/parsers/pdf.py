"""PDF 解析器：使用 pypdf 逐页提取文本，保留页码。

返回 [(page_number, text)]，页码从 1 开始（与人类阅读习惯一致）。
扫描件/无文本层 PDF 会得到空文本，由调用方判定为解析失败（一期不做 OCR）。
"""
import logging

from pypdf import PdfReader

logger = logging.getLogger(__name__)


def parse_pdf(file_path: str) -> list[tuple[int, str]]:
    """逐页提取 PDF 文本。

    异常（损坏文件、加密文件）向上抛出，由流水线统一捕获并标记 failed。
    """
    reader = PdfReader(file_path)
    if reader.is_encrypted:
        # 尝试空密码解密（部分 PDF 仅加了权限限制）；失败则抛错
        try:
            reader.decrypt("")
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"PDF 已加密，无法解析: {e}") from e

    pages: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as e:  # noqa: BLE001 单页损坏不拖垮整篇
            logger.warning("PDF 第 %d 页提取失败: %s", i, e)
            text = ""
        pages.append((i, text))
    return pages
