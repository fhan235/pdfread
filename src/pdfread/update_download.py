"""Resumable, signed update packages. The UI never supplies a URL or a path."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
import tempfile

import httpx
from fastapi import HTTPException

from . import __version__, manifest
from .paths import cache_dir
from .release import _UPDATE_REPO, _asset_name, _ver_tuple

LOCK = asyncio.Lock()
_active = {}
_download_base = f"https://github.com/{_UPDATE_REPO}/releases/download/v"


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(manifest.canonical(data))
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def cached(version="", name="", *, check=False):
    """A signed receipt is sufficient for offline installation. Rehash before use."""
    folder = cache_dir() / "downloads"
    try:
        envelope = json.loads((folder / "verified.json").read_bytes())
        want = envelope["payload"]["version"]
        if (version and version != want) or _ver_tuple(want) <= _ver_tuple(__version__):
            return None
        asset = manifest.verify(envelope, want, name or _asset_name())
        path = folder / asset["filename"]
        if path.stat().st_size != asset["size"] or (check and sha256(path) != asset["sha256"]):
            return None
        return want, path, envelope
    except (OSError, KeyError, TypeError, ValueError):
        return None


def asset_url(version, name):
    return f"{_download_base}{version}/{name}"


async def get_manifest(client, version, name):
    r = await client.get(asset_url(version, "update.json"))
    if r.status_code >= 500 or r.status_code in (408, 429):
        raise ConnectionError
    if r.status_code != 200 or len(r.content) > 256 * 1024:
        raise HTTPException(502, "缺少已签名的更新清单，请检查网络或到发布页查看")
    try:
        envelope = json.loads(r.content)
        manifest.verify(envelope, version, name)
        return envelope
    except (ValueError, TypeError):
        raise HTTPException(502, "更新清单签名、版本或平台校验失败，已停止更新") from None


def pause(task):
    event = _active.get(task)
    if event:
        event.set()
    return bool(event)


def _report(task, stage, done=0, total=None, **more):
    from .server import _set_progress, PROGRESS

    if task:
        _set_progress(task, stage, done, total)
        PROGRESS[task].update(more)


class BadPackage(Exception):
    pass


def space(folder, needed):
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise HTTPException(
            507, f"磁盘空间不足，需要 {needed / 1048576:.1f} MB，剩余 {free / 1048576:.1f} MB"
        )


async def _transfer(client, url, part, total, task, stop):
    offset = part.stat().st_size if part.is_file() else 0
    if offset == total:
        return
    if offset > total:
        part.unlink()
        offset = 0
    headers = {"User-Agent": "pdfread-updater", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    async with client.stream("GET", url, headers=headers) as response:
        status = response.status_code
        if status == 206:
            if response.headers.get("content-range") != f"bytes {offset}-{total - 1}/{total}":
                raise BadPackage
        elif status == 200:
            offset = 0  # server ignored Range
        elif status == 416:
            raise BadPackage
        elif status >= 500 or status in (408, 429):
            raise ConnectionError
        else:
            raise HTTPException(502, f"下载失败（HTTP {status}），请检查代理或前往发布页")
        space(part.parent, total - offset)
        done, start = offset, time.monotonic()
        with part.open("ab" if offset else "wb") as f:
            async for chunk in response.aiter_bytes(65536):
                if stop.is_set():
                    return
                done += len(chunk)
                if done > total:
                    raise BadPackage
                f.write(chunk)
                speed = (done - offset) / max(0.1, time.monotonic() - start)
                _report(
                    task,
                    "download",
                    done,
                    total,
                    speed=int(speed),
                    eta=round((total - done) / max(1, speed)),
                )
        if done < total:
            raise ConnectionError


async def download(data, task="", retry=True):
    from .server import _update_client

    version, name = data.get("latest", ""), data.get("asset_name", "")
    url = data.get("asset_url")
    if not data.get("newer") or not url:
        raise HTTPException(400, data.get("error") or "没有可用的新版本")
    if (
        not re.fullmatch(r"\d+\.\d+\.\d+", version)
        or name != _asset_name()
        or url != asset_url(version, name)
        or _ver_tuple(version) <= _ver_tuple(__version__)
    ):
        raise HTTPException(400, "版本、平台或下载地址不合法")
    async with LOCK:
        receipt = await asyncio.to_thread(cached, version, name, check=True)
        if receipt:
            _report(task, "done", 1, 1)
            return receipt[1]
        stop = _active[task] = asyncio.Event()
        try:
            folder = cache_dir() / "downloads"
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / name
            attempts = 4 if retry else 1
            envelope = data.get("manifest")
            for attempt in range(attempts):
                if stop.is_set():
                    break
                try:
                    async with await asyncio.to_thread(
                        _update_client, timeout=30.0, follow_redirects=True
                    ) as client:
                        if not envelope:
                            envelope = await get_manifest(client, version, name)
                        asset = manifest.verify(envelope, version, name)
                        part = folder / (name + "." + asset["sha256"] + ".part")
                        for stale in folder.glob(name + ".*.part"):
                            if stale != part:
                                stale.unlink(missing_ok=True)
                        await _transfer(client, url, part, asset["size"], task, stop)
                    if stop.is_set():
                        break
                    _report(task, "verify")
                    if await asyncio.to_thread(sha256, part) != asset["sha256"]:
                        raise BadPackage
                    part.replace(dest)
                    write_json(folder / "verified.json", envelope)
                    _report(task, "done", 1, 1)
                    return dest
                except BadPackage:
                    part.unlink(missing_ok=True)
                    if attempt >= min(1, attempts - 1):
                        raise HTTPException(502, "安装包校验失败，已丢弃，请重试") from None
                except (httpx.TransportError, ConnectionError, TimeoutError):
                    if attempt == attempts - 1:
                        raise HTTPException(
                            502, "连接中断，已保留下载进度。请检查网络或代理后继续"
                        ) from None
                    _report(task, "retry", attempt=attempt + 1)
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=2**attempt)
                    except asyncio.TimeoutError:
                        pass
            raise HTTPException(409, "下载已暂停，稍后可继续")
        except OSError as exc:
            raise HTTPException(507, "写入安装包失败，请检查剩余空间和下载目录权限") from exc
        finally:
            _active.pop(task, None)
