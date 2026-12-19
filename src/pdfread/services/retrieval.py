"""Local lexical retrieval. Only supplied passage IDs may become clickable citations."""

import math
import re
from collections import Counter

from fastapi import HTTPException

from ..translate import context_window, estimate_tokens
from .reading import source

REFERENCE = re.compile(r"\[D(\d+)P(\d+)B(\d+)\]")
WORDS = re.compile(r"[a-z0-9_-]{2,}|[\u3400-\u9fff]{2,}")


def tokens(text):
    for word in WORDS.findall(text.lower()):
        if word[0] >= "\u3400":
            yield from (word[i : i + 2] for i in range(len(word) - 1))
        else:
            yield word


def chapter(doc, n):
    toc = sorted(doc.get("toc") or [], key=lambda row: row[2])
    if not toc:
        raise HTTPException(400, "未识别到章节，请选择当前页或全篇检索")
    level, start = 0, 1
    for depth, _, page in toc:
        if page <= n:
            level, start = depth, page
        elif not level or depth <= level:
            return start, page - 1
    return start, len(doc["pages"])


def passages(doc, page, scope, selection):
    if scope == "selection":
        text = str(selection.get("text", "")).strip()[:20000]
        if not text:
            raise HTTPException(400, "请先选中 PDF 中的文字")
        # A word selection may be shorter than, or span, an extracted paragraph.
        for p in doc["pages"][page - 1]:
            if text in source(p):
                return [(page, p.idx, text)]
        return [(page, -1, text)]
    start, end = chapter(doc, page) if scope == "chapter" else (1, len(doc["pages"]))
    rows = []
    for n, blocks in enumerate(doc["pages"], 1):
        for p in blocks:
            if (
                scope == "page"
                and n != page
                and not any(r[0] == page for r in getattr(p, "rects", ()))
            ):
                continue
            if scope == "chapter" and not start <= n <= end:
                continue
            if p.text.strip():
                rows.append((n, p.idx, source(p)))
    return rows


def ranked(rows, question, page):
    query = set(tokens(question))
    explicit = {int(n) for n in re.findall(r"(?:第\s*|page\s*)(\d+)", question, re.I)}
    matches = [Counter(w for w in tokens(r[2]) if w in query) for r in rows]
    df = Counter(w for m in matches for w in m)

    def score(i):
        n, _, text = rows[i]
        weight = sum(
            math.log(1 + (len(rows) - df[w] + 0.5) / (df[w] + 0.5))
            * v
            / (v + 0.8 + len(text) / 1200)
            for w, v in matches[i].items()
        )
        return (n in explicit, n == page, weight, -abs(n - page))

    order = sorted(range(len(rows)), key=score, reverse=True)
    # Include neighbours of top matches, opening context and conclusions.
    first = order[:8]
    return list(
        dict.fromkeys(
            first
            + [0, len(rows) - 1]
            + [j for i in first for j in (i - 1, i + 1) if 0 <= j < len(rows)]
            + order
        )
    )


def select(docs, payload, question, history, model, agent=False):
    scope = payload.get("scope", "document")
    if scope not in ("document", "page", "chapter", "selection", "compare"):
        raise HTTPException(400, "未知问答范围")
    selection = payload.get("selection") or {}
    if not isinstance(selection, dict):
        raise HTTPException(400, "选区无效")
    try:
        current = int(selection.get("page", 1) if scope == "selection" else payload.get("page", 1))
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, "页码无效") from None
    if not 1 <= current <= len(docs[0]["pages"]):
        raise HTTPException(400, "页码超出范围")
    window = context_window(model) or 32768
    overhead = (
        (6500 if agent else 3000)
        + sum(estimate_tokens(m["content"]) for m in history)
        + estimate_tokens(question)
    )
    budget = min(24000 if agent else 60000, window - overhead)
    if budget < 500 * len(docs):
        raise HTTPException(400, "历史对话过长，剩余空间不足，请新开对话")
    parts, keys, coverage = [], set(), []
    for j, doc in enumerate(docs):
        page = current if not j else 1
        rows = passages(doc, page, scope, selection)
        if not rows:
            raise HTTPException(400, "所选范围没有可提取的正文，请切换范围或进行 OCR")
        allowance = budget // len(docs)
        label = int(doc.get("lib") or 0)
        header = f"文献 D{label} {str(doc.get('title') or doc.get('name', ''))[:180]}"
        allowance -= estimate_tokens(header)
        parts.append(header)
        order = range(len(rows))
        clipped = False
        if sum(estimate_tokens(r[2]) + 18 for r in rows) > allowance:
            order = ranked(rows, question, page)
        used = []
        for i in order:
            n, idx, text = rows[i]
            key = f"[D{label}P{n}B{idx + 1}]"
            prefix = f"[第{n}页]{key} "
            cost = estimate_tokens(prefix + text) + 2
            if cost > allowance:
                if allowance < 60:
                    break
                clipped = True
                text = text[: max(1, allowance - 45)] + "…"
                cost = estimate_tokens(prefix + text) + 2
            used.append((i, prefix + text))
            keys.add(key)
            allowance -= cost
            if allowance < 20:
                break
        parts.extend(value for _, value in sorted(used))
        coverage.append(
            f"D{label} · {len(used)}/{len(rows)} 段" + ("（部分节选）" if clipped else "")
        )
    return "\n".join(parts), keys, "  /  ".join(coverage)


def checked(answer, keys):
    return list(
        dict.fromkeys(m.group(0) for m in REFERENCE.finditer(answer) if m.group(0) in keys)
    )[:100]


async def summarize(doc, tr, cache):
    """Split by chapter before reducing. Cache each stage for resumable long summaries."""
    from ..translate import Cache

    limit = min(24000, max(1000, (context_window(tr.model) or 32768) - 3500))
    chunks = []
    chunk = ""
    size = 0
    titles = {n for _, _, n in doc.get("toc", [])}
    for n, blocks in enumerate(doc["pages"], 1):
        if n in titles and chunk and size > limit // 2:
            chunks.append(chunk)
            chunk = ""
            size = 0
        for block in blocks:
            text = source(block)
            while text:
                part = f"[第{n}页] " + text[: limit - 40] + "\n"
                part_size = estimate_tokens(part)
                if chunk and size + part_size > limit:
                    chunks.append(chunk)
                    chunk = ""
                    size = 0
                chunk += part
                size += part_size
                text = text[limit - 40 :]
    if chunk:
        chunks.append(chunk)
    if not chunks:
        raise HTTPException(400, "未提取到可用正文")

    async def stage(value):
        key = Cache.key(value, tr.summary_model, "zh")
        hit = cache.get_many([key]).get(key)
        if hit:
            return hit, True
        result = await tr.summarize(value)
        cache.put_many([(key, result)])
        return result, False

    if len(chunks) == 1:
        return await stage(chunks[0])
    key = Cache.key("\x00".join(chunks), tr.summary_model + "-chapters", "zh")
    hit = cache.get_many([key]).get(key)
    if hit:
        return hit, True
    while len(chunks) > 1:
        summaries = [(await stage(c))[0][: limit // 4] for c in chunks]
        chunks = [
            "请综合以下连续章节的要点，保留关键数据和局限。\n" + "\n\n".join(summaries[i : i + 3])
            for i in range(0, len(summaries), 3)
        ]
    result, _ = await stage(chunks[0])
    cache.put_many([(key, result)])
    return result, False
