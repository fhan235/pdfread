"""Integration tests for the reading index, study tools and scoped QA."""

import re

import pymupdf
import pytest
from fastapi import HTTPException

from pdfread import paper, server
from pdfread.pdfworker import crop_png, inspect_pdf
from pdfread.services import reading, retrieval
from pdfread.translate import Cache, TransConfig, Translator, translation_namespace


def register(path, texts, toc=None):
    pages = [
        [paper.Block(0, text, "body", 100, rects=[[n, 10, 20, 70, 80]])]
        for n, text in enumerate(texts, 1)
    ]
    return server._register(
        path, dict(title=path.stem, pages=pages, sizes=[(100, 100)] * len(pages), toc=toc or [])
    )


def test_offline_index_cache_without_key(client, tmp_path):
    d = register(tmp_path / "source.pdf", ["paper ⟦F1⟧", "a" * 204])
    d["pages"][0][0].formulas = {"F1": "x+1"}
    cfg = server.STATE["cfg"] = TransConfig(provider="openai", max_chars=100)
    cache = server.STATE["cache"]
    cache.put_many(
        [
            (Cache.key(text, translation_namespace(cfg), "zh"), val)
            for text, val in [("paper ⟦F1⟧", "论文 ⟦F1⟧"), ("a" * 100, "长"), ("aaaa", "尾")]
        ]
    )

    def index():
        return client.get("/api/reading", params={"doc": d["id"]}).json()["pages"]

    first, second = index()
    assert first[0]["src"] == "paper x+1" and first[0]["dst"] == "论文 x+1"
    assert first[0]["rects"] == [[1, 10, 20, 70, 80]]
    assert second[0]["dst"] == "长 长 尾"
    assert (
        client.post(
            "/api/study", json={"doc": d["id"], "action": "explain", "text": "hello"}
        ).status_code
        == 400
    )
    server.STATE["cfg"] = None
    assert index()[0][0]["src"] == "paper x+1" and index()[0][0]["dst"] == ""


def test_terms_override_and_cache_reversion(client, tmp_path):
    d = register(tmp_path / "one.pdf", ["mesh"])
    other = register(tmp_path / "two.pdf", ["mesh"])

    def tr(doc):
        return reading.translator(
            doc, server.STATE["cfg"], server.STATE["cache"], server.STATE["library"]
        )

    original = tr(d).cache_model

    def set_term(scope, target, remove=False):
        r = client.post(
            "/api/terms",
            json=dict(doc=d["id"], source="mesh", scope=scope, target=target, remove=remove),
        )
        assert r.status_code == 200

    set_term("global", "网格")
    global_key = tr(d).cache_model
    assert original != global_key == tr(other).cache_model
    set_term("paper", "曲面网格")
    assert "曲面网格" in tr(d).translation_prompt and "曲面网格" not in tr(other).translation_prompt
    assert global_key != tr(d).cache_model and global_key == tr(other).cache_model
    key = Cache.key("mesh", tr(d).cache_model, "zh")
    server.STATE["cache"].put_many([(key, "曲面网格")])
    assert (
        client.get("/api/reading", params={"doc": d["id"]}).json()["pages"][0][0]["dst"]
        == "曲面网格"
    )
    set_term("paper", "", True)
    assert tr(d).cache_model == global_key
    set_term("global", "", True)
    assert tr(d).cache_model == original


def test_excerpt_ownership_and_progress(client, tmp_path):
    d = register(tmp_path / "one.pdf", ["a"] * 24)
    other = register(tmp_path / "two.pdf", ["b"])

    def post(path, **args):
        return client.post("/api/" + path, json=args)

    mark = post(
        "highlights",
        doc=d["id"],
        rects=[[10, 20, 25, 28]],
        page=20,
        color="blue",
        original="original",
    ).json()
    values = dict(
        id=mark["id"], original="original", translation="原文", note="复现", explanation="解释"
    )
    assert post("highlights/note", doc=other["id"], **values).status_code == 404
    assert post("highlights/note", doc=d["id"], **values).status_code == 200
    assert post("library/progress", id=d["lib"], page=20).is_success
    item = client.get("/api/highlights", params={"doc": d["id"]}).json()["items"][0]
    assert all(item[k] == v for k, v in values.items())
    assert item["color"] == "blue" and item["created"] > 0
    for _ in range(3):
        assert client.get("/api/info", params={"doc": d["id"]}).json()["progress"] == 20
    assert client.get("/api/info", params={"doc": other["id"]}).json()["progress"] != 20


@pytest.mark.parametrize("mode", ["off", "on"])
def test_skip_sections_independently_without_losing_text(tmp_path, mode):
    path = tmp_path / "sections.pdf"
    with pymupdf.open() as doc:
        for name in ["Introduction", "Discussion", "Acknowledgments", "References", "Appendix A"]:
            p = doc.new_page()
            p.insert_text((60, 80), name, fontsize=18)
            p.insert_text(
                (60, 160), "This is a long ordinary paragraph for this section in the paper."
            )
        doc.save(path)

    def flags(include=False, **options):
        pages = inspect_pdf(str(path), not include, {"paper_mode": mode, **options})["pages"]
        assert all(any("ordinary" in p.text for p in page) for page in pages)
        return [page[-1].skip_translation for page in pages]

    assert flags() == [False, False, True, True, False]
    assert flags(skip_ack=False, skip_appendix=True, include=True) == [
        False,
        False,
        False,
        False,
        True,
    ]


def test_stitch_geometry_and_selection_scope():
    p = paper.Block(0, "First part ⟦F1⟧", "body", 0, {"F1": "x+1"}, [[1, 10, 10, 100, 40]])
    q = paper.Block(0, "continues here ⟦F1⟧.", "body", 0, {"F1": "x+2"}, [[2, 10, 30, 40, 50]])
    merged = paper._stitch_pages([[p], [q]], False)
    assert p.rects[-1][0] == 2
    doc = dict(pages=merged, lib=17)
    ctx, keys, _ = retrieval.select([doc], dict(page=2, scope="page"), "", [], "test")
    assert "x+1" in ctx and "x+2" in ctx and "⟦" not in ctx
    assert keys == {"[D17P1B1]"}
    ctx, keys, _ = retrieval.select(
        [doc], dict(scope="selection", selection=dict(page=1, text="First part")), "", [], "test"
    )
    assert "First part" in ctx and "continues" not in ctx and keys == {"[D17P1B1]"}


def test_retrieval_middle_and_chapter(client, tmp_path, monkeypatch):
    d = register(
        tmp_path / "long.pdf",
        ["ordinary " * 200 for _ in range(100)],
        [[1, "Begin", 1], [1, "Test", 49], [1, "Conclusion", 51]],
    )
    d["pages"][49][0].text = "Rare metric HyphenRatio achieved 80 percent."
    monkeypatch.setattr(retrieval, "context_window", lambda _: 6000)
    text, keys, coverage = retrieval.select(
        [d], dict(page=1), "What about HyphenRatio?", [], "tiny"
    )
    assert "HyphenRatio" in text and "/100" in coverage and len(keys) < 100
    text, keys, _ = retrieval.select([d], dict(page=50, scope="chapter"), "Method?", [], "tiny")
    assert keys == {f"[D{d['lib']}P{n}B1]" for n in (49, 50)}
    text, keys, _ = retrieval.select([d], dict(page=20), "第 52 页", [], "tiny")
    assert "[第52页]" in text and "[第20页]" in text
    assert (
        client.post(
            "/api/ask", json={"doc": d["id"], "question": "what?", "scope": "selection"}
        ).status_code
        == 400
    )


def test_compare_checks_reference_ids_and_persists_them(client, tmp_path, monkeypatch):
    d = register(tmp_path / "one.pdf", ["alpha"])
    other = register(tmp_path / "two.pdf", ["beta"])

    async def ask(self, question, context, history):
        assert "alpha" in context and "beta" in context
        return " ".join(re.findall(r"\[D\d+P\d+B\d+\]", context)) + " [D7P900B3]"

    monkeypatch.setattr(Translator, "ask", ask)
    payload = dict(doc=d["id"], question="compare", scope="compare", others=[other["id"]])
    result = client.post("/api/ask", json=payload).json()
    assert result["refs"] == [f"[D{x['lib']}P1B1]" for x in [d, other]]
    hist = [{"role": "assistant", "content": result["answer"], "refs": result["refs"]}]
    assert client.post("/api/qa/sessions", json={"lib": d["lib"], "hist": hist}).is_success
    assert (
        client.get("/api/qa/sessions", params={"lib": d["lib"]}).json()["sessions"][0]["hist"]
        == hist
    )
    for others in [[], [d["id"]], [other["id"]] * 2]:
        assert client.post("/api/ask", json={**payload, "others": others}).status_code == 400


def test_summary_consumes_middle_and_caches_stages(client, tmp_path, monkeypatch):
    d = register(tmp_path / "source.pdf", [str(n) + " 研究" * 700 for n in range(12)])
    d["pages"][6][0].text = "unique-middle ⟦F1⟧"
    d["pages"][6][0].formulas = {"F1": "y=4"}
    calls = []

    async def summarize(self, text):
        calls.append(text)
        return "要点 " + str(len(calls))

    monkeypatch.setattr(Translator, "summarize", summarize)
    monkeypatch.setattr(retrieval, "context_window", lambda _: 5000)

    def summary():
        return client.post("/api/summary", json={"doc": d["id"]}).json()

    assert not summary()["cached"]
    assert any("unique-middle y=4" in text for text in calls) and len(calls) > 3
    count = len(calls)
    assert summary()["cached"] and len(calls) == count


def test_render_only_approved_area(client, make_pdf):
    path = make_pdf()
    d = server._register(path, inspect_pdf(str(path)))
    payload = dict(doc=d["id"], page=1, box=[30, 60, 200, 130], action="figure")
    assert client.post("/api/study", json=payload).status_code == 400
    with pytest.raises(ValueError):
        crop_png(str(path), 1, d["stamp"], [-10, 0, 100, 100])
    png = crop_png(str(path), 1, d["stamp"], payload["box"])
    pix = pymupdf.Pixmap(png)
    assert (pix.width, pix.height) == (510, 210)


def test_translate_focus_subset_and_validate_order(client, tmp_path, monkeypatch):
    d = register(tmp_path / "one.pdf", ["one", "two", "three", "four"])
    server.STATE["cfg"] = TransConfig(provider="ollama", concurrency=1)
    calls = []

    async def translate(self, texts, lang):
        calls.extend(texts)
        return texts

    monkeypatch.setattr(Translator, "translate", translate)
    args = dict(doc=d["id"], start=1, end=4, only="1,3,4,1", focus=3)
    resp = client.get("/api/translate", params=args)
    assert "event: done" in resp.text and calls == ["three", "four", "one"]
    assert client.get("/api/translate", params={**args, "only": "1,5"}).status_code == 400


def test_open_limit_does_not_evict_or_overwrite(client, tmp_path):
    docs = [register(tmp_path / f"{n}.pdf", [str(n)]) for n in range(32)]
    with pytest.raises(HTTPException) as exc:
        register(tmp_path / "over.pdf", ["new"])
    assert exc.value.status_code == 409
    assert server.STATE["docs"][docs[0]["id"]] is docs[0]
    assert register(tmp_path / "0.pdf", ["new"])["id"] == docs[0]["id"]
    assert len(server.STATE["docs"]) == 32
