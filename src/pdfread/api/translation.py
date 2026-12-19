"""Reading index and translation streams."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ..runtime import STATE, _base_cfg, _document, _library, _sse
from ..services import reading
from ..settings import get_parse
from ..translate import TransConfig

router = APIRouter()


@router.get("/api/reading")
def reading_index(doc: str):
    return reading.reading_data(_document(doc), STATE["cfg"], STATE["cache"], _library())


@router.get("/api/translate")
async def translate_stream(
    start: int = 1,
    end: int = 0,
    focus: int = 0,
    only: str = "",
    lang: str = "zh",
    doc: str = "",
) -> StreamingResponse:
    """逐页流式翻译(SSE)。边翻边推, 前端立即可读。"""
    current = _document(doc)
    pages = current["pages"]
    if not pages:
        raise HTTPException(400, "尚未加载 PDF")

    total = len(pages)
    end = total if end == 0 else end
    if not 1 <= start <= end <= total or lang != "zh":
        raise HTTPException(400, "页码范围无效，或目标语言不是 zh")

    cfg: TransConfig = _base_cfg()
    options = get_parse()
    try:
        tr = reading.translator(current, cfg, STATE["cache"], _library())
    except Exception as e:
        raise HTTPException(400, str(e))

    order = list(range(start, end + 1))
    if only:
        try:
            order = list(dict.fromkeys(int(s) for s in only.split(",")))
        except ValueError:
            raise HTTPException(400, "页码无效") from None
        if not order or any(n < start or n > end for n in order):
            raise HTTPException(400, "页码超出范围")
    if focus in order:
        offset = order.index(focus)
        order = order[offset:] + order[:offset]

    async def gen():
        tasks = set()
        failed = 0
        try:
            yield _sse("meta", {"start": start, "end": end, "total": total, "doc": current["id"]})

            async def work(n):
                blocks = pages[n - 1]
                indexes = [i for i, p in enumerate(blocks) if reading.eligible(p, options)]
                values = (
                    await tr.translate([blocks[i].text for i in indexes], lang) if indexes else []
                )
                if len(values) != len(indexes):
                    raise ValueError("翻译结果段落数不匹配")
                out = [""] * len(blocks)
                for i, value in zip(indexes, values):
                    out[i] = value
                return n, [reading.item(p, value) for p, value in zip(blocks, out)]

            pending = iter(order)
            for _ in range(min(cfg.concurrency, len(order))):
                tasks.add(asyncio.create_task(work(next(pending))))
            while tasks:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    tasks.remove(task)
                    n, items = task.result()
                    failed += sum(it["status"] == "failed" for it in items)
                    yield _sse("page", {"page": n, "items": items, "doc": current["id"]})
                    following = next(pending, None)
                    if following is not None:
                        tasks.add(asyncio.create_task(work(following)))
            yield _sse("done", {"ok": failed == 0, "failed": failed})
        except Exception:
            yield _sse("failure", {"message": "翻译任务中断，请重试；已完成段落保留在缓存中"})
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/polish")
async def polish_stream(doc: str = "", lang: str = "zh") -> StreamingResponse:
    """整体润色(第二遍): 取全部已缓存译文, 逐页顺序润色,
    每页携带上一页润色结尾约 300 字作为衔接上下文。"""
    current = _document(doc)
    pages = current["pages"]
    if not pages:
        raise HTTPException(400, "尚未加载文档")
    if lang != "zh":
        raise HTTPException(400, "目标语言仅支持 zh")

    cfg: TransConfig = _base_cfg()
    options = get_parse()
    try:
        tr = reading.translator(current, cfg, STATE["cache"], _library())
    except Exception as e:
        raise HTTPException(400, str(e))

    async def gen():
        from ..paper import unmask_formulas

        context = ""
        skipped = 0
        try:
            yield _sse("meta", {"total": len(pages), "doc": current["id"]})
            for n in range(1, len(pages) + 1):
                idxs, kinds, srcs, dsts = [], [], [], []
                for p in pages[n - 1]:
                    if not reading.eligible(p, options):
                        continue
                    formulas = getattr(p, "formulas", None) or {}
                    dst = tr.lookup(p.text, lang)
                    if not dst:
                        continue
                    src = unmask_formulas(p.text, formulas) if formulas else p.text
                    dst = unmask_formulas(dst, formulas) if formulas else dst
                    idxs.append(p.idx)
                    kinds.append(p.kind)
                    srcs.append(src)
                    dsts.append(dst)
                if not dsts:
                    skipped += 1
                    yield _sse("page", {"page": n, "skip": True, "doc": current["id"]})
                    continue
                polished = await tr.polish(dsts, context, lang)
                context = polished[-1][-300:]
                items = [
                    {"idx": i, "kind": k, "src": s, "dst": d, "status": "success"}
                    for i, k, s, d in zip(idxs, kinds, srcs, polished)
                ]
                yield _sse("page", {"page": n, "items": items, "doc": current["id"]})
            yield _sse("done", {"ok": True, "skipped": skipped})
        except Exception:
            yield _sse("failure", {"message": "润色任务中断，请重试；已完成页面保留在缓存中"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/translate-text")
async def translate_text(payload: dict) -> dict:
    """划词翻译: 翻译一小段选中文字(走翻译缓存, 重复划不重复计费)。"""
    current = _document(str(payload.get("doc", "")))
    text = str(payload.get("text", "")).strip()
    if not text or len(text) > 20000:
        raise HTTPException(400, "文本为空或过长(上限 20000 字符)")
    cfg: TransConfig = _base_cfg()
    try:
        tr = reading.translator(current, cfg, STATE["cache"], _library())
    except Exception as e:
        raise HTTPException(400, str(e))
    values = await tr.translate([text], "zh")
    dst = values[0] if values else ""
    if dst.startswith("[翻译失败]"):
        raise HTTPException(502, dst)
    return {"dst": dst}
