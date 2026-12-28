"""PDF 双栏对照阅读器 —— 后端服务。

安全说明:
- 服务默认只绑定 127.0.0.1, 不对外暴露。
- API Key 从环境变量或本地设置读取，不返回给前端。
- 文件访问限定在白名单目录内, 防止路径穿越。
- 上传限制扩展名与大小。
"""

from __future__ import annotations

import asyncio
import hashlib
import multiprocessing
import os
import sys as sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
)
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .api import library, qa, study, translation, updates
from .api.qa import HIST_BUDGET as HIST_BUDGET
from .api.qa import HIST_MAX_MSGS as HIST_MAX_MSGS
from .api.qa import HIST_MSG_CHARS as HIST_MSG_CHARS

# Keep the existing Python entry points for callers that import them directly.
from .api.qa import QA_BUDGET as QA_BUDGET
from .api.qa import _clean_history as _clean_history
from .api.qa import _fulltext as _fulltext
from .api.qa import agent_stream as agent_stream
from .api.qa import ask_doc as ask_doc
from .api.qa import ask_stream as ask_stream
from .api.translation import translate_stream as translate_stream
from .library import Library
from .paths import cache_dir, config_dir, static_dir, uploads_dir
from .pdfworker import (
    inspect_pdf,
    page_links,
    page_words,
    render_page,
    render_page_svg,
    render_thumb,
)
from .runtime import STATE, _document, _library
from .settings import ConfigError, get_parse
from .translate import (
    PROVIDERS,
    Cache,
    TransConfig,
)
from .translate import Translator as Translator

MAX_UPLOAD = 200 * 1024 * 1024  # 200 MB

_pool = None


def _executor():
    global _pool
    if _pool is None:
        from ._macos import hide_dock_icon

        _pool = ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=hide_dock_icon,
        )
    return _pool


def _close_pool() -> None:
    """关闭进程池并确保 worker 退出。

    shutdown(wait=True) 会等正在执行的任务结束; worker 卡住时
    (大文件解析 / PyMuPDF 在 C 层阻塞) 会无限等待, 退出后进程残留。
    注意: shutdown() 会把 _processes 置 None, 必须先抓进程列表,
    再 shutdown, 最后 terminate, 顺序不能反。
    """
    global _pool
    pool, _pool = _pool, None
    if pool is None:
        return
    procs = list((getattr(pool, "_processes", None) or {}).values())
    pool.shutdown(wait=False, cancel_futures=True)
    for proc in procs:
        try:
            if proc.is_alive():
                proc.terminate()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app):
    yield
    await asyncio.to_thread(_close_pool)
    if STATE["cache"] is not None:
        STATE["cache"].close()
        STATE["cache"] = None
    if STATE["library"] is not None:
        STATE["library"].close()
        STATE["library"] = None


app = FastAPI(title="PDF Bilingual Reader", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])


@app.middleware("http")
async def local_requests(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}"
    ):
        return JSONResponse({"detail": "仅允许同源访问"}, status_code=403)
    return await call_next(request)

# ---------- 工具 ----------

def _roots() -> list[Path]:
    return STATE["roots"] or []


def _within_roots(p: Path) -> bool:
    for r in _roots():
        try:
            p.relative_to(r)
            return True
        except ValueError:
            continue
    return False


def _safe_resolve(raw: str) -> Path:
    """校验路径在白名单目录内, 防止路径穿越读取任意文件。"""
    p = Path(raw).expanduser().resolve()
    if not _within_roots(p):
        raise HTTPException(403, "该路径不在允许访问的目录内")
    if not p.is_file() or p.suffix.lower() not in (".pdf", ".epub", ".txt"):
        raise HTTPException(404, "PDF / EPUB 文件不存在")
    return p


def _cleanup_upload(path: Path) -> None:
    """尽力清理上传文件，不让 Windows 上子进程的短暂文件锁掩盖原始错误。"""
    for attempt in range(8):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == 7:
                return
            time.sleep(0.05 * (attempt + 1))


def file_sha256(path: Path) -> str:
    """文件内容哈希, 用于导入查重。

    分块读取, 200MB 的上传也只占 1MB 内存。失败(文件被占用/权限)时返回空串,
    调用方按"无法判重"处理, 绝不因此挡住正常打开。
    """
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while chunk := fh.read(1 << 20):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _duplicate_of(path: Path, sha: str) -> dict | None:
    """文库里是否已有同内容但不同路径的文档。

    同路径视为"再次打开同一个文件", 不是重复导入, 不打扰用户。
    """
    if not sha or STATE["library"] is None:
        return None
    try:
        return STATE["library"].find_by_hash(sha, exclude_path=str(path))
    except Exception:
        return None


def _check_capacity() -> None:
    if len(STATE["docs"]) >= 32:
        raise HTTPException(409, "已打开 32 篇文档，请先关闭一个标签再打开新文档")


def _register(path: Path, data: dict, name: str | None = None,
              sha: str = "") -> dict:
    # 同一路径重复打开时复用原 id: 前端标签保持稳定, 不产生重复标签
    doc_id = None
    for old_id, old in list(STATE["docs"].items()):
        if old["path"] == path:
            doc_id = old_id
            STATE["docs"].pop(old_id)
            break
    if doc_id is None:
        _check_capacity()
    current = {**data, "path": path, "name": name or path.name,
               "id": doc_id or uuid4().hex}
    try:
        if STATE["library"] is not None:
            current["lib"] = STATE["library"].upsert_document(
                str(path), current["name"], data.get("title") or "",
                pages=len(data["pages"]), sha256=sha)
            current["progress"] = STATE["library"].get_progress(current["lib"])
            # 显示标题与 PDF 元数据标题分开存: 用户重命名过就用他起的名字,
            # 清空重命名时才能回退到元数据标题
            current["meta_title"] = data.get("title") or ""
            override = STATE["library"].title_override(current["lib"])
            if override:
                current["title"] = override
    except Exception:
        pass  # 文库登记失败不影响阅读
    STATE["docs"][current["id"]] = current
    STATE.update(pdf=path, doc=current, pages=data["pages"], sizes=data["sizes"])
    try:
        from .settings import add_history
        add_history(str(path), current["name"])
    except Exception:
        pass
    return current


def _inspect_fn(path: Path):
    """按格式选择解析函数(在 PDF 进程池中执行, 崩溃隔离一致)。"""
    suffix = path.suffix.lower()
    if suffix == ".epub":
        from .epub import inspect_epub
        return inspect_epub, True, {}
    if suffix == ".txt":
        from .txt import inspect_txt
        return inspect_txt, True, {}
    return inspect_pdf, True, get_parse()


def _load(path: Path, skip_references: bool = True) -> None:
    fn, _, opts = _inspect_fn(path)
    if path.suffix.lower() != ".pdf":   # EPUB/TXT 无解析选项
        data = _executor().submit(fn, str(path)).result()
    else:
        data = _executor().submit(fn, str(path), skip_references, opts).result()
    _register(path, data)


async def _restart_executor() -> None:
    """解析/渲染失败后重建进程池。

    PyMuPDF 打开失败时可能在 C 层残留文件句柄(Python 的 with 管不到,
    已实测确认): Linux 无感, Windows 上文件被锁住导致清理失败。
    让句柄随 worker 进程一起退出是最可靠的释放方式。
    """
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        await asyncio.to_thread(pool.shutdown, True, cancel_futures=True)


async def _inspect(path: Path, skip_references: bool) -> dict:
    fn, _, opts = _inspect_fn(path)
    args = (str(path),) if path.suffix.lower() != ".pdf" else (str(path), skip_references and not STATE.get("include_refs"), opts)
    try:
        return await asyncio.get_running_loop().run_in_executor(_executor(), fn, *args)
    except Exception:
        await _restart_executor()
        raise HTTPException(400, "文件无法解析，请确认文件完整、未加密且包含内容") from None


@app.exception_handler(ConfigError)
async def _config_error(request, exc: ConfigError) -> JSONResponse:
    """配置文件损坏时给出可操作提示, 而不是 500 traceback。

    此时所有写配置的操作都会被拒绝 —— 这是有意的: 基于空配置回写会把
    密钥与历史整个覆盖掉(见 settings.ConfigError)。
    """
    return JSONResponse(
        {"detail": f"{exc}。请检查或删除配置文件后重试："
                   f"{config_dir() / 'config.json'}"},
        status_code=500)


# ---------- 路由 ----------

@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((static_dir() / "index.html").read_text("utf-8"))


@app.get("/static/{name:path}")
def static_files(name: str) -> FileResponse:
    """前端静态资源(css/js)。解析后必须仍在 static 目录内, 防路径穿越。"""
    base = static_dir().resolve()
    p = (base / name).resolve()
    if not p.is_file() or (p != base and base not in p.parents):
        raise HTTPException(404, "资源不存在")
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


@app.get("/icon.png")
def app_icon() -> FileResponse:
    """应用图标(网页 favicon / 浏览器应用模式任务栏图标)。"""
    from .paths import asset_png
    p = asset_png()
    if not p:
        raise HTTPException(404, "图标不存在")
    return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/docs")
def list_docs() -> dict:
    """列出当前打开的所有文档, 供前端恢复标签栏。"""
    return {
        "active": STATE["doc"]["id"] if STATE["doc"] else "",
        "docs": [
            {"id": d["id"], "name": d["name"], "title": d.get("title") or "",
             "pages": len(d["pages"])}
            for d in STATE["docs"].values()
        ],
    }


@app.post("/api/docs/close")
async def close_doc(payload: dict) -> dict:
    """关闭一个文档标签; 若关闭的是当前文档则切到最近一个。"""
    doc_id = str(payload.get("id", ""))
    existed = STATE["docs"].pop(doc_id, None) is not None
    if STATE["doc"] and STATE["doc"]["id"] == doc_id:
        STATE.update(pdf=None, doc=None, pages=[], sizes=[])
        if STATE["docs"]:
            d = STATE["docs"][next(reversed(STATE["docs"]))]
            STATE.update(pdf=d["path"], doc=d, pages=d["pages"], sizes=d["sizes"])
    return {"ok": True, "existed": existed, **list_docs()}


@app.get("/api/info")
async def get_info(doc: str = "") -> dict:
    return info(doc)


def info(doc: str = "") -> dict:
    model, ready, warn = "", False, ""
    cfg: TransConfig | None = STATE["cfg"]
    if cfg is not None:
        try:
            _, model, _ = cfg.resolve()
            ready = True
        except Exception as e:
            warn = str(e)
            model = PROVIDERS.get(cfg.provider, {}).get("model", "")

    base = {
        "provider": cfg.provider if cfg else "",
        "model": model,
        "ready": ready,
        "warn": warn,
        "providers": sorted(PROVIDERS),
        "roots": [str(r) for r in _roots()],
    }

    if not doc and STATE["doc"] is None:
        return {"loaded": False, **base}

    current = _document(doc)
    return {
        "loaded": True,
        "name": current["name"],
        "path": str(current["path"]),
        "pages": len(current["pages"]),
        "chars": sum(len(p.text) for pg in current["pages"] for p in pg),
        "paras": sum(len(pg) for pg in current["pages"]),
        "sizes": current["sizes"],
        "ver": current["id"],
        "doc": current["id"],
        "title": current["title"],
        "lib": current.get("lib"),
        "progress": _library().get_progress(current["lib"]) if current.get("lib") else 0,
        "toc": current.get("toc") or [],
        "paper_mode": bool(current.get("paper_mode")),
        "fmt": current.get("fmt", "pdf"),
        **base,
    }


@app.post("/api/roots")
async def add_root(payload: dict) -> dict:
    """把用户指定的目录加入可访问白名单(用户主动授权)。"""
    raw = str(payload.get("path", "")).strip()
    if not raw:
        raise HTTPException(400, "路径为空")
    p = Path(raw).expanduser().resolve()
    if not p.is_dir():
        raise HTTPException(404, f"目录不存在: {p}")
    if not _within_roots(p):
        STATE["roots"].append(p)
    return {"roots": [str(r) for r in _roots()], "dir": str(p)}


@app.get("/api/browse")
def browse(dir: str = "") -> dict:
    """列出白名单目录内的 PDF 与子目录, 供界面内选择文件。"""
    roots = _roots()
    if not dir:
        if len(roots) == 1:
            target = roots[0]
        else:
            return {
                "cwd": "",
                "parent": None,
                "dirs": [{"name": str(r), "path": str(r)} for r in roots],
                "files": [],
            }
    else:
        target = Path(dir).expanduser().resolve()
        if not _within_roots(target) or not target.is_dir():
            raise HTTPException(403, "该目录不在允许访问的范围内")

    dirs, files = [], []
    try:
        for e in sorted(target.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith(".") or not _within_roots(e.resolve()):
                continue
            if e.is_dir():
                dirs.append({"name": e.name, "path": str(e)})
            elif e.suffix.lower() in (".pdf", ".epub", ".txt"):
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
                files.append({"name": e.name, "path": str(e), "size": size})
    except PermissionError:
        raise HTTPException(403, "无权限读取该目录")

    parent = str(target.parent) if _within_roots(target.parent) else None
    return {"cwd": str(target), "parent": parent, "dirs": dirs, "files": files}


@app.get("/api/history")
async def get_history_api() -> list[dict]:
    from .settings import get_history
    return [{"path": item.get("path", ""), "name": item.get("name", ""),
             "exists": Path(str(item.get("path", ""))).is_file()}
            for item in get_history() if isinstance(item, dict)]


@app.post("/api/history/remove")
async def remove_history_api(payload: dict) -> dict:
    from .settings import remove_history
    remove_history(str(payload.get("path", "")))
    return {"ok": True}


# ---------- 文库(文件夹 / 标签 / 高亮) ----------

@app.get("/api/words/{num}")
async def words(num: int, doc: str = "") -> dict:
    """一页的词坐标, 供划线吸附(仅 PDF)。"""
    current = _document(doc)
    if current.get("fmt", "pdf") != "pdf":
        raise HTTPException(400, "该格式暂不支持划线")
    if not (1 <= num <= len(current["pages"])):
        raise HTTPException(404, "页码超出范围")
    try:
        result = await asyncio.get_running_loop().run_in_executor(
            _executor(), page_words, str(current["path"]), num,
            current["stamp"])
    except Exception:
        await _restart_executor()
        raise HTTPException(409, "PDF 已变更或无法读取，请重新打开") from None
    return {"page": num, "words": result}


@app.get("/api/links/{num}")
async def links(num: int, doc: str = "") -> dict:
    """一页内的文内跳转链接(引用/交叉引用), 供左栏点击跳转(仅 PDF)。"""
    current = _document(doc)
    if current.get("fmt", "pdf") != "pdf":
        raise HTTPException(400, "该格式没有页面链接")
    if not (1 <= num <= len(current["pages"])):
        raise HTTPException(404, "页码超出范围")
    try:
        result = await asyncio.get_running_loop().run_in_executor(
            _executor(), page_links, str(current["path"]), num,
            current["stamp"])
    except Exception:
        await _restart_executor()
        raise HTTPException(409, "PDF 已变更或无法读取，请重新打开") from None
    return {"page": num, "links": result}


def _dup_payload(dup: dict, sha: str) -> dict:
    """查重命中时返回给前端的信息(不含真实路径以外的敏感内容)。"""
    return {"duplicate": True, "sha256": sha, "existing": dup}


@app.post("/api/open")
async def open_pdf(path: str = Query(...), skip_references: bool = True,
                   force: bool = False) -> dict:
    """打开本地文件; force=1 表示用户已确认"仍然导入一份", 跳过查重。"""
    target = _safe_resolve(path)
    sha = await asyncio.to_thread(file_sha256, target)
    if not force:
        dup = _duplicate_of(target, sha)
        if dup:
            # 409: 不是错误, 是"需要用户决策"; 此时还没解析, 不浪费算力
            return JSONResponse(_dup_payload(dup, sha), status_code=409)
    data = await _inspect(target, skip_references)
    current = _register(target, data, sha=sha)
    return info(current["id"])


# 打开任务的进度(下载/转换/解析), 供前端轮询
PROGRESS: dict[str, dict] = {}


def _set_progress(task: str, stage: str, done: int = 0, total: int | None = None) -> None:
    if not task:
        return
    if len(PROGRESS) > 200:
        PROGRESS.pop(next(iter(PROGRESS)))
    PROGRESS[task] = {"stage": stage, "done": done, "total": total, "ts": time.time()}


@app.get("/api/progress")
def get_progress(task: str = "") -> dict:
    return PROGRESS.get(task, {"stage": "unknown"})


@app.post("/api/open-url")
async def open_url(payload: dict) -> dict:
    """从 URL 打开 PDF; 网页链接经系统浏览器 headless 转成 PDF。

    所有 URL 先经 urlfetch 的 SSRF 校验(协议/凭证/内网拦截/重定向复验)。
    """
    from .urlfetch import UrlRejected, fetch_document, normalize_url

    _check_capacity()
    raw = payload.get("url", "")
    kind = str(payload.get("kind", "auto"))
    task = str(payload.get("task", ""))
    if not isinstance(raw, str) or not raw.strip():
        raise HTTPException(400, "链接为空")
    if kind not in ("auto", "pdf", "html"):
        raise HTTPException(400, "kind 必须是 auto / pdf / html")

    try:
        url = normalize_url(raw.strip())
        _set_progress(task, "download", 0, None)
        # 下载/转换是阻塞型网络 IO, 放线程里, 不占用 PDF 进程池
        path, name = await asyncio.to_thread(
            fetch_document,
            url,
            uploads_dir(),
            kind,
            200 * 1024 * 1024,
            (lambda stage, done, total: _set_progress(task, stage, done, total))
            if task else None,
        )
    except UrlRejected as exc:
        _set_progress(task, "error")
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        _set_progress(task, "error")
        raise HTTPException(502, str(exc)) from None

    root = uploads_dir().resolve()
    if root not in STATE["roots"]:
        STATE["roots"].append(root)

    sha = await asyncio.to_thread(file_sha256, path)
    if not bool(payload.get("force")):
        dup = _duplicate_of(path, sha)
        if dup:
            _set_progress(task, "done")
            return JSONResponse(_dup_payload(dup, sha), status_code=409)

    _set_progress(task, "parse")
    data = await _inspect(path, True)
    current = _register(path, data, name, sha=sha)
    _set_progress(task, "done")
    return info(current["id"])


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), skip_references: bool = True,
                 force: bool = False) -> dict:
    """上传 PDF/EPUB 并立即打开。存到用户缓存目录, 不污染安装目录。

    上传每次都生成新的 uuid 路径, 是最容易产生重复条目的入口, 因此落盘后
    先按内容哈希查重; 命中且用户未确认时删掉刚落盘的副本再返回 409,
    不留垃圾文件。
    """
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    ext = Path(name).suffix.lower()
    if ext not in (".pdf", ".epub", ".txt"):
        raise HTTPException(400, "仅支持 PDF / EPUB 文件")

    _check_capacity()
    dest_dir = uploads_dir()
    dest = dest_dir / f"{uuid4().hex}{ext}"
    fd, raw = tempfile.mkstemp(prefix="upload-", suffix=".part", dir=dest_dir)
    temporary = Path(raw)

    size = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "文件过大(上限 200 MB)")
                fh.write(chunk)
        temporary.replace(dest)
        sha = await asyncio.to_thread(file_sha256, dest)
        if not force:
            dup = _duplicate_of(dest, sha)
            if dup:
                _cleanup_upload(dest)   # 用户要决策, 先不留下这份副本
                return JSONResponse(_dup_payload(dup, sha), status_code=409)
        try:
            data = await _inspect(dest, skip_references)
            current = _register(dest, data, name, sha=sha)
        except HTTPException:
            _cleanup_upload(dest)
            raise
    finally:
        _cleanup_upload(temporary)
        await file.close()

    root = dest_dir.resolve()
    if root not in STATE["roots"]:
        STATE["roots"].append(root)

    return info(current["id"])


@app.get("/api/settings")
async def get_settings() -> dict:
    """返回可配置项与各服务密钥的"是否已配置"状态(不返回密钥内容)。"""
    from .settings import configured, get_proxy, get_summary_prompt, profile
    from .translate import SUMMARY_PROMPT

    done = configured()
    items = []
    cfg = STATE["cfg"]
    for name in sorted(PROVIDERS):
        env = PROVIDERS[name]["key_env"]
        saved = profile(name)
        items.append({
            "provider": name,
            "model": PROVIDERS[name]["model"],
            "models": PROVIDERS[name].get("models", []),
            "custom_model": cfg.model if cfg and cfg.provider == name else saved.get("model", ""),
            "qa_model": saved.get("qa_model", ""),
            "base_url": cfg.base_url if cfg and cfg.provider == name else saved.get("base_url", ""),
            "key_env": env,
            "needs_key": bool(env),
            "configured": (not env) or bool(done.get(env))
                          or bool(os.environ.get(env, "").strip()),
            "from_env": bool(env and os.environ.get(env, "").strip()),
        })
    cfg: TransConfig | None = STATE["cfg"]
    return {"current": cfg.provider if cfg else "", "items": items,
            "proxy": os.environ.get("PDFREAD_PROXY", "").strip() or get_proxy(),
            "proxy_from_env": bool(os.environ.get("PDFREAD_PROXY", "").strip()),
            "summary_prompt": get_summary_prompt(),
            "summary_prompt_default": SUMMARY_PROMPT}


@app.post("/api/settings")
async def set_settings(payload: dict, doc: str = "") -> dict:
    """保存密钥 / 切换服务。密钥写入用户配置文件(权限 0600)。"""
    from .settings import profile, set_proxy, update_translation
    old = STATE["cfg"] or TransConfig()
    provider = str(payload.get("provider", old.provider)).strip()
    if provider not in PROVIDERS:
        raise HTTPException(400, "未知翻译服务")
    proxy = payload.get("proxy")
    if proxy is not None:
        if not isinstance(proxy, str):
            raise HTTPException(400, "设置值必须为字符串")
        proxy = proxy.strip()
        if proxy:
            p = urlsplit(proxy)
            if p.scheme not in ("http", "https") or not p.hostname \
                    or p.username or p.password:
                raise HTTPException(400, "代理地址格式应为 http://主机:端口，不含账号密码")
            try:
                port = p.port
            except ValueError:
                raise HTTPException(400, "代理端口无效") from None
            if port is not None and not (1 <= port <= 65535):
                raise HTTPException(400, "代理端口无效")
    saved = profile(provider)
    model = payload.get("model", old.model if provider == old.provider else saved.get("model", ""))
    base_url = payload.get("base_url", old.base_url if provider == old.provider else saved.get("base_url", ""))
    qa_model = payload.get("qa_model")
    key = payload.get("key")
    if not isinstance(model, str) or not isinstance(base_url, str) or (key is not None and not isinstance(key, str)) \
            or (qa_model is not None and not isinstance(qa_model, str)):
        raise HTTPException(400, "设置值必须为字符串")
    if key is not None and not PROVIDERS[provider]["key_env"]:
        raise HTTPException(400, "该服务无需密钥")
    summary_prompt = payload.get("summary_prompt")
    if summary_prompt is not None and not isinstance(summary_prompt, str):
        raise HTTPException(400, "设置值必须为字符串")
    try:
        cfg = replace(old, provider=provider, model=model.strip(), base_url=base_url.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if doc:
        _document(doc)
    # 落盘统一放在全部校验之后: 否则 base_url 非法时 proxy/提示词已经写进去了,
    # 接口却返回 400, 用户看到的是"保存失败"但设置已部分生效
    if proxy is not None:
        set_proxy(proxy)
    if summary_prompt is not None:
        from .settings import set_summary_prompt
        set_summary_prompt(summary_prompt)   # 空串 = 恢复默认
    update_translation(provider, cfg.model, cfg.base_url, key.strip() if key is not None else None,
                       qa_model.strip() if qa_model is not None else None)
    STATE["cfg"] = cfg
    return info(doc)


@app.get("/api/parse-settings")
async def get_parse_settings(doc: str = "") -> dict:
    current = _document(doc) if doc else STATE["doc"]
    from .settings import PARSE_DEFAULTS
    return {"options": get_parse(), "defaults": PARSE_DEFAULTS,
            "applied_paper_mode": bool(current and current.get("paper_mode"))}


@app.post("/api/parse-settings")
async def set_parse_settings(payload: dict, doc: str = "") -> dict:
    from .settings import set_parse
    before, options = get_parse(), set_parse(payload or {})
    structural = {"paper_mode", "skip_refs", "skip_ack", "skip_appendix", "skip_tables", "mask_math", "fold_formula"}
    current = _document(doc) if doc else STATE["doc"]
    reloaded = False
    if current and any(before.get(k) != options.get(k) for k in structural):
        data = await _inspect(current["path"], options.get("skip_refs", True))
        current = _register(current["path"], data, current["name"])
        reloaded = True
    return {"options": options, "applied_paper_mode": bool(current and current.get("paper_mode")),
            "reloaded": reloaded, "info": info(current["id"]) if current else info()}


@app.get("/api/chapter/{num}")
async def chapter_html(num: int, doc: str = "") -> HTMLResponse:
    """净化后的章节 HTML(EPUB/TXT), 供左栏渲染(替代 PDF 页面图)。"""
    current = _document(doc)
    htmls = current.get("html")
    if htmls is None:
        raise HTTPException(400, "该文档没有章节内容")
    if not (1 <= num <= len(htmls)):
        raise HTTPException(404, "章节超出范围")
    return HTMLResponse(htmls[num - 1],
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/epub-res/{num}")
async def epub_resource(num: int, path: str = Query(...), doc: str = "") -> Response:
    """EPUB 包内图片资源。路径限定在包内, 防穿越。"""
    current = _document(doc)
    if current.get("fmt") != "epub":
        raise HTTPException(400, "该文档不是 EPUB")
    if not (1 <= num <= len(current["pages"])):
        raise HTTPException(404, "章节超出范围")
    from .epub import read_resource
    try:
        data, mime = read_resource(str(current["path"]), path)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    headers = {"Cache-Control": "private, max-age=3600"}
    if mime == "image/svg+xml":
        # SVG 以主动文档打开可执行脚本; sandbox 头禁止脚本与同源访问
        headers["Content-Security-Policy"] = "sandbox"
    return Response(data, media_type=mime, headers=headers)


@app.get("/api/page/{num}.svg")
async def page_svg(num: int, doc: str = "") -> Response:
    """矢量页面(默认渲染方式): 文字转路径, 缩放不失真, 无需 DPI 计算。"""
    current = _document(doc)
    if current.get("fmt", "pdf") != "pdf":
        raise HTTPException(400, "该格式无页面图，请使用章节接口")
    if not (1 <= num <= len(current["pages"])):
        raise HTTPException(404, "页码超出范围")
    try:
        svg = await asyncio.get_running_loop().run_in_executor(
            _executor(), render_page_svg, str(current["path"]), num,
            current["stamp"])
    except Exception:
        await _restart_executor()
        raise HTTPException(409, "PDF 已变更或无法渲染，请重新打开") from None
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "private, max-age=3600" if doc else "no-store"},
    )


@app.get("/api/page/{num}.png")
async def page_png(num: int, dpi: int = 110, doc: str = "") -> Response:
    current = _document(doc)
    if current.get("fmt", "pdf") != "pdf":
        raise HTTPException(400, "该格式无页面图片，请使用章节接口")
    if not (1 <= num <= len(current["pages"])):
        raise HTTPException(404, "页码超出范围")
    dpi = max(60, min(dpi, 450))
    try:
        png = await asyncio.get_running_loop().run_in_executor(
            _executor(), render_page, str(current["path"]), num, dpi, current["stamp"])
    except Exception:
        await _restart_executor()
        raise HTTPException(409, "PDF 已变更或无法渲染，请重新打开") from None
    return Response(
        png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600" if doc else "no-store"},
    )


@app.get("/api/thumb/{lib_id}.png")
async def library_thumb(lib_id: int) -> Response:
    """文库封面缩略图(首页)。

    只接受文库里的文档 —— 那些路径是用户主动导入的, 视为已授权;
    仍校验扩展名与文件存在, 防数据库被篡改后读到任意文件。
    结果按 (文库 id, mtime, size) 落盘缓存: 文件没变就直接回缓存,
    不必每次滚动都唤醒进程池重渲染。
    """
    entry = _library().document_path(lib_id)
    if entry is None:
        raise HTTPException(404, "文档不在文库中")
    p = Path(entry[0]).expanduser().resolve()
    # EPUB/TXT 没有可渲染的版面, 前端会退回图标占位
    if p.suffix.lower() != ".pdf" or not p.is_file():
        raise HTTPException(404, "无可用缩略图")
    try:
        st = p.stat()
    except OSError:
        raise HTTPException(404, "无可用缩略图") from None

    cache = cache_dir() / "thumbs"
    cache.mkdir(parents=True, exist_ok=True)
    key = f"{lib_id}-{st.st_mtime_ns}-{st.st_size}.png"
    hit = cache / key
    if hit.is_file():
        return FileResponse(hit, media_type="image/png",
                            headers={"Cache-Control": "private, max-age=86400"})

    try:
        png = await asyncio.get_running_loop().run_in_executor(
            _executor(), render_thumb, str(p), 240)
    except Exception:
        await _restart_executor()
        raise HTTPException(404, "无法生成缩略图") from None

    try:
        # 先写临时文件再 replace: 并发请求同一文档时不会读到半截图片
        tmp = cache / f".{key}.part"
        tmp.write_bytes(png)
        tmp.replace(hit)
        _trim_thumbs(cache)
    except OSError:
        pass   # 缓存写失败不影响这次返回
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


def _trim_thumbs(cache: Path, keep: int = 400) -> None:
    """限制缩略图缓存数量, 顺带清掉同一文档的旧版本。"""
    try:
        files = sorted(cache.glob("*.png"), key=lambda f: f.stat().st_mtime)
    except OSError:
        return
    for f in files[:-keep]:
        try:
            f.unlink()
        except OSError:
            pass


@app.get("/api/text/{num}")
async def page_text(num: int, doc: str = "") -> dict:
    pages = _document(doc)["pages"]
    if not (1 <= num <= len(pages)):
        raise HTTPException(404, "页码超出范围")
    return {"page": num, "paras": [p.to_dict() for p in pages[num - 1]]}


@app.get("/api/raw")
async def raw_pdf(doc: str = "") -> FileResponse:
    current = _document(doc)
    mime = {"epub": "application/epub+zip", "txt": "text/plain"}.get(
        current.get("fmt"), "application/pdf")
    return FileResponse(current["path"], media_type=mime,
                        headers={"Cache-Control": "no-store"})


# ---------- 版本更新 ----------
from .release import _UPDATE_REPO as _UPDATE_REPO
from .release import _UPDATE_TTL, fetch_latest
from .release import _pick_asset as _pick_asset
from .release import _update_client as _update_client
from .release import _update_proxy as _update_proxy
from .release import _ver_tuple as _ver_tuple

_update_cache: dict = {"ts": 0.0, "data": None}


async def _latest_release(force: bool = False) -> dict:
    """成功检查缓存一天；网络错误不覆盖上次成功的记录。

    缓存留在本模块而不是 release.py: 它是运行时状态, 和路由放在一起,
    测试也能通过 patch server._update_cache 直接控制。
    """
    if not force and _update_cache["data"] and \
            time.time() - _update_cache["ts"] < _UPDATE_TTL:
        return _update_cache["data"]
    data = await fetch_latest()
    if not data.get("error"):
        _update_cache.update(ts=time.time(), data=data)
    return data


# ---------- 页面心跳 / 关页退出看门狗 ----------
# 桌面版回退到浏览器模式时, 用户关掉页面后服务没有退出通道, 进程会残留。
# 页面每 5s 发一次心跳; pagehide(关页/刷新)时启动 8s 退出倒计时,
# 期间任何页面(含刷新后的新页面、其他标签页)心跳到达则取消。

_HEARTBEAT = {"last": 0.0, "kill_at": 0.0, "enabled": False}


@app.post("/api/heartbeat")
def heartbeat() -> dict:
    _HEARTBEAT["last"] = time.time()
    _HEARTBEAT["kill_at"] = 0.0    # 有心跳则取消关页倒计时
    return {"ok": True}


@app.post("/api/pagehide")
def pagehide() -> dict:
    if _HEARTBEAT["enabled"]:
        _HEARTBEAT["kill_at"] = time.time() + 8
    return {"ok": True}


def enable_page_watchdog() -> None:
    """开启关页看门狗(仅桌面版浏览器回退模式调用)。

    两道保险: pagehide 显式倒计时; 以及心跳消失兜底(浏览器被强杀/
    崩溃时 beacon 可能没送出)。后台标签节流(约 1 次/分钟)不会误伤。
    """
    if _HEARTBEAT["enabled"]:
        return
    _HEARTBEAT["enabled"] = True

    def loop() -> None:
        while True:
            time.sleep(2)
            now = time.time()
            kill_at = _HEARTBEAT["kill_at"]
            gone = _HEARTBEAT["last"] and now - _HEARTBEAT["last"] > 180
            if (kill_at and now >= kill_at) or gone:
                if not gone:
                    updates.on_browser_exit()
                _close_pool()
                os._exit(0)

    threading.Thread(target=loop, daemon=True).start()


_exit_task = None


def _schedule_exit(delay: float = 0.4) -> None:
    """先让当前响应发出, 再强制回收进程池(worker 卡住也不能拖住退出)并退出。

    os._exit 放在 finally, 任何清理异常都不能阻止退出。
    """
    global _exit_task

    async def stop() -> None:
        try:
            await asyncio.sleep(delay)
            _close_pool()
        finally:
            os._exit(0)

    _exit_task = asyncio.get_running_loop().create_task(stop())   # 持有引用防被回收


@app.post("/api/shutdown")
async def shutdown() -> dict:
    """退出应用。"""
    _schedule_exit()
    return {"ok": True, "message": "服务即将退出"}


# ---------- 初始化 ----------

def configure(
    pdf: Path | None,
    roots: list[Path],
    cfg: TransConfig,
    cache_path: Path,
    skip_references: bool = True,
) -> None:
    """由 CLI / 桌面入口调用, 装配运行时状态。"""
    updates.reset_runtime()
    STATE["include_refs"] = not skip_references
    STATE["cfg"] = cfg
    if STATE["cache"] is not None:
        STATE["cache"].close()
    STATE["cache"] = Cache(str(cache_path))
    if STATE["library"] is not None:
        STATE["library"].close()
    STATE["library"] = Library(str(config_dir() / "library.db"))
    STATE["roots"] = [r.resolve() for r in roots]
    STATE.update(pdf=None, doc=None, docs={}, pages=[], sizes=[])
    if pdf is not None:
        _load(pdf, skip_references)


for module in (library, translation, qa, study, updates):
    app.include_router(module.router)
