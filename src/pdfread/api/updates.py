"""Version discovery, transfer controls, launch receipts and install coordination."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import __version__, manifest, updater, update_download as packages
from ..paths import cache_dir, config_dir, install_target
from ..release import _UPDATE_REPO, _asset_name, _ver_tuple

router = APIRouter()
_install_lock = asyncio.Lock()
_exit_plan = None
_installing = False
_DEFAULTS = dict(
    check=True,
    autoDownload=False,
    onExit=False,
    restore=True,
    retry=True,
    rollback=True,
    hours=24,
    skip="",
    manual="",
    remind=0,
)


def reset_runtime():
    global _exit_plan, _installing
    _exit_plan = None
    _installing = False


def read_json(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def preferences():
    data = read_json(config_dir() / "updates.json")
    return {k: data[k] if type(data.get(k)) is type(v) else v for k, v in _DEFAULTS.items()}


@router.post("/api/update/preferences")
def save_preferences(body: dict):
    prefs = preferences()
    for key, default in _DEFAULTS.items():
        if type(body.get(key)) is type(default):
            prefs[key] = body[key]
    if prefs["hours"] not in (6, 12, 24, 72, 168):
        raise HTTPException(400, "检查间隔无效")
    packages.write_json(config_dir() / "updates.json", prefs)
    return prefs


def _apply_block():
    if not getattr(sys, "frozen", False):
        return "源码/开发模式不支持自动安装，请用 pip 升级或到发布页重新下载"
    arch = platform.machine().lower()
    if (sys.platform == "darwin" and arch not in ("arm64", "aarch64")) or (
        sys.platform != "darwin" and arch not in ("x86_64", "amd64")
    ):
        return "没有匹配当前处理器的安装包，请从源码运行"
    return updater.preflight(install_target()[0])


def _summary(data):
    result = dict(data, apply_block=_apply_block())
    result["platform"] = _asset_name().split(".", 1)[0].removeprefix("pdfread-")
    envelope = result.pop("manifest", None)
    if envelope:
        asset = manifest.verify(envelope, data["latest"], _asset_name())
        result.update(size=asset["size"], history=envelope["payload"].get("history", []))
    return result


def local_release():
    receipt = packages.cached()
    if not receipt:
        return None
    version, path, envelope = receipt
    return _summary(
        dict(
            current=__version__,
            latest=version,
            newer=True,
            ready=True,
            asset_url=packages.asset_url(version, path.name),
            asset_name=path.name,
            page_url=f"https://github.com/{_UPDATE_REPO}/releases/tag/v{version}",
            manifest=envelope,
        )
    )


def _consume_update_result():
    path = cache_dir() / "update" / "pending.json"
    data = read_json(path)
    if not data or (_installing and data.get("pid") == os.getpid()):
        return None
    path.unlink(missing_ok=True)
    want = str(data.get("version", ""))
    return dict(
        ok=bool(want) and _ver_tuple(__version__) >= _ver_tuple(want),
        version=want,
        log=str(data.get("log", "")),
    )


@router.post("/api/update/startup")
async def startup():
    """A local receipt must not depend on GitHub or auto-check preferences."""
    result = None
    session = None
    if getattr(sys, "frozen", False):
        supervised = bool(os.environ.get("PDFREAD_STARTUP_TOKEN"))
        updater.signal_ready()
        result = _consume_update_result()
        if not _installing and not supervised and not _install_lock.locked():
            await asyncio.to_thread(updater.cleanup, cache_dir() / "update")
        if not _installing:
            session = read_json(cache_dir() / "update" / "session.json") or None
    recent = read_json(cache_dir() / "update" / "last.json")
    if recent.get("current") != __version__:
        recent = {}
    available = recent.get("available")
    if available:
        available["ready"] = False
        available["apply_block"] = _apply_block()
    return dict(
        current=__version__,
        prefs=preferences(),
        result=result,
        session=session,
        last=recent.get("ts", 0),
        available=local_release() or available,
        armed=bool(_exit_plan),
    )


@router.post("/api/update/restored")
def restored(body: dict | None = None):
    if not _installing:
        path = cache_dir() / "update" / "session.json"
        missing = (body or {}).get("missing", [])
        state = read_json(path)
        remaining = [row for row in state.get("tabs", []) if row.get("lib") in missing]
        if remaining:
            packages.write_json(path, {**state, "tabs": remaining})
        else:
            path.unlink(missing_ok=True)
    return {"ok": True}


@router.get("/api/update/check")
async def update_check(force: bool = False):
    from ..server import _latest_release

    data = _summary(await _latest_release(force))
    if data.get("error"):
        return data
    ready = local_release()
    if ready and ready["latest"] == data.get("latest"):
        data = ready
    packages.write_json(
        cache_dir() / "update" / "last.json",
        dict(current=__version__, ts=int(time.time()), available=data if data.get("newer") else None),
    )
    return data


@router.post("/api/update/download")
async def update_download(task: str = "", version: str = ""):
    from ..server import _latest_release

    if _installing or _exit_plan or _install_lock.locked():
        raise HTTPException(409, "已安排安装，取消后再下载其他版本")
    data = await _latest_release()
    if version and version != data.get("latest"):
        raise HTTPException(409, "版本已变化，请重新检查更新")
    if installing() or _exit_plan or packages.LOCK.locked():
        raise HTTPException(409, "已有更新任务，请稍候")
    dest = await packages.download(data, task, preferences()["retry"])
    return dict(path=str(dest), name=dest.name, size=dest.stat().st_size, version=data["latest"])


@router.post("/api/update/pause")
async def pause(task: str):
    return {"paused": packages.pause(task)}


def _validate_session(body):
    session = body.get("session")
    if session is not None and (
        not isinstance(session, dict)
        or not isinstance(session.get("tabs"), list)
        or any(
            not isinstance(row, dict) or type(row.get("lib")) is not int or row["lib"] <= 0
            for row in session["tabs"]
        )
        or len(session["tabs"]) > 32
        or len(json.dumps(session, ensure_ascii=False).encode()) > 4 * 1024 * 1024
    ):
        raise HTTPException(400, "阅读现场过大或格式异常，请保存草稿后重试")
    return session


@router.post("/api/update/exit")
async def arm_exit(body: dict):
    global _exit_plan
    if installing() or packages.LOCK.locked():
        raise HTTPException(409, "已有更新任务，请稍候")
    version = body.get("version")
    if version:
        if _apply_block() or not packages.cached(version):
            raise HTTPException(400, "尚无可安装的更新")
        _exit_plan = dict(
            version=version, session=_validate_session(body), busy=body.get("busy", False)
        )
    else:
        _exit_plan = None
    return {"armed": bool(_exit_plan)}


@router.post("/api/update/session")
async def exit_snapshot(body: dict):
    if _exit_plan and not _installing and _exit_plan["version"] == body.get("version"):
        _exit_plan.update(session=_validate_session(body), busy=body.get("busy", False))
    return {"ok": True}


def installing():
    return _installing or _install_lock.locked()


def armed():
    return bool(_exit_plan) and not _installing


def _launch(pkg, version, session, restart):
    target = install_target()[0]
    folder = cache_dir() / "update"
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "update.log"
    # Reserve room for extraction and a separate copy in the installation tree.
    size = pkg.stat().st_size
    packages.space(folder, size * 3)
    packages.space(target, size * 2)
    prefs = preferences()
    exe, plan = updater.prepare(pkg, target, os.getpid(), version, folder)
    if plan.is_file():
        data = json.loads(plan.read_bytes())
        data.update(restart=restart, rollback=prefs["rollback"])
        packages.write_json(plan, data)
    marker = folder / "pending.json"
    state = folder / "session.json"
    if session and prefs["restore"]:
        packages.write_json(state, session)
    else:
        state.unlink(missing_ok=True)
    try:
        packages.write_json(
            marker, dict(version=version, log=str(log), pid=os.getpid(), ts=time.time())
        )
        updater.spawn(exe, plan)
    except Exception:
        marker.unlink(missing_ok=True)
        state.unlink(missing_ok=True)
        raise HTTPException(500, "启动安装器失败，原应用仍在运行，请查看更新日志") from None
    return dict(ok=True, version=version, log=str(log), install_dir=str(target))


def on_browser_exit():
    """The fallback browser has closed. Never install during active work."""
    global _installing
    if not armed() or installing() or _exit_plan["busy"] or _apply_block():
        return
    _installing = True
    try:
        version = _exit_plan["version"]
        receipt = packages.cached(version, check=True)
        if receipt:
            _launch(receipt[1], version, _exit_plan["session"], False)
    except Exception as exc:
        log = cache_dir() / "update" / "update.log"
        log.parent.mkdir(exist_ok=True)
        with log.open("a", encoding="utf8") as f:
            f.write(f"Installation deferred: {exc}\n")


@router.post("/api/update/apply")
async def update_apply(body: dict | None = None):
    global _installing
    from ..server import _latest_release, _schedule_exit

    block = _apply_block()
    if block:
        raise HTTPException(400, block)
    if _install_lock.locked() or _installing or packages.LOCK.locked():
        raise HTTPException(409, "已有更新任务，请稍候")
    body = body or {}
    if body.get("busy"):
        raise HTTPException(409, "请等待任务结束并保存笔记")
    version = body.get("version")
    session = _validate_session(body)
    async with _install_lock:
        receipt = await asyncio.to_thread(packages.cached, version, check=True)
        if receipt:
            version, pkg, _ = receipt
        elif version:
            raise HTTPException(409, "安装包校验失败或已过期，请重新下载")
        else:
            data = await _latest_release()
            pkg = await packages.download(data)
            version = data["latest"]
        _installing = True
        try:
            result = await asyncio.to_thread(_launch, pkg, version, session, body.get("restart", True))
        except HTTPException:
            _installing = False
            raise
        except Exception as exc:
            _installing = False
            raise HTTPException(500, f"准备安装失败，请检查空间和目录权限：{exc}") from None
        _schedule_exit()
        return result


@router.get("/api/update/history")
def history():
    for path in (
        Path(__file__).resolve().parents[1] / "CHANGELOG.md",
        Path(__file__).resolve().parents[3] / "CHANGELOG.md",
    ):
        if path.is_file():
            sections = re.findall(
                r"(?ms)^## (\d+\.\d+\.\d+)\s*\n(.*?)(?=^## |\Z)", path.read_text("utf8")
            )
            return [{"version": v, "notes": s.strip()} for v, s in sections[:12]]
    return []


@router.get("/api/update/diagnostics")
def diagnostics():
    root = cache_dir()
    log = root / "update" / "update.log"
    recent = read_json(root / "update" / "last.json")
    target = install_target()[0] if getattr(sys, "frozen", False) else None
    return dict(
        version=__version__,
        platform=f"{platform.system()} · {platform.machine()}",
        target=str(target or "源码运行"),
        block=_apply_block(),
        last=recent.get("ts", 0),
        free=shutil.disk_usage(root).free,
        downloads=str(root / "downloads"),
        log=str(log),
        log_tail=log.read_text("utf8", errors="replace")[-3000:] if log.is_file() else "",
    )


@router.post("/api/update/folder")
def open_folder():
    directory = cache_dir() / "downloads"
    directory.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(directory))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(directory)])
    except OSError:
        raise HTTPException(400, f"请手动打开 {directory}") from None
    return {"ok": True}
