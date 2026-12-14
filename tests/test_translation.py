import asyncio
import re

import httpx
import pytest

from pdfread.translate import (QA_PROMPT, SUMMARY_PROMPT, Cache, TransConfig,
                               Translator)


@pytest.fixture
def translator():
    cache = Cache(":memory:")
    yield Translator(TransConfig(provider="ollama", max_chars=100), cache)
    cache.close()


@pytest.mark.parametrize("value", [0, -1, 33])
def test_invalid_concurrency(value):
    with pytest.raises(ValueError):
        TransConfig(concurrency=value)


def test_format_failure_is_not_original_or_cached(translator):
    calls = []
    async def broken(client, payload):
        calls.append(payload)
        return "<<<999>>> invalid"
    translator._call = broken
    result = asyncio.run(translator.translate(["First source", "Second source"]))
    assert all(s.startswith("[翻译失败]") for s in result)
    assert len(calls) == 3  # one batch plus retries for missing paragraphs
    asyncio.run(translator.translate(["First source", "Second source"]))
    assert len(calls) == 6


def test_only_missing_paragraph_retried(translator):
    calls = []
    async def partial(client, payload):
        calls.append(payload)
        return "<<<0>>> 第一段" if len(calls) == 1 else "<<<0>>> 第二段"
    translator._call = partial
    assert asyncio.run(translator.translate(["First", "Second"])) == ["第一段", "第二段"]
    assert calls[-1] == "<<<0>>>\nSecond"
    assert asyncio.run(translator.translate(["First", "Second"])) == ["第一段", "第二段"]
    assert len(calls) == 2


def test_long_paragraph_split_and_reassembled(translator):
    payloads = []
    async def echo(client, payload):
        payloads.append(payload)
        return payload
    translator._call = echo
    text = "word " * 81
    result = asyncio.run(translator.translate([text, "another"]))
    assert result[0].split() == text.split()
    assert result[1] == "another"
    for payload in payloads:
        parts = re.split(r"<<<\d+>>>\n", payload)[1:]
        assert sum(len(p.strip()) for p in parts) <= 100


def test_endpoint_separates_cache(translator):
    other = Translator(TransConfig(provider="ollama", base_url="http://localhost:9999/v1"), translator.cache)
    assert translator.cache_model != other.cache_model


@pytest.mark.parametrize("prompt", [QA_PROMPT, SUMMARY_PROMPT])
def test_math_must_be_latex_wrapped(prompt):
    """前端用 KaTeX 渲染, 提示词必须要求数学一律写成 LaTeX。

    少了这条, 模型只给独立公式加 $$, 行内符号写成裸文本(d²_hat{q}、λ_bound),
    既进不了渲染器, 还会把 hat{} 这种命令名直接显示给用户。
    """
    assert "$...$" in prompt and "$$...$$" in prompt
    assert "LaTeX" in prompt
    assert "\\hat{q}" in prompt      # 明确给出正例, 否则模型爱写 hat{q}
    assert "Unicode" in prompt       # 禁止 d² 这类上下标字符


def test_summary_cache_tracks_its_own_prompt(translator):
    """摘要缓存键必须绑定 SUMMARY_PROMPT。

    否则改了摘要提示词后旧缓存仍命中, 用户永远看不到新格式。
    """
    assert translator.summary_model != translator.cache_model
    assert translator.summary_model != translator.polish_model
    import hashlib
    assert hashlib.sha256(SUMMARY_PROMPT.encode()).hexdigest() in translator.summary_model


def test_reject_unsupported_language(translator):
    with pytest.raises(ValueError):
        asyncio.run(translator.translate(["hello"], "fr"))


def test_unauthorized_not_retried(translator):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(401, json={"error": "sensitive upstream details"})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(RuntimeError, match="HTTP 401") as exc:
                await translator._call(client, "hello")
            assert "sensitive" not in str(exc.value)
    asyncio.run(run())
    assert len(calls) == 1


def test_cancellation_propagates(translator):
    async def slow(client, payload):
        await asyncio.sleep(100)
    translator._call = slow
    async def run():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(translator.translate(["hello"]), 0.03)
    asyncio.run(run())


# ---------- 流式问答: 重试 / 错误提示 / 用量 ----------

def _sse_body(*chunks):
    import json
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    return "".join(lines).encode()


def _run_turn(translator, handler):
    """用 MockTransport 跑一轮 _stream_turn, 返回 (事件列表, 请求体列表)。"""
    import json
    bodies = []

    def wrapped(request):
        bodies.append(json.loads(request.content))
        return handler(request, len(bodies))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(wrapped)) as c:
            return [ev async for ev in translator._stream_turn(c, [], [])]
    return asyncio.run(go()), bodies


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_):
        return None
    monkeypatch.setattr("pdfread.translate.asyncio.sleep", fast)


def test_stream_retries_429_then_succeeds(translator, no_sleep):
    ok = _sse_body({"choices": [{"delta": {"content": "你好"}}]},
                   {"choices": [], "usage": {"prompt_tokens": 1200,
                                             "completion_tokens": 30}})

    def handler(request, n):
        if n == 1:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(200, content=ok)

    events, bodies = _run_turn(translator, handler)
    assert len(bodies) == 2
    assert events[0] == ("delta", "你好")
    # 收尾块(choices 为空)里的 usage 必须被读到
    assert translator.usage == {"prompt_tokens": 1200, "completion_tokens": 30}
    assert bodies[0]["stream_options"] == {"include_usage": True}


def test_stream_does_not_retry_after_data_started(translator, no_sleep):
    """已经产出内容后连接断开: 不能重试, 否则回答里会拼进重复内容。"""
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield 'data: {"choices":[{"delta":{"content":"半截"}}]}\n\n'.encode()
            raise httpx.ReadError("boom")

    calls = []

    def handler(request, n):
        calls.append(n)
        return httpx.Response(200, stream=Broken())

    async def go():
        got = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda r: handler(r, len(calls) + 1))) as c:
            with pytest.raises(RuntimeError, match="连接中断"):
                async for ev in translator._stream_turn(c, [], []):
                    got.append(ev)
        return got
    got = asyncio.run(go())
    assert got == [("delta", "半截")] and len(calls) == 1


def test_stream_drops_stream_options_when_rejected(translator, no_sleep):
    ok = _sse_body({"choices": [{"delta": {"content": "x"}}]})

    def handler(request, n):
        if n == 1:
            return httpx.Response(
                400, text='{"error":{"message":"Unknown field stream_options"}}')
        return httpx.Response(200, content=ok)

    events, bodies = _run_turn(translator, handler)
    assert "stream_options" in bodies[0] and "stream_options" not in bodies[1]
    assert events[0] == ("delta", "x")
    assert translator.usage is None


@pytest.mark.parametrize("status,body,expect", [
    (400, "This model's maximum context length is 32768 tokens", "上下文"),
    (401, "bad key", "API Key"),
    (404, "no such model", "模型名"),
])
def test_stream_http_error_gives_actionable_hint(translator, status, body, expect):
    events = []
    with pytest.raises(RuntimeError) as ei:
        events, _ = _run_turn(translator, lambda r, n: httpx.Response(status, text=body))
    msg = str(ei.value)
    assert f"HTTP {status}" in msg and expect in msg
    assert body not in msg   # 服务商正文只进日志, 不回显到界面


def test_stream_error_body_is_redacted_in_log(translator, caplog):
    translator._key = "sk-secret-123"
    with caplog.at_level("WARNING", logger="pdfread.translate"):
        with pytest.raises(RuntimeError):
            _run_turn(translator, lambda r, n: httpx.Response(
                400, text="bad request for key sk-secret-123"))
    assert "sk-secret-123" not in caplog.text and "***" in caplog.text


def test_estimate_and_window():
    from pdfread.translate import context_window, estimate_tokens
    assert estimate_tokens("a" * 1000) < estimate_tokens("中" * 1000)
    assert context_window("Qwen/Qwen2.5-7B-Instruct") == 32768
    assert context_window("deepseek-chat") == 128000
    assert context_window("some-unknown-model") == 0
