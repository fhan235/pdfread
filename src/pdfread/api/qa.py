"""Question answering, sessions and long document summaries."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from .. import agent
from ..runtime import STATE, _document, _library, _qa_cfg, _sse
from ..services import retrieval
from ..translate import (
    AGENT_PROMPT,
    PROVIDERS,
    QA_PROMPT,
    TransConfig,
    Translator,
    context_window,
    estimate_tokens,
)

router = APIRouter()


QA_BUDGET = 60000  # Legacy _fulltext helper only. API callers use retrieval.select.


def _fulltext(current: dict, budget: int = QA_BUDGET) -> str:
    """拼接全文正文(带页码标记), 超预算时掐中段留首尾。"""
    from ..paper import unmask_formulas

    parts = []
    for n, page in enumerate(current["pages"], 1):
        text = "\n".join(
            unmask_formulas(p.text, getattr(p, "formulas", {})) for p in page if p.text.strip()
        )
        if text:
            parts.append(f"[第{n}页]\n{text}")
    full = "\n\n".join(parts)
    if len(full) <= budget:
        return full
    head = int(budget * 0.7)
    return full[:head] + "\n\n[……中间部分因长度限制省略……]\n\n" + full[-(budget - head) :]


HIST_MAX_MSGS = 20  # 带入模型的历史条数上限(只取最近的)
HIST_MSG_CHARS = 8000  # 单条历史字符上限, 超出截断而非丢弃
HIST_BUDGET = 40000  # 历史总字符预算, 超出从最旧的开始丢


def _clean_history(history: list) -> tuple[list[dict], int]:
    """规整对话历史, 返回 (可发送的历史, 被省略的条数)。

    历史在前端/数据库里可达 200 条、单条 20000 字符, 而模型上下文有限:
    这里**裁剪而不是拒绝**(旧实现超过 20 条直接 400, 长对话从此无法继续),
    并保证: 只含 user/assistant、无空消息、同角色相邻合并、首条是 user。
    """
    msgs: list[dict] = []
    for h in history:
        if not (
            isinstance(h, dict)
            and h.get("role") in ("user", "assistant")
            and isinstance(h.get("content"), str)
        ):
            continue
        text = h["content"].strip()
        if not text:
            continue
        if len(text) > HIST_MSG_CHARS:
            text = text[:HIST_MSG_CHARS] + "\n[……内容过长，已截断]"
        if msgs and msgs[-1]["role"] == h["role"]:
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": h["role"], "content": text})
    total = len(msgs)
    msgs = msgs[-HIST_MAX_MSGS:]
    while len(msgs) > 1 and sum(len(m["content"]) for m in msgs) > HIST_BUDGET:
        msgs.pop(0)
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs, total - len(msgs)


def _ask_args(payload: dict):
    """问答类接口的公共入参校验: 文档 / 问题 / 历史(过滤 system 防注入)。

    返回 (文档, 问题, 规整后的历史, 被省略的历史条数)。
    """
    current = _document(str(payload.get("doc", "")))
    question = str(payload.get("question", "")).strip()
    if not question or len(question) > 4000:
        raise HTTPException(400, "问题为空或过长(上限 4000 字符)")
    history = payload.get("history") or []
    if not isinstance(history, list):
        raise HTTPException(400, "对话历史格式无效")
    clean, dropped = _clean_history(history)
    return current, question, clean, dropped


def _usage_event(tr) -> dict | None:
    """本次请求的 token 用量(服务商没返回则 None), 附上模型窗口供前端算占比。"""
    u = getattr(tr, "usage", None)
    if not u:
        return None
    return {
        "prompt_tokens": u["prompt_tokens"],
        "completion_tokens": u["completion_tokens"],
        "window": context_window(tr.model),
    }


def _context(current, payload, question, clean, model, agent_on=False):
    docs = [current]
    if payload.get("scope") == "compare":
        others = payload.get("others", [])
        if not isinstance(others, list) or not 1 <= len(others) <= 5 or agent_on:
            raise HTTPException(400, "请另外选择 1 至 5 篇论文并关闭联网模式")
        for doc_id in others:
            if not isinstance(doc_id, str) or not doc_id or doc_id in [d["id"] for d in docs]:
                raise HTTPException(400, "请勿重复选择文档")
            docs.append(_document(doc_id))
        if any(d.get("fmt", "pdf") != "pdf" or not d.get("lib") for d in docs):
            raise HTTPException(400, "多篇对比需要选择已入库的 PDF")
    return retrieval.select(docs, payload, question, clean, model, agent_on)


@router.post("/api/ask")
async def ask_doc(payload: dict) -> dict:
    """基于当前文档全文的 AI 问答(非流式, 保留给简单调用方)。"""
    current, question, clean, _ = _ask_args(payload)
    cfg: TransConfig = _qa_cfg()
    try:
        tr = Translator(cfg, STATE["cache"])
    except Exception as e:
        raise HTTPException(400, str(e))
    try:
        text, keys, coverage = _context(current, payload, question, clean, tr.model)
        answer = await tr.ask(question, text, clean)
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    return {"answer": answer, "refs": retrieval.checked(answer, keys), "coverage": coverage}


@router.post("/api/ask-stream")
async def ask_stream(payload: dict) -> StreamingResponse:
    """流式问答(SSE): delta 事件逐块推送, done/failure 收尾。"""
    current, question, clean, dropped = _ask_args(payload)
    cfg: TransConfig = _qa_cfg()
    try:
        tr = Translator(cfg, STATE["cache"])
    except Exception as e:
        raise HTTPException(400, str(e))

    text, keys, coverage = _context(current, payload, question, clean, tr.model, False)

    async def gen():
        answer = []
        yield _sse("coverage", {"text": coverage})
        try:
            if dropped:
                yield _sse("note", {"text": f"较早的 {dropped} 条对话因长度限制未带入本次提问"})
            async for delta in tr.ask_stream(question, text, clean):
                answer.append(delta)
                yield _sse("delta", {"text": delta})
            usage = _usage_event(tr)
            if usage:
                yield _sse("usage", usage)
            yield _sse("done", {"ok": True, "refs": retrieval.checked("".join(answer), keys)})
        except RuntimeError as e:
            yield _sse("failure", {"message": str(e)})
        except Exception:
            yield _sse("failure", {"message": "问答请求中断，请重试"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


CONFIRM_TIMEOUT = 180.0  # 授权弹窗等待上限(秒), 到点视为拒绝

# 待用户授权的工具调用: token -> {event, allow}
# 本应用为本地单进程(绑 127.0.0.1), 用进程内字典即可, 无需跨进程协调
_PENDING: dict[str, dict] = {}


@router.post("/api/agent/confirm")
async def agent_confirm(payload: dict) -> dict:
    """前端授权回执: 唤醒挂起的 agent 循环。"""
    token = str(payload.get("token", ""))
    item = _PENDING.get(token)
    if not item:
        raise HTTPException(404, "该授权请求已失效")
    item["allow"] = bool(payload.get("allow"))
    item["event"].set()
    return {"ok": True}


@router.post("/api/agent-stream")
async def agent_stream(payload: dict) -> StreamingResponse:
    """Agent 问答(SSE): 可调用 GitHub/网页工具, L2 工具需用户授权。"""
    current, question, clean, dropped = _ask_args(payload)
    cfg: TransConfig = _qa_cfg()
    try:
        tr = Translator(cfg, STATE["cache"])
    except Exception as e:
        raise HTTPException(400, str(e))

    text, keys, coverage = _context(current, payload, question, clean, tr.model, True)

    async def gen():
        answer = []
        yield _sse("coverage", {"text": coverage})
        # 模型给的 call_id -> 服务端授权 token
        _PENDING_TOKEN: dict[str, str] = {}

        # 授权回调: 先把 confirm 事件推给前端, 再在此挂起等待回执
        async def confirm(cid: str, name: str, args: dict) -> bool:
            token = _PENDING_TOKEN.get(cid)
            if not token:
                return False
            item = _PENDING[token]
            try:
                await asyncio.wait_for(item["event"].wait(), timeout=CONFIRM_TIMEOUT)
            except asyncio.TimeoutError:
                return False
            finally:
                _PENDING.pop(token, None)
                _PENDING_TOKEN.pop(cid, None)
            return bool(item["allow"])

        try:
            if dropped:
                yield _sse("note", {"text": f"较早的 {dropped} 条对话因长度限制未带入本次提问"})
            if "flash" in (cfg.model or "").lower():
                yield _sse(
                    "note",
                    {"text": "当前是 flash 类模型，多轮工具调用容易跑偏，建议换用更强的模型"},
                )
            async for kind, val in tr.agent_stream(question, text, clean, confirm):
                if kind == "delta":
                    answer.append(val)
                    yield _sse("delta", {"text": val})
                elif kind == "confirm":
                    # 用服务端生成的 token 做凭据, 不直接采信模型给的 id
                    token = uuid4().hex
                    _PENDING[token] = {"event": asyncio.Event(), "allow": False}
                    _PENDING_TOKEN[val["id"]] = token
                    yield _sse(
                        "confirm",
                        {
                            "token": token,
                            "summary": val["summary"],
                            "url": val.get("args", {}).get("url", ""),
                            "warnings": val.get("warnings") or [],
                        },
                    )
                else:
                    yield _sse(kind, val if isinstance(val, dict) else {"text": val})
            usage = _usage_event(tr)
            if usage:
                yield _sse("usage", usage)
            yield _sse("done", {"ok": True, "refs": retrieval.checked("".join(answer), keys)})
        except RuntimeError as e:
            yield _sse("failure", {"message": str(e)})
        except Exception:
            yield _sse("failure", {"message": "问答请求中断，请重试"})
        finally:
            # 客户端中途断开时清理挂起项, 防止协程与字典泄漏
            for t in list(_PENDING_TOKEN.values()):
                _PENDING.pop(t, None)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/qa/context")
async def qa_context(payload: dict) -> dict:
    """发送前估算: 下一次提问会带多少上下文(token, 粗估)。

    = 系统提示 + 检索到的正文 + 规整后的历史(+ Agent 工具定义)。
    真实用量以流式回答结束时的 usage 事件为准, 这里只用于打开对话/切换
    会话时先给用户一个数量级。
    """
    current = _document(str(payload.get("doc", "")))
    history = payload.get("history") or []
    if not isinstance(history, list):
        raise HTTPException(400, "对话历史格式无效")
    agent_on = bool(payload.get("agent"))
    clean, dropped = _clean_history(history)
    cfg: TransConfig = _qa_cfg()
    model = cfg.model or PROVIDERS[cfg.provider]["model"]
    text, _, coverage = _context(
        current, payload, str(payload.get("question", "")), clean, model, agent_on
    )
    parts = [AGENT_PROMPT if agent_on else QA_PROMPT, text]
    parts += [m["content"] for m in clean]
    if agent_on:
        parts.append(json.dumps(agent.TOOLS, ensure_ascii=False))
    tokens = sum(estimate_tokens(p) for p in parts)
    return {
        "tokens": tokens,
        "window": context_window(model),
        "model": model,
        "dropped": dropped,
        "coverage": coverage,
    }


@router.post("/api/summary")
async def summary_doc(payload: dict) -> dict:
    """速读摘要: 固定结构化提示词, 结果按(全文, 模型)缓存, 重开零成本。"""
    current = _document(str(payload.get("doc", "")))
    cfg: TransConfig = _qa_cfg()
    try:
        tr = Translator(cfg, STATE["cache"])
    except Exception as e:
        raise HTTPException(400, str(e))
    # 用户自定义的摘要提示词(空串 = 内置默认), 换提示词会换缓存命名空间
    from ..settings import get_summary_prompt

    tr.set_summary_prompt(get_summary_prompt())
    try:
        answer, cached = await retrieval.summarize(current, tr, STATE["cache"])
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    return {"answer": answer, "cached": cached}


@router.get("/api/qa/sessions")
def qa_sessions_list(lib: int = 0) -> dict:
    """取某文库文档的全部问答对话。

    lib 为 0(文档未入库, 如临时打开的文件)时返回空列表, 前端照常新建
    内存会话 —— 问答不该因为没入库就不能用。
    """
    if lib <= 0:
        return {"sessions": []}
    return {"sessions": _library().list_qa_sessions(lib)}


@router.post("/api/qa/sessions")
def qa_session_save(payload: dict) -> dict:
    """新建或更新一个对话。返回会话 id(新建时是新分配的)。"""
    try:
        lib = int(payload.get("lib", 0) or 0)
        sid = payload.get("id")
        sid = int(sid) if sid else None
    except (TypeError, ValueError):
        raise HTTPException(400, "lib / id 必须是整数") from None
    if lib <= 0:
        raise HTTPException(400, "该文档尚未入库，无法保存对话")
    hist = payload.get("hist")
    if not isinstance(hist, list):
        raise HTTPException(400, "hist 必须是数组")
    title = str(payload.get("title", ""))[:120]
    try:
        return {"id": _library().save_qa_session(lib, sid, hist, title)}
    except ValueError as exc:
        # 文档已被移出文库: 这是"数据没了"而不是服务端故障
        raise HTTPException(404, str(exc)) from None


@router.post("/api/qa/sessions/delete")
def qa_session_delete(payload: dict) -> dict:
    lib = int(payload.get("lib", 0) or 0)
    sid = int(payload.get("id", 0) or 0)
    if lib <= 0 or sid <= 0:
        raise HTTPException(400, "参数不完整")
    _library().delete_qa_session(lib, sid)
    return {"ok": True}
