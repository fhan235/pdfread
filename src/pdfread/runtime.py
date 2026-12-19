"""Shared reader state and request helpers for the local single-process server."""

import json
from dataclasses import replace

from fastapi import HTTPException

from .library import Library
from .translate import TransConfig

STATE: dict = {
    "pdf": None,
    "doc": None,
    "pages": [],
    "sizes": [],
    "roots": [],
    "cfg": None,
    "cache": None,
    "library": None,
    "docs": {},
}


def _document(doc: str = "") -> dict:
    current = STATE["docs"].get(doc) if doc else STATE["doc"]
    if current is None:
        raise HTTPException(
            410 if doc else 400, "文档已过期，请重新打开" if doc else "尚未加载 PDF"
        )
    return current


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _base_cfg() -> TransConfig:
    """取当前翻译配置的副本。

    未配置模型时 STATE["cfg"] 为 None, 直接 replace() 会抛 TypeError
    变成 500 纯文本, 前端解析不出原因; 这里转成可读的 400。
    """
    cfg = STATE["cfg"]
    if cfg is None:
        raise HTTPException(400, "尚未配置模型，请先在顶部设置里选择服务并填写 API Key")
    return replace(cfg)


def _library() -> Library:
    lib = STATE.get("library")
    if lib is None:
        raise HTTPException(500, "文库未初始化")
    return lib


def _qa_cfg() -> TransConfig:
    """问答/速读专用配置: 若该服务配置了独立的问答模型则覆盖, 否则沿用翻译模型。"""
    from .settings import profile

    cfg: TransConfig = _base_cfg()
    qa = profile(cfg.provider).get("qa_model", "").strip()
    if qa:
        cfg = replace(cfg, model=qa)
    return cfg
