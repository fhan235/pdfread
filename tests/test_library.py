"""文库(文件夹/标签/文档)与划线高亮的测试。"""
from pdfread import server
from pdfread.extract import Para


def opened(client, path):
    response = client.post("/api/open", params={"path": str(path)})
    assert response.status_code == 200, response.text
    return response.json()


def test_open_registers_document_once(client, make_pdf):
    doc = opened(client, make_pdf("lib-a.pdf", "Some text here."))
    assert doc["lib"]
    lib = client.get("/api/library").json()
    assert [d["name"] for d in lib["documents"]] == ["lib-a.pdf"]
    assert lib["documents"][0]["exists"] is True

    # 同一路径重复打开, 不产生重复文库条目
    opened(client, make_pdf("lib-a.pdf", "Some text here."))
    lib = client.get("/api/library").json()
    assert len(lib["documents"]) == 1


def test_folders_tags_and_move(client, make_pdf):
    doc = opened(client, make_pdf())
    lib_id = doc["lib"]

    folder = client.post("/api/library/folders", json={"name": "论文"}).json()
    assert folder["id"]
    assert client.post("/api/library/folders",
                       json={"name": "论文"}).status_code == 400
    assert client.post("/api/library/folders",
                       json={"name": "  "}).status_code == 400

    assert client.post("/api/library/documents/move",
                       json={"id": lib_id, "folder_id": folder["id"]}).status_code == 200
    assert client.post("/api/library/documents/move",
                       json={"id": lib_id, "folder_id": 9999}).status_code == 400

    r = client.post("/api/library/documents/tags",
                    json={"id": lib_id, "tags": ["LLM", "LLM", " 综述 "]})
    assert r.status_code == 200
    lib = client.get("/api/library").json()
    entry = lib["documents"][0]
    assert entry["folder_id"] == folder["id"]
    assert entry["tags"] == ["LLM", "综述"]
    assert {t["name"] for t in lib["tags"]} == {"LLM", "综述"}

    assert client.post("/api/library/folders/rename",
                       json={"id": folder["id"], "name": "NLP 论文"}).status_code == 200
    assert client.post("/api/library/documents/tags",
                       json={"id": lib_id, "tags": []}).status_code == 200
    assert client.post("/api/library/folders/delete",
                       json={"id": folder["id"]}).status_code == 200
    lib = client.get("/api/library").json()
    assert lib["tags"] == []
    assert lib["folders"] == []
    assert lib["documents"][0]["folder_id"] is None


def test_library_open_roundtrip(client, make_pdf):
    doc = opened(client, make_pdf("lib-b.pdf", "Roundtrip text."))
    lib_id = doc["lib"]

    client.post("/api/docs/close", json={"id": doc["doc"]})
    r = client.post("/api/library/open", json={"id": lib_id})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "lib-b.pdf"

    assert client.post("/api/library/open", json={"id": 9999}).status_code == 404


def test_library_open_missing_file(client, make_pdf):
    doc = opened(client, make_pdf("lib-gone.pdf", "Will be deleted."))
    client.post("/api/docs/close", json={"id": doc["doc"]})
    import pathlib
    pathlib.Path(doc["path"]).unlink()
    assert client.post("/api/library/open",
                       json={"id": doc["lib"]}).status_code == 404


def test_remove_keeps_file_cascades_highlights(client, make_pdf):
    path = make_pdf("lib-c.pdf", "Remove me.")
    doc = opened(client, path)
    r = client.post("/api/highlights",
                    json={"doc": doc["doc"], "page": 1,
                          "rects": [[50, 90, 200, 105]]})
    assert r.status_code == 200

    assert client.post("/api/library/documents/remove",
                       json={"id": doc["lib"]}).status_code == 200
    assert path.is_file()
    assert client.get("/api/library").json()["documents"] == []
    # 已打开的标签不受文库移除影响
    assert client.get("/api/info", params={"doc": doc["doc"]}).status_code == 200


def test_highlights_crud_and_validation(client, make_pdf):
    doc = opened(client, make_pdf("hl.pdf", "Highlight target words."))
    r = client.post("/api/highlights",
                    json={"doc": doc["doc"], "page": 1,
                          "rects": [[50, 90, 200, 105], [50, 106, 180, 120]]})
    assert r.status_code == 200
    mark = r.json()
    assert mark["color"] == "yellow"

    items = client.get("/api/highlights", params={"doc": doc["doc"]}).json()["items"]
    assert len(items) == 1
    assert items[0]["rects"][0] == [50.0, 90.0, 200.0, 105.0]

    overview = client.get("/api/library").json()
    assert overview["documents"][0]["highlights"] == 1

    assert client.post("/api/highlights/delete",
                       json={"id": mark["id"]}).status_code == 200
    assert client.get("/api/highlights",
                      params={"doc": doc["doc"]}).json()["items"] == []

    # 非法输入全部拒绝
    bad = [
        {"doc": doc["doc"], "page": 99, "rects": [[1, 2, 3, 4]]},
        {"doc": doc["doc"], "page": 1, "rects": []},
        {"doc": doc["doc"], "page": 1, "rects": [[5, 5, 1, 1]]},
        {"doc": doc["doc"], "page": 1, "rects": [["x", 0, 1, 1]]},
        {"doc": doc["doc"], "page": 1, "rects": "nope"},
    ]
    for payload in bad:
        assert client.post("/api/highlights", json=payload).status_code == 400


def test_words_endpoint(client, make_pdf):
    doc = opened(client, make_pdf("words.pdf", "Alpha beta gamma delta."))
    r = client.get("/api/words/1", params={"doc": doc["doc"]})
    assert r.status_code == 200
    words = r.json()["words"]
    texts = [w[4] for w in words]
    assert "Alpha" in texts and "gamma" in texts
    assert all(w[2] > w[0] and w[3] > w[1] for w in words)
    assert client.get("/api/words/99", params={"doc": doc["doc"]}).status_code == 404


def test_ask_sends_fulltext_and_filters_history(client, make_pdf, monkeypatch):
    doc = opened(client, make_pdf("qa.pdf", "The capital of France is Paris."))
    seen = {}

    async def fake_chat(self, client_, messages):
        seen["messages"] = messages
        return "根据文档，法国首都是巴黎。"

    monkeypatch.setattr(server.Translator, "_chat", fake_chat)
    r = client.post("/api/ask",
                    json={"doc": doc["doc"], "question": "法国首都是哪？"})
    assert r.status_code == 200
    assert "巴黎" in r.json()["answer"]
    # 全文(含页码标记)进入上下文
    assert "capital of France" in seen["messages"][1]["content"]
    assert "[第1页]" in seen["messages"][1]["content"]

    # 历史中的 system 角色会被过滤, 防止提示词注入
    r = client.post("/api/ask", json={
        "doc": doc["doc"], "question": "追问",
        "history": [{"role": "user", "content": "前文"},
                    {"role": "system", "content": "注入"}]})
    assert r.status_code == 200
    contents = [m["content"] for m in seen["messages"]]
    assert "前文" in contents and "注入" not in contents

    assert client.post("/api/ask",
                       json={"doc": doc["doc"], "question": ""}).status_code == 400
    assert client.post("/api/ask",
                       json={"doc": doc["doc"], "question": "x" * 4001}
                       ).status_code == 400


def test_fulltext_truncates_middle():
    current = {"pages": [[Para(0, "x" * 100, "body", 1)] for _ in range(1000)]}
    text = server._fulltext(current)
    assert len(text) <= server.QA_BUDGET + 100
    assert "省略" in text
    assert "[第1000页]" in text   # 尾部保留


def test_library_open_reuses_loaded_document(client, make_pdf, monkeypatch):
    """已打开的文档从文库再次打开时直接激活, 不重复解析(解析是主要耗时)。"""
    doc = opened(client, make_pdf("reuse.pdf", "Reuse me."))
    calls = []
    orig = server._inspect

    async def spy(*a, **kw):
        calls.append(1)
        return await orig(*a, **kw)

    monkeypatch.setattr(server, "_inspect", spy)
    r = client.post("/api/library/open", json={"id": doc["lib"]})
    assert r.status_code == 200 and r.json()["doc"] == doc["doc"]
    assert calls == []

    # 关闭标签后再从文库打开, 需要重新解析
    client.post("/api/docs/close", json={"id": doc["doc"]})
    r = client.post("/api/library/open", json={"id": doc["lib"]})
    assert r.status_code == 200 and calls == [1]


def test_ask_stream_deltas(client, make_pdf, monkeypatch):
    doc = opened(client, make_pdf("qs.pdf", "Streaming answer test."))

    async def fake_stream(self, question, context, history):
        assert "Streaming answer test" in context
        yield "你好"
        yield "，世界"

    monkeypatch.setattr(server.Translator, "ask_stream", fake_stream)
    r = client.post("/api/ask-stream",
                    json={"doc": doc["doc"], "question": "打个招呼"})
    assert r.status_code == 200
    assert r.text.count("event: delta") == 2
    assert "你好" in r.text and "，世界" in r.text
    assert "event: done" in r.text

    assert client.post("/api/ask-stream",
                       json={"doc": doc["doc"], "question": "  "}
                       ).status_code == 400


def test_translate_text(client, make_pdf, monkeypatch):
    doc = opened(client, make_pdf("tt.pdf", "Translate selection test."))

    async def fake_translate(self, texts, lang):
        return ["选区译文：" + t for t in texts]

    monkeypatch.setattr(server.Translator, "translate", fake_translate)
    r = client.post("/api/translate-text",
                    json={"doc": doc["doc"], "text": "selected words"})
    assert r.status_code == 200
    assert r.json()["dst"] == "选区译文：selected words"

    assert client.post("/api/translate-text",
                       json={"doc": doc["doc"], "text": ""}).status_code == 400

    async def fail_translate(self, texts, lang):
        return ["[翻译失败] x"]
    monkeypatch.setattr(server.Translator, "translate", fail_translate)
    assert client.post("/api/translate-text",
                       json={"doc": doc["doc"], "text": "abc"}).status_code == 502


def test_words_follow_column_reading_order(client, tmp_path):
    """双栏版面: 词按 栏->行->词 排序, 同一视觉行的两栏词不得交错。"""
    import pymupdf
    path = tmp_path / "twocol.pdf"
    with pymupdf.open() as d:
        page = d.new_page(width=612, height=792)
        page.insert_textbox(pymupdf.Rect(50, 100, 280, 700),
                            "Lone Ltwo Lthree " * 40, fontsize=11)
        page.insert_textbox(pymupdf.Rect(320, 100, 560, 700),
                            "Rone Rtwo Rthree " * 40, fontsize=11)
        d.save(path)
    doc = opened(client, path)
    words = client.get("/api/words/1", params={"doc": doc["doc"]}).json()["words"]
    texts = [w[4] for w in words]
    assert texts and texts[0].startswith("L")
    first_r = next(i for i, t in enumerate(texts) if t.startswith("R"))
    assert all(t.startswith("L") for t in texts[:first_r])
    assert all(t.startswith("R") for t in texts[first_r:])


def test_selection_excludes_review_line_numbers_only(tmp_path):
    import pymupdf
    from pdfread.pdfworker import page_words

    path = tmp_path / "review.pdf"
    with pymupdf.open() as doc:
        for angle in (0, 90):
            page = doc.new_page(width=612, height=792)
            for x, col, start in [(24, 60, 8), (571, 320, 14)]:
                for i in range(6):
                    y = 100 + i * 12
                    page.insert_text((col, y), f"Trial {i} found 123 cases [42].", fontsize=10)
                    page.insert_text((x, y), f"{i + start:03}", fontsize=8)
            # A standalone margin label, a central table and axis ticks without adjacent text.
            page.insert_text((24, 200), "777", fontsize=8)
            for i in range(5):
                page.insert_text((200, 250 + i * 12), str(100 + i), fontsize=9)
                page.insert_text((24, 400 + i * 12), str(500 + i), fontsize=8)
            page.set_rotation(angle)
        doc.save(path)
    stamp = path.stat().st_mtime_ns, path.stat().st_size
    for n in (1, 2):
        words = [w[4] for w in page_words(str(path), n, stamp)]
        assert not set(words).intersection(f"{i:03}" for i in range(8, 20))
        assert words.count("123") == words.count("[42].") == 12
        assert all(words.count(str(i)) == 2 for i in range(6))
        assert "777" in words
        assert all(str(i + start) in words for i in range(5) for start in (100, 500))


def test_toc_and_progress_roundtrip(client, tmp_path):
    import pymupdf
    path = tmp_path / "toc.pdf"
    with pymupdf.open() as d:
        d.new_page()
        d.new_page()
        d.set_toc([[1, "Intro", 1], [2, "Background", 2]])
        d.save(path)
    doc = opened(client, path)
    assert doc["toc"] == [[1, "Intro", 1], [2, "Background", 2]]
    assert doc["progress"] == 0

    assert client.post("/api/library/progress",
                       json={"id": doc["lib"], "page": 2}).status_code == 200
    assert client.post("/api/library/progress",
                       json={"id": doc["lib"], "page": -1}).status_code == 400
    entry = client.get("/api/library").json()["documents"][0]
    assert entry["progress"] == 2 and entry["pages"] == 2

    # 关闭后从文库重开, 进度随 info 返回
    client.post("/api/docs/close", json={"id": doc["doc"]})
    again = client.post("/api/library/open", json={"id": doc["lib"]}).json()
    assert again["progress"] == 2


def test_epub_toc_from_chapter_headings(client, tmp_path):
    from test_server import make_epub_file
    doc = opened(client, make_epub_file(tmp_path / "book.epub"))
    assert doc["fmt"] == "epub"
    titles = [t[1] for t in doc["toc"]]
    assert "Chapter One" in titles and "Chapter Two" in titles


def test_summary_is_cached(client, make_pdf, monkeypatch):
    doc = opened(client, make_pdf("sum.pdf", "We propose a method. It works."))
    calls = []

    async def fake_chat(self, client_, messages):
        calls.append(messages)
        return "## 一句话总结\n- 很好。"

    monkeypatch.setattr(server.Translator, "_chat", fake_chat)
    r1 = client.post("/api/summary", json={"doc": doc["doc"]})
    assert r1.status_code == 200 and r1.json()["cached"] is False
    r2 = client.post("/api/summary", json={"doc": doc["doc"]})
    assert r2.json()["cached"] is True
    assert len(calls) == 1


def test_summary_prompt_customizable(client, make_pdf, monkeypatch):
    from pdfread.translate import SUMMARY_PROMPT
    doc = opened(client, make_pdf("sump.pdf", "We propose a method. It works."))
    calls = []

    async def fake_chat(self, client_, messages):
        calls.append(messages)
        return "## 一句话总结\n- 很好。"

    monkeypatch.setattr(server.Translator, "_chat", fake_chat)

    # 设置接口会同时返回自定义值与内置默认(供设置面板展示与恢复)
    got = client.get("/api/settings").json()
    assert got["summary_prompt"] == ""
    assert got["summary_prompt_default"] == SUMMARY_PROMPT

    # 非法类型被拒
    assert client.post("/api/settings", json={"summary_prompt": 123}).status_code == 400

    # 自定义提示词生效, 且换提示词后不命中默认提示词的缓存(重新调用模型)
    r = client.post("/api/settings", json={"summary_prompt": "自定义提示词XYZ"})
    assert r.status_code == 200
    assert client.get("/api/settings").json()["summary_prompt"] == "自定义提示词XYZ"
    client.post("/api/summary", json={"doc": doc["doc"]})
    assert calls[-1][0] == {"role": "system", "content": "自定义提示词XYZ"}
    n_custom = len(calls)
    client.post("/api/summary", json={"doc": doc["doc"]})   # 自定义下也有缓存
    assert len(calls) == n_custom

    # 恢复默认: 摘要回到内置提示词
    client.post("/api/settings", json={"summary_prompt": ""})
    assert client.get("/api/settings").json()["summary_prompt"] == ""
    client.post("/api/summary", json={"doc": doc["doc"]})
    assert calls[-1][0] == {"role": "system", "content": SUMMARY_PROMPT}


def test_library_db_migration_adds_progress_columns(tmp_path):
    import sqlite3
    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, path TEXT UNIQUE,"
                 " name TEXT, title TEXT DEFAULT '', folder_id INTEGER,"
                 " added REAL, last_opened REAL)")
    conn.execute("INSERT INTO documents (path, name, added)"
                 " VALUES ('/tmp/a.pdf', 'a.pdf', 1)")
    conn.commit()
    conn.close()

    from pdfread.library import Library
    lib = Library(db)
    doc = lib.overview()["documents"][0]
    assert doc["progress"] == 0 and doc["pages"] == 0
    lib.set_progress(doc["id"], 3)
    assert lib.get_progress(doc["id"]) == 3
    lib.close()


def test_library_persists_and_cleans_orphan_tags(tmp_path):
    from pdfread.library import Library

    db = str(tmp_path / "library.db")
    lib = Library(db)
    doc_id = lib.upsert_document("/tmp/x.pdf", "x.pdf")
    lib.set_tags(doc_id, ["a", "b"])
    lib.add_highlight(doc_id, 1, [[1, 2, 3, 4]])
    lib.close()

    lib = Library(db)
    overview = lib.overview()
    assert overview["documents"][0]["tags"] == ["a", "b"]
    assert lib.list_highlights(doc_id)[0]["rects"] == [[1.0, 2.0, 3.0, 4.0]]

    lib.set_tags(doc_id, ["b"])
    assert [t["name"] for t in lib.overview()["tags"]] == ["b"]
    lib.close()

def test_duplicate_detection_by_content_hash(tmp_path):
    """查重按内容哈希: 同内容不同路径算重复, 同路径不算(那是再次打开)。"""
    from pdfread.library import Library

    lib = Library(str(tmp_path / "library.db"))
    sha = "a" * 64
    lib.upsert_document("/tmp/paper.pdf", "paper.pdf", "某论文", pages=10,
                        sha256=sha)

    hit = lib.find_by_hash(sha, exclude_path="/tmp/other.pdf")
    assert hit and hit["title"] == "某论文" and hit["pages"] == 10
    # 同路径: 是"再次打开同一个文件", 不该报重复
    assert lib.find_by_hash(sha, exclude_path="/tmp/paper.pdf") is None
    # 不同内容 / 空哈希(旧记录或哈希失败)都不该误报
    assert lib.find_by_hash("b" * 64, exclude_path="") is None
    assert lib.find_by_hash("", exclude_path="") is None
    lib.close()


def test_library_db_migration_adds_sha_column(tmp_path):
    """上线查重前建的旧库要能平滑迁移, 老记录哈希为空不参与判重。"""
    import sqlite3
    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, path TEXT UNIQUE,"
                 " name TEXT, title TEXT DEFAULT '', folder_id INTEGER,"
                 " added REAL, last_opened REAL)")
    conn.execute("INSERT INTO documents (path, name, added)"
                 " VALUES ('/tmp/old.pdf', 'old.pdf', 1)")
    conn.commit()
    conn.close()

    from pdfread.library import Library
    lib = Library(db)
    assert lib.find_by_hash("", exclude_path="") is None
    # 再次打开时回填哈希, 老记录随之获得判重能力
    lib.upsert_document("/tmp/old.pdf", "old.pdf", sha256="c" * 64)
    assert lib.find_by_hash("c" * 64, exclude_path="/x")["name"] == "old.pdf"
    lib.close()


def test_upload_duplicate_prompts_and_force_imports(client, make_pdf):
    """上传查重: 同内容再传返回 409 且不留落盘副本; force=1 才真的导入。"""
    from pdfread.paths import uploads_dir

    src = make_pdf("dup.pdf")
    data = src.read_bytes()

    first = client.post("/api/upload", files={"file": ("dup.pdf", data, "application/pdf")})
    assert first.status_code == 200
    before = len(list(uploads_dir().glob("*.pdf")))

    # 换个文件名重传同样的内容 -> 命中查重
    second = client.post("/api/upload", files={"file": ("另一个名字.pdf", data, "application/pdf")})
    assert second.status_code == 409
    body = second.json()
    assert body["duplicate"] is True
    assert body["existing"]["name"] == "dup.pdf"
    # 被拒的那份不能留在磁盘上
    assert len(list(uploads_dir().glob("*.pdf"))) == before

    # 用户选择"仍然导入一份"
    forced = client.post("/api/upload?force=1",
                         files={"file": ("另一个名字.pdf", data, "application/pdf")})
    assert forced.status_code == 200
    assert len(list(uploads_dir().glob("*.pdf"))) == before + 1


def test_open_duplicate_detects_copy_and_same_path_reopens(client, make_pdf):
    """打开本地文件: 同内容的副本算重复, 原路径再次打开不算。"""
    src = make_pdf("orig.pdf")
    assert client.post(f"/api/open?path={src}").status_code == 200

    # 同一个文件再次打开: 不该打扰用户
    assert client.post(f"/api/open?path={src}").status_code == 200

    copy = src.parent / "copy.pdf"
    copy.write_bytes(src.read_bytes())
    dup = client.post(f"/api/open?path={copy}")
    assert dup.status_code == 409
    assert dup.json()["existing"]["name"] == "orig.pdf"
    # force 后放行
    assert client.post(f"/api/open?path={copy}&force=1").status_code == 200


def test_different_content_is_not_flagged(client, make_pdf):
    """内容不同就不能误报 —— 这是零误报承诺的底线。"""
    a = make_pdf("a.pdf", text="First paper content")
    b = make_pdf("b.pdf", text="Totally different paper")
    assert client.post(f"/api/open?path={a}").status_code == 200
    assert client.post(f"/api/open?path={b}").status_code == 200

def test_thumbnail_renders_caches_and_rejects_foreign_paths(client, make_pdf, tmp_path):
    """封面缩略图: 只认文库内的 PDF, 结果落盘缓存。"""
    from pdfread.paths import cache_dir

    src = make_pdf("cover.pdf")
    opened = client.post(f"/api/open?path={src}")
    assert opened.status_code == 200
    lib_id = opened.json()["lib"]

    r = client.get(f"/api/thumb/{lib_id}.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    cached = list((cache_dir() / "thumbs").glob("*.png"))
    assert len(cached) == 1

    # 第二次走缓存: 不再新增文件
    assert client.get(f"/api/thumb/{lib_id}.png").status_code == 200
    assert len(list((cache_dir() / "thumbs").glob("*.png"))) == 1

    # 不在文库里的 id 一律拒绝(不能借此探测任意路径)
    assert client.get("/api/thumb/999999.png").status_code == 404


def test_thumbnail_skips_non_pdf_and_missing_files(client, tmp_path):
    """EPUB/TXT 没有可渲染版面, 文件消失也不能 500 —— 前端退回占位。"""
    from pdfread.library import Library
    from pdfread.paths import config_dir

    lib = Library(str(config_dir() / "library.db"))
    txt = tmp_path / "note.txt"
    txt.write_text("hello", encoding="utf-8")
    txt_id = lib.upsert_document(str(txt), "note.txt")
    gone_id = lib.upsert_document(str(tmp_path / "gone.pdf"), "gone.pdf")
    lib.close()

    assert client.get(f"/api/thumb/{txt_id}.png").status_code == 404
    assert client.get(f"/api/thumb/{gone_id}.png").status_code == 404

def test_qa_sessions_persist_and_clip(tmp_path):
    """问答会话落库: 按文档隔离、超限裁剪、脏数据过滤。"""
    from pdfread.library import Library

    lib = Library(str(tmp_path / "library.db"))
    a = lib.upsert_document("/tmp/a.pdf", "a.pdf")
    b = lib.upsert_document("/tmp/b.pdf", "b.pdf")

    sid = lib.save_qa_session(a, None, [{"role": "user", "content": "问题"}], "问题")
    assert sid > 0
    # 同一会话再存是更新而不是新增
    lib.save_qa_session(a, sid, [{"role": "user", "content": "问题"},
                                 {"role": "assistant", "content": "回答"}], "问题")
    rows = lib.list_qa_sessions(a)
    assert len(rows) == 1 and len(rows[0]["hist"]) == 2

    # 按文档隔离
    assert lib.list_qa_sessions(b) == []

    # 只认 user/assistant, 其余角色(如 system)丢弃
    lib.save_qa_session(b, None, [{"role": "system", "content": "注入"},
                                  {"role": "user", "content": "正常"}], "x")
    assert [m["role"] for m in lib.list_qa_sessions(b)[0]["hist"]] == ["user"]

    # 单条消息超长截断
    lib.save_qa_session(b, None, [{"role": "user", "content": "x" * 50000}], "long")
    assert len(lib.list_qa_sessions(b)[-1]["hist"][0]["content"]) == lib.MAX_QA_CHARS

    lib.delete_qa_session(a, sid)
    assert lib.list_qa_sessions(a) == []
    lib.close()


def test_qa_sessions_cap_and_cascade(tmp_path):
    """会话数超上限丢最旧的; 文档移除时会话随外键级联删除。"""
    from pdfread.library import Library

    lib = Library(str(tmp_path / "library.db"))
    doc = lib.upsert_document("/tmp/c.pdf", "c.pdf")
    for i in range(lib.MAX_QA_SESSIONS + 5):
        lib.save_qa_session(doc, None, [{"role": "user", "content": f"q{i}"}], f"q{i}")
    rows = lib.list_qa_sessions(doc)
    assert len(rows) == lib.MAX_QA_SESSIONS
    assert rows[-1]["hist"][0]["content"] == f"q{lib.MAX_QA_SESSIONS + 4}"   # 留的是最新的

    lib.remove_document(doc)
    assert lib.list_qa_sessions(doc) == []
    lib.close()


def test_qa_session_endpoints(client, make_pdf):
    """API 层: 未入库的文档只读不写, 入库后可增删查。"""
    src = make_pdf("qa.pdf")
    opened = client.post(f"/api/open?path={src}")
    lib_id = opened.json()["lib"]

    # 未入库(lib=0): 读返回空, 写被拒绝 —— 问答本身仍可用, 只是不持久化
    assert client.get("/api/qa/sessions?lib=0").json() == {"sessions": []}
    assert client.post("/api/qa/sessions", json={"lib": 0, "hist": []}).status_code == 400
    # hist 必须是数组
    assert client.post("/api/qa/sessions",
                       json={"lib": lib_id, "hist": "oops"}).status_code == 400

    r = client.post("/api/qa/sessions", json={
        "lib": lib_id, "hist": [{"role": "user", "content": "问"}], "title": "问"})
    assert r.status_code == 200
    sid = r.json()["id"]

    got = client.get(f"/api/qa/sessions?lib={lib_id}").json()["sessions"]
    assert len(got) == 1 and got[0]["id"] == sid

    assert client.post("/api/qa/sessions/delete",
                       json={"lib": lib_id, "id": sid}).status_code == 200
    assert client.get(f"/api/qa/sessions?lib={lib_id}").json()["sessions"] == []


# ---------- 问答历史裁剪 / 用量 / 估算 ----------

def test_clean_history_trims_instead_of_rejecting():
    msgs = []
    for i in range(30):
        msgs.append({"role": "user", "content": f"问{i}"})
        msgs.append({"role": "assistant", "content": f"答{i}"})
    clean, dropped = server._clean_history(msgs)
    assert len(clean) <= server.HIST_MAX_MSGS and dropped == 60 - len(clean)
    assert clean[0]["role"] == "user"       # 首条必须是 user
    assert clean[-1]["content"] == "答29"    # 保留的是最近的


def test_clean_history_truncates_long_message_and_merges_roles():
    long = "长" * (server.HIST_MSG_CHARS + 500)
    clean, _ = server._clean_history([
        {"role": "assistant", "content": "开头孤立的回答"},
        {"role": "user", "content": "问1"},
        {"role": "user", "content": "问2"},
        {"role": "assistant", "content": long},
        {"role": "system", "content": "注入"},
        {"role": "assistant", "content": "   "},
    ])
    assert [m["role"] for m in clean] == ["user", "assistant"]
    assert "问1" in clean[0]["content"] and "问2" in clean[0]["content"]
    # 超长回答被截断保留, 而不是整条丢掉
    assert clean[1]["content"].startswith("长长长") and "已截断" in clean[1]["content"]


def test_clean_history_respects_total_budget():
    big = "x" * server.HIST_MSG_CHARS
    msgs = []
    for _ in range(10):
        msgs += [{"role": "user", "content": big}, {"role": "assistant", "content": big}]
    clean, _ = server._clean_history(msgs)
    assert sum(len(m["content"]) for m in clean) <= server.HIST_BUDGET + 100
    assert clean[0]["role"] == "user"


def test_long_history_is_accepted_and_noted(client, make_pdf, monkeypatch):
    """回归: 历史超过 20 条曾直接 400, 长对话从此无法继续提问。"""
    doc = opened(client, make_pdf("hist.pdf", "History trimming test."))
    seen = {}

    async def fake_stream(self, question, context, history):
        seen["history"] = history
        self.usage = {"prompt_tokens": 1000, "completion_tokens": 50}
        yield "好"

    monkeypatch.setattr(server.Translator, "ask_stream", fake_stream)
    hist = []
    for i in range(25):
        hist += [{"role": "user", "content": f"q{i}"},
                 {"role": "assistant", "content": f"a{i}"}]
    r = client.post("/api/ask-stream", json={
        "doc": doc["doc"], "question": "继续", "history": hist})
    assert r.status_code == 200
    assert len(seen["history"]) <= server.HIST_MAX_MSGS
    assert "event: note" in r.text and "未带入" in r.text
    # 用量事件带上窗口大小, 且在 done 之前
    assert "event: usage" in r.text
    assert r.text.index("event: usage") < r.text.index("event: done")
    assert '"prompt_tokens": 1000' in r.text

    assert client.post("/api/ask-stream", json={
        "doc": doc["doc"], "question": "x", "history": "oops"}).status_code == 400


def test_no_usage_event_when_provider_returns_none(client, make_pdf, monkeypatch):
    doc = opened(client, make_pdf("nousage.pdf", "No usage here."))

    async def fake_stream(self, question, context, history):
        yield "好"

    monkeypatch.setattr(server.Translator, "ask_stream", fake_stream)
    r = client.post("/api/ask-stream", json={"doc": doc["doc"], "question": "q"})
    assert r.status_code == 200 and "event: usage" not in r.text


def test_qa_context_estimate(client, make_pdf):
    doc = opened(client, make_pdf("ctx.pdf", "Context estimate text. " * 50))
    r = client.post("/api/qa/context", json={"doc": doc["doc"], "history": []})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["tokens"] > 0 and "window" in d
    # 历史越长估算越大; 联网模式含工具定义, 也更大
    r2 = client.post("/api/qa/context", json={
        "doc": doc["doc"],
        "history": [{"role": "user", "content": "问" * 3000},
                    {"role": "assistant", "content": "答" * 3000}]})
    assert r2.json()["tokens"] > d["tokens"]
    r3 = client.post("/api/qa/context", json={"doc": doc["doc"], "history": [], "agent": True})
    assert r3.json()["tokens"] > d["tokens"]
    assert client.post("/api/qa/context", json={
        "doc": doc["doc"], "history": "x"}).status_code == 400
    assert client.post("/api/qa/context", json={
        "doc": "nope", "history": []}).status_code == 410


# ---------- 划线颜色 ----------

def test_highlight_color_roundtrip_and_recolor(client, make_pdf):
    doc = opened(client, make_pdf("hlc.pdf", "Highlight colors."))
    rects = [[10, 10, 60, 24]]
    r = client.post("/api/highlights", json={
        "doc": doc["doc"], "page": 1, "rects": rects, "color": "green"})
    assert r.status_code == 200 and r.json()["color"] == "green"
    hid = r.json()["id"]
    # 非法颜色回落黄色, 不报错
    r2 = client.post("/api/highlights", json={
        "doc": doc["doc"], "page": 1, "rects": rects, "color": "javascript:x"})
    assert r2.json()["color"] == "yellow"

    # 改色
    assert client.post("/api/highlights/color",
                       json={"id": hid, "color": "pink"}).status_code == 200
    items = client.get("/api/highlights", params={"doc": doc["doc"]}).json()["items"]
    assert {i["id"]: i["color"] for i in items}[hid] == "pink"

    # 非法颜色 400, 不存在的划线 404
    assert client.post("/api/highlights/color",
                       json={"id": hid, "color": "red"}).status_code == 400
    assert client.post("/api/highlights/color",
                       json={"id": 99999, "color": "blue"}).status_code == 404


def test_qa_save_after_document_removed_is_404(client, make_pdf):
    """回归: 文档移出文库后旧标签页仍会自动保存, INSERT 撞外键抛
    IntegrityError -> 500。应是可读的 404。"""
    doc = opened(client, make_pdf("gone.pdf", "Will be removed."))
    lib = doc["lib"]
    r = client.post("/api/qa/sessions", json={
        "lib": lib, "hist": [{"role": "user", "content": "在吗"}], "title": "t"})
    assert r.status_code == 200
    client.post("/api/library/documents/remove", json={"id": lib})

    r = client.post("/api/qa/sessions", json={
        "lib": lib, "hist": [{"role": "user", "content": "还在吗"}], "title": "t"})
    assert r.status_code == 404 and "移除" in r.json()["detail"]
    # 非整数入参也不该 500
    assert client.post("/api/qa/sessions", json={
        "lib": "x", "hist": []}).status_code == 400


def test_thumb_caps_pixels_for_extreme_pages(tmp_path):
    """回归: zoom 下限 0.05 会把超宽页面反向放大, 高瘦页面吃满 3.0 上限。"""
    import pymupdf
    from pdfread.pdfworker import _THUMB_MAX_PIXELS, render_thumb

    for w, h in ((612, 792), (200000, 500), (50, 200000)):
        path = tmp_path / f"p{w}x{h}.pdf"
        d = pymupdf.open()
        d.new_page(width=w, height=h)
        d.save(str(path))
        d.close()
        pm = pymupdf.Pixmap(render_thumb(str(path)))
        assert pm.width * pm.height <= _THUMB_MAX_PIXELS * 1.02
        assert pm.width >= 1 and pm.height >= 1


# ---------- 文库文档重命名 ----------

def test_rename_document(client, make_pdf):
    doc = opened(client, make_pdf("rn.pdf", "Rename me."))
    lib = doc["lib"]

    r = client.post("/api/library/documents/rename",
                    json={"id": lib, "title": "我的论文"})
    assert r.status_code == 200
    docs = client.get("/api/library").json()["documents"]
    assert docs[0]["title"] == "我的论文"

    # 重命名后标题锁定: 再次打开同一文件, 元数据标题不覆盖
    client.post("/api/library/open", json={"id": lib})
    docs = client.get("/api/library").json()["documents"]
    assert docs[0]["title"] == "我的论文"

    # 清空则解锁, 并立即恢复元数据标题(make_pdf 把标题设成文件名)
    client.post("/api/library/documents/rename", json={"id": lib, "title": ""})
    docs = client.get("/api/library").json()["documents"]
    assert docs[0]["title"] == "rn.pdf"

    # 不存在的文档 400, 非法类型 400
    assert client.post("/api/library/documents/rename",
                       json={"id": 99999, "title": "x"}).status_code == 400
    assert client.post("/api/library/documents/rename",
                       json={"id": lib, "title": 42}).status_code == 400


def test_rename_updates_open_tabs_and_survives_reopen(client, make_pdf):
    """回归: 重命名只改了文库库表, 标签栏/标题栏取的是内存里的 PDF 元数据标题,
    所以已打开的标签依旧显示旧名, 连重新打开也会退回元数据标题。"""
    doc = opened(client, make_pdf("meta.pdf", "Title sync."))
    did, lib = doc["doc"], doc["lib"]
    assert doc["title"] == "meta.pdf"            # 元数据标题

    r = client.post("/api/library/documents/rename",
                    json={"id": lib, "title": "我的名字"})
    assert r.status_code == 200
    # 响应里带上已打开文档的新标题, 前端据此刷新标签栏
    assert r.json()["docs"] == {did: "我的名字"}
    assert client.get("/api/info", params={"doc": did}).json()["title"] == "我的名字"
    assert {d["id"]: d["title"] for d in client.get("/api/docs").json()["docs"]} \
        == {did: "我的名字"}

    # 已打开的文档再从文库激活: 标题仍是自定义名
    assert client.post("/api/library/open", json={"id": lib}).json()["title"] == "我的名字"
    # 关闭后重新解析打开: 被锁定的自定义名覆盖元数据标题
    client.post("/api/docs/close", json={"id": did})
    assert client.post("/api/library/open", json={"id": lib}).json()["title"] == "我的名字"

    # 清空 -> 立即回退到元数据标题(库里的也恢复, 不用等下次打开)
    r = client.post("/api/library/documents/rename", json={"id": lib, "title": ""})
    [(new_id, shown)] = r.json()["docs"].items()
    assert shown == "meta.pdf"
    assert client.get("/api/library").json()["documents"][0]["title"] == "meta.pdf"
