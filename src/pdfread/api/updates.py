"""Validate, download and stage a release for the desktop updater."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..paths import cache_dir
from ..release import (
    _ASSET_RE,
    _UPDATE_MAX,
    _UPDATE_REPO,
    _UPDATE_SUMS,
    _VER_RE,
    _ver_tuple,
)

router = APIRouter()


_download_lock = asyncio.Lock()  # 「仅下载」与「一键更新」写同一文件, 串行化


def _consume_update_result() -> dict | None:
    """启动时检查上次自动更新的结果(成功/失败), 只报一次。"""
    marker = cache_dir() / "update" / "pending.json"
    try:
        data = json.loads(marker.read_text("utf-8"))
        marker.unlink()
    except Exception:
        return None
    from .. import __version__

    want = str(data.get("version", ""))
    ok = bool(want) and _ver_tuple(__version__) >= _ver_tuple(want)
    return {"ok": ok, "version": want, "log": str(data.get("log", ""))}


@router.get("/api/update/check")
async def update_check(force: bool = False) -> dict:
    from ..server import _latest_release

    data = dict(await _latest_release(force))  # 复制, 不污染检查结果缓存
    data["apply_block"] = _apply_block()
    result = _consume_update_result()
    if result is not None:
        data["update_result"] = result
        from ..updater import cleanup

        await asyncio.to_thread(cleanup, cache_dir() / "update")  # 上次的暂存区/备份
    return data


def _apply_block() -> str:
    """一键安装不可用的原因; 可用时返回空串。"""
    if not getattr(sys, "frozen", False):
        return "源码/开发模式不支持自动安装，请用 pip 升级或到发布页重新下载"
    from ..paths import install_target
    from ..updater import preflight

    return preflight(install_target()[0])


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


async def _fetch_checksum(client, version: str, name: str) -> str:
    """从同一 Release 的 SHA256SUMS.txt 取安装包的校验值; 取不到则拒绝安装。"""
    url = f"https://github.com/{_UPDATE_REPO}/releases/download/v{version}/{_UPDATE_SUMS}"
    r = await client.get(url, headers={"User-Agent": "pdfread-updater"})
    if r.status_code == 200 and len(r.content) <= 65536:
        for line in r.text.splitlines():
            parts = line.split()
            if (
                len(parts) == 2
                and parts[1].lstrip("*") == name
                and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0])
            ):
                return parts[0].lower()
    raise HTTPException(
        502, f"该版本没有提供 {name} 的校验值，为安全起见不自动安装，请到发布页手动下载"
    )


async def _download_asset(data: dict, task: str = "") -> Path:
    """下载最新安装包到缓存目录并做 SHA-256 校验, 返回路径。

    - 只接受本仓库该版本 Release 下的固定地址(版本号/文件名也做格式校验)
    - 校验值取自同一 Release 的 SHA256SUMS.txt, 没有校验文件则拒绝
    - 先写 .part, 校验通过才改名; 已存在且校验一致的文件直接复用
    """
    from ..server import _set_progress, _update_client

    url = data.get("asset_url") or ""
    if not data.get("newer") or not url:
        raise HTTPException(400, data.get("error") or "没有可用的新版本")
    latest, name = str(data.get("latest", "")), str(data.get("asset_name", ""))
    expected = f"https://github.com/{_UPDATE_REPO}/releases/download/v{latest}/{name}"
    if not (_VER_RE.fullmatch(latest) and _ASSET_RE.fullmatch(name) and url == expected):
        raise HTTPException(400, "下载地址不合法")

    async with _download_lock:
        dest_dir = cache_dir() / "downloads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest, part = dest_dir / name, dest_dir / (name + ".part")
        try:
            async with _update_client(timeout=60.0, follow_redirects=True) as client:
                digest = await _fetch_checksum(client, latest, name)
                if dest.is_file() and await asyncio.to_thread(_sha256, dest) == digest:
                    _set_progress(task, "done", 1, 1)
                    return dest
                h = hashlib.sha256()
                async with client.stream(
                    "GET", url, headers={"User-Agent": "pdfread-updater"}
                ) as r:
                    if r.status_code != 200:
                        raise HTTPException(502, f"下载失败: HTTP {r.status_code}")
                    size = 0
                    total = int(r.headers.get("content-length") or 0) or None
                    with part.open("wb") as fh:
                        async for chunk in r.aiter_bytes(1 << 16):
                            size += len(chunk)
                            if size > _UPDATE_MAX:
                                raise HTTPException(413, "安装包过大")
                            fh.write(chunk)
                            h.update(chunk)
                            _set_progress(task, "download", size, total)
            if h.hexdigest() != digest:
                raise HTTPException(502, "安装包校验失败（SHA-256 不一致），已丢弃，请重试")
            part.replace(dest)
        except HTTPException:
            part.unlink(missing_ok=True)
            raise
        except Exception as exc:
            part.unlink(missing_ok=True)
            raise HTTPException(502, f"下载失败: {exc}") from None
    _set_progress(task, "done", 1, 1)
    return dest


@router.post("/api/update/download")
async def update_download(task: str = "") -> dict:
    """下载并校验最新安装包(「仅下载」, 以及「一键更新」确认前的下载阶段)。"""
    from ..server import _latest_release

    data = await _latest_release()
    dest = await _download_asset(data, task)
    return {
        "path": str(dest),
        "name": dest.name,
        "size": dest.stat().st_size,
        "version": data.get("latest", ""),
    }


@router.post("/api/update/apply")
async def update_apply() -> dict:
    """一键更新(用户确认后调用): 暂存新版本 -> 以新版本启动安装器 -> 本进程退出。

    安装器等本进程退出后才替换安装目录, 详见 updater 模块。
    写入 pending 标记, 下次启动时在检查接口中回执更新结果。
    仅打包后的桌面应用可用; 源码模式请用 pip 升级。
    """
    block = _apply_block()
    if block:
        raise HTTPException(400, block)
    from .. import updater
    from ..paths import install_target
    from ..server import _latest_release

    data = await _latest_release()
    pkg = await _download_asset(data)  # 已下载且校验一致时直接复用
    target = install_target()[0]
    workdir = cache_dir() / "update"
    workdir.mkdir(parents=True, exist_ok=True)
    version = str(data.get("latest", ""))
    log_path = workdir / "update.log"
    try:
        exe, plan = await asyncio.to_thread(
            updater.prepare, pkg, target, os.getpid(), version, workdir
        )
    except Exception as exc:
        raise HTTPException(500, f"准备更新失败: {exc}") from None

    marker = workdir / "pending.json"
    marker.write_text(
        json.dumps(
            {"version": version, "ts": time.time(), "log": str(log_path)}, ensure_ascii=False
        ),
        "utf-8",
    )
    try:
        updater.spawn(exe, plan)
    except Exception as exc:
        marker.unlink(missing_ok=True)
        raise HTTPException(500, f"启动安装器失败: {exc}") from None
    from ..server import _schedule_exit

    _schedule_exit()  # 不依赖前端再调 shutdown, 安装器等的就是本进程退出
    return {"ok": True, "version": version, "log": str(log_path), "install_dir": str(target)}
