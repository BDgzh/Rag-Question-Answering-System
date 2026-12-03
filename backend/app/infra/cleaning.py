"""文本清洗（流水线第 ② 步之后）。

清洗原则：去无意义空白与多余换行，但保留段落结构——不过度清洗导致正文丢失。
不做的事：不去停用词、不改写、不删除任何含内容的行。
"""
import re

# 行内连续空白（制表符等）压成单个空格；保留中文语义不受影响
_INLINE_WS = re.compile(r"[ \t\x0b\f\r]+")
# 连续 3 个以上换行压成 2 个（保留段落间隔）
_MULTI_NL = re.compile(r"\n{3,}")
# 每行首尾空白
_LINE_TRAILING = re.compile(r"[ \t]+(?=\n)|\n[ \t]+")


def clean_text(text: str) -> str:
    """清洗单页/单段文本：
    1. 去除 BOM 与零宽字符；
    2. 行内空白压缩为单空格；
    3. 行尾空白去除；
    4. 3 个以上连续换行压缩为空行（段落分隔）。
    """
    if not text:
        return ""
    # BOM / 零宽字符 / 软连字符
    text = text.replace("\ufeff", "").replace("\u200b", "").replace("\u00ad", "")
    # 统一换行符
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 逐行处理：压缩行内空白、去行尾空白
    lines = [_INLINE_WS.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    # 压缩多余空行
    text = _MULTI_NL.sub("\n\n", text)
    return text.strip()
