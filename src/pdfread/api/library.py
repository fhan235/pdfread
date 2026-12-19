"""Library organization, reading progress and highlights."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..runtime import STATE, _document, _library

router = APIRouter()


@router.get("/api/library")
def library_overview() -> dict:
    return _library().overview()


@router.post("/api/library/folders")
def library_add_folder(payload: dict) -> dict:
    try:
        return _library().add_folder(str(payload.get("name", "")))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/library/folders/rename")
def library_rename_folder(payload: dict) -> dict:
    try:
        _library().rename_folder(int(payload.get("id", 0)), str(payload.get("name", "")))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}


@router.post("/api/library/folders/delete")
def library_delete_folder(payload: dict) -> dict:
    _library().delete_folder(int(payload.get("id", 0)))
    return {"ok": True}


@router.post("/api/library/documents/move")
def library_move_doc(payload: dict) -> dict:
    folder = payload.get("folder_id")
    try:
        _library().move_document(int(payload.get("id", 0)), int(folder) if folder else None)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}


@router.post("/api/library/documents/rename")
def library_rename_doc(payload: dict) -> dict:
    """改文库条目的显示标题; 传空串则清除, 下次打开恢复用元数据标题。"""
    title = payload.get("title")
    if title is not None and not isinstance(title, str):
        raise HTTPException(400, "title 必须是字符串")
    try:
        lib_id = int(payload.get("id", 0))
        _library().rename_document(lib_id, title)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    # 已打开的文档(标签页)显示的是内存里的 title, 得一并更新, 否则标签栏
    # 和标题栏仍是旧名字。清空时回退到 PDF 元数据标题。
    title = (title or "").strip()[:200]
    updated: dict[str, str] = {}
    for d in STATE["docs"].values():
        if d.get("lib") == lib_id:
            d["title"] = title or d.get("meta_title", "")
            updated[d["id"]] = d["title"]
            if not title and d["title"]:
                # 解锁后文库里的标题也恢复成元数据标题(否则要等下次打开)
                try:
                    _library().upsert_document(str(d["path"]), d["name"], d["title"])
                except Exception:
                    pass
    return {"ok": True, "docs": updated}


@router.post("/api/library/documents/tags")
def library_set_tags(payload: dict) -> dict:
    tags = payload.get("tags")
    if not isinstance(tags, list):
        raise HTTPException(400, "tags 必须是数组")
    try:
        _library().set_tags(int(payload.get("id", 0)), tags)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}


@router.post("/api/library/documents/remove")
def library_remove_doc(payload: dict) -> dict:
    """从文库移除条目(不删除磁盘文件, 不影响已打开的标签)。"""
    _library().remove_document(int(payload.get("id", 0)))
    return {"ok": True}


@router.post("/api/library/progress")
def library_progress(payload: dict) -> dict:
    """记录阅读进度(当前页码)。"""
    try:
        _library().set_progress(int(payload.get("id", 0)), int(payload.get("page", 0)))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True}


@router.post("/api/library/open")
async def library_open(payload: dict) -> dict:
    """从文库打开文档。文库条目本身是用户授权的白名单,
    仍校验文件存在与扩展名, 防数据库被篡改后读取任意文件。"""
    from ..server import _inspect, _register, _within_roots, file_sha256, info

    entry = _library().document_path(int(payload.get("id", 0)))
    if entry is None:
        raise HTTPException(404, "文档不在文库中")
    raw, name = entry
    p = Path(raw).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() not in (".pdf", ".epub", ".txt"):
        raise HTTPException(404, "文件已不在原位置，请重新导入")
    # 已打开的文档直接激活, 不重复解析(整篇解析是打开的主要耗时)
    for old in STATE["docs"].values():
        if old["path"] == p:
            STATE.update(pdf=p, doc=old, pages=old["pages"], sizes=old["sizes"])
            try:
                if STATE["library"] is not None:
                    STATE["library"].upsert_document(str(p), old["name"], old.get("title") or "")
            except Exception:
                pass
            return info(old["id"])
    if not _within_roots(p):
        parent = p.parent
        if parent.is_dir():
            STATE["roots"].append(parent)
    data = await _inspect(p, True)
    # 顺带回填哈希: 查重功能上线前入库的老记录借此逐步获得判重能力
    current = _register(p, data, name, sha=await asyncio.to_thread(file_sha256, p))
    return info(current["id"])


@router.get("/api/highlights")
def list_marks(doc: str = "") -> dict:
    current = _document(doc)
    if not current.get("lib"):
        return {"items": []}
    return {"items": _library().list_highlights(current["lib"])}


@router.post("/api/highlights")
def add_mark(payload: dict) -> dict:
    current = _document(str(payload.get("doc", "")))
    if not current.get("lib"):
        raise HTTPException(400, "该文档未登记到文库")
    if not (1 <= int(payload.get("page", 0)) <= len(current["pages"])):
        raise HTTPException(400, "页码超出范围")
    try:
        return _library().add_highlight(
            current["lib"],
            int(payload.get("page", 0)),
            payload.get("rects"),
            str(payload.get("color", "yellow")),
            str(payload.get("original", ""))[:20000],
            str(payload.get("translation", ""))[:20000],
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/highlights/color")
def recolor_mark(payload: dict) -> dict:
    try:
        ok = _library().set_highlight_color(
            int(payload.get("id", 0)), str(payload.get("color", ""))
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from None
    if not ok:
        raise HTTPException(404, "划线不存在")
    return {"ok": True}


@router.post("/api/highlights/delete")
def delete_mark(payload: dict) -> dict:
    _library().delete_highlight(int(payload.get("id", 0)))
    return {"ok": True}
