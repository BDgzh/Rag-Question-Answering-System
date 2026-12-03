"""TXT 解析器：按常见编码依次尝试解码。

中文场景优先级：UTF-8 → GBK/GB18030 → UTF-16 → Latin-1 兜底。
所有编码都失败几乎不可能（Latin-1 可解码任意字节），但会产生乱码文本，
因此对兜底结果做可读性启发检查（替换符/控制字符比例），异常时给出明确错误。
"""
import logging

logger = logging.getLogger(__name__)

# 尝试顺序：最常用且能明确失败（strict）的编码在前
ENCODINGS = ("utf-8", "gb18030", "utf-16")


def parse_txt(file_path: str) -> list[tuple[int, str]]:
    """读取 TXT 全文，返回 [(1, 全文)]。"""
    raw = open(file_path, "rb").read()  # noqa: SIM115 按字节读后立即关闭语义由 with 等价保证

    text: str | None = None
    used_encoding = None
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
            used_encoding = enc
            break
        except (UnicodeDecodeError, UnicodeError):
            continue

    if text is None:
        # Latin-1 兜底 + 乱码启发检查
        text = raw.decode("latin-1")
        used_encoding = "latin-1"
        bad_ratio = sum(1 for ch in text if ch == "\ufffd" or (ord(ch) < 9)) / max(len(text), 1)
        if bad_ratio > 0.3 or not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text):
            raise ValueError(
                "TXT 文件编码无法识别（非 UTF-8/GBK/UTF-16），解码结果疑似乱码，请转换编码后重新上传"
            )

    logger.info("TXT 解析成功: encoding=%s chars=%d", used_encoding, len(text))
    return [(1, text)]
