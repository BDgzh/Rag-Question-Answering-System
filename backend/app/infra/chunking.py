"""递归字符切分器（模块 6，纯函数、无 IO，最易测试）。

切分策略：
1. 页级文本按顺序拼接为全文，并建立「字符偏移 → 页码」映射表；
   —— 跨页段落自然合并为一个 chunk，chunk.page_number 取其起始偏移所在页。
2. 按分隔符优先级递归切分：段落("\n\n") → 行("\n") → 句号类 → 逗号类 → 空格 → 硬切。
   —— 优先在语义边界切开，避免句子被拦腰截断。
3. 相邻 chunk 保留 overlap：后一个 chunk 的头部回退 overlap 个字符（对齐到分隔符，
   避免从词中间开始），防止关键信息恰好在边界被切断。

参数选择依据（chunk_size=500, overlap=50）：
- 500 字符 ≈ 中文 300~500 token：既能承载完整段落语义，检索粒度又不至于过粗；
- overlap=50（约 10%）：经验值，足以衔接上下文，又不会显著放大存储成本。
"""
import re
import uuid as _uuid
from dataclasses import dataclass

# 分隔符优先级：越靠前语义边界越强
SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]


@dataclass
class ChunkData:
    """切分产物：content 为文本，page_number 为起始偏移所在页，chunk_index 全文连续。"""
    chunk_index: int
    content: str
    page_number: int | None


def _build_page_map(pages: list[tuple[int, str]]) -> tuple[str, list[tuple[int, int]]]:
    """拼接全文并构建偏移映射。返回 (full_text, [(start_offset, page_number)])。"""
    parts: list[str] = []
    offsets: list[tuple[int, int]] = []
    pos = 0
    for page_no, text in pages:
        if not text:
            continue
        if parts:
            joiner = "\n\n"  # 页间用段落分隔，保持语义边界
            parts.append(joiner)
            pos += len(joiner)
        offsets.append((pos, page_no))
        parts.append(text)
        pos += len(text)
    return "".join(parts), offsets


def _page_at(offsets: list[tuple[int, int]], pos: int) -> int | None:
    """二分查找偏移 pos 所在页码。"""
    page = None
    for start, page_no in offsets:
        if start <= pos:
            page = page_no
        else:
            break
    return page


def _split_by_separators(text: str, size: int, seps: list[str]) -> list[str]:
    """递归切分：当前分隔符切不开或片段仍超长时降级到下一级分隔符。"""
    if len(text) <= size:
        return [text] if text.strip() else []

    if not seps:
        # 无分隔符可用：按 size 硬切
        return [text[i:i + size] for i in range(0, len(text), size) if text[i:i + size].strip()]

    sep, rest = seps[0], seps[1:]
    if sep == "":
        return [text[i:i + size] for i in range(0, len(text), size) if text[i:i + size].strip()]

    segments = text.split(sep)
    # 保留分隔符在片段尾部，避免丢失标点信息
    if sep != "\n\n" and sep != "\n":
        segments = [s + sep for s in segments[:-1]] + [segments[-1]] if len(segments) > 1 else segments

    results: list[str] = []
    buffer = ""
    for seg in segments:
        candidate = buffer + seg if buffer else seg
        if len(candidate) <= size:
            buffer = candidate
            continue
        if buffer:
            results.append(buffer)
            buffer = ""
        if len(seg) <= size:
            buffer = seg
        else:
            # 单段仍超长：降级更细分隔符递归
            results.extend(_split_by_separators(seg, size, rest))
    if buffer.strip():
        results.append(buffer)
    return [r for r in results if r.strip()]


def _align_overlap(full_text: str, chunk_start: int) -> int:
    """overlap 起点向后对齐到非空白字符，避免从空白/标点中断处开始。"""
    while chunk_start < len(full_text) and full_text[chunk_start] in " \n\t":
        chunk_start += 1
    return chunk_start


def split_text(
    pages: list[tuple[int, str]],
    chunk_size: int = 500,
    chunk_overlap: int = 50,
) -> list[ChunkData]:
    """主入口：页级文本 → ChunkData 列表（含 page_number 与连续 chunk_index）。"""
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap 必须小于 chunk_size")

    full_text, offsets = _build_page_map(pages)
    if not full_text.strip():
        return []

    pieces = _split_by_separators(full_text, chunk_size, SEPARATORS)

    chunks: list[ChunkData] = []
    search_from = 0  # 定位每个 piece 在全文中的位置（full_text 无重复长片段时可靠）
    for idx, piece in enumerate(pieces):
        pos = full_text.find(piece, search_from)
        if pos == -1:
            pos = search_from  # 极端情况（全文含重复片段）兜底
        search_from = pos + max(len(piece) - chunk_overlap, 1)

        # 非首个 chunk 时回退 overlap 个字符，纳入上文衔接
        content = piece
        if idx > 0 and chunk_overlap > 0:
            overlap_start = _align_overlap(full_text, max(pos - chunk_overlap, 0))
            prefix = full_text[overlap_start:pos]
            if prefix.strip():
                content = prefix + piece

        chunks.append(
            ChunkData(
                chunk_index=idx,
                content=content.strip(),
                page_number=_page_at(offsets, pos),
            )
        )
    return chunks


def new_vector_id() -> str:
    """生成 Chroma 向量 ID（uuid，全局唯一，重处理时天然不冲突）。"""
    return _uuid.uuid4().hex
