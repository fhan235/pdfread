"""TXT 格式: 解析单元测试 + 端到端打开。"""

import pytest

from pdfread.txt import inspect_txt

from test_library import opened


def _write(tmp_path, name, text, encoding="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(encoding))
    return p


def test_blank_line_paragraphs_and_chapters(tmp_path):
    text = ("第一章 开始\n\n第一段内容。\n折行继续。\n\n第二段。\n\n"
            "第二章 转折\n\n另一章的内容。\n")
    d = inspect_txt(str(_write(tmp_path, "novel.txt", text)))
    assert d["fmt"] == "txt"
    assert [t[1] for t in d["toc"]] == ["第一章 开始", "第二章 转折"]
    # 第一章: heading + 合并段(折行拼接) + 第二段
    first = d["pages"][0]
    assert first[0].kind == "heading"
    assert first[1].text == "第一段内容。折行继续。"
    assert first[2].text == "第二段。"
    assert "<h2>第一章 开始</h2>" in d["html"][0]


def test_line_per_paragraph_mode(tmp_path):
    # 中文网文常见: 每行一段, 几乎无空行
    text = "\n".join(["第一章 风起"] + [f"第{i}句正文。" for i in range(30)])
    d = inspect_txt(str(_write(tmp_path, "web.txt", text)))
    assert d["toc"][0][1] == "第一章 风起"
    body = [p.text for p in d["pages"][0] if p.kind == "body"]
    assert body[0] == "第0句正文。"
    assert len(body) == 30


def test_gbk_encoding(tmp_path):
    d = inspect_txt(str(_write(tmp_path, "gbk.txt", "第一章 编码\n\n中文内容。\n",
                               encoding="gb18030")))
    assert d["pages"][0][0].text == "第一章 编码"


def test_no_chapters_chunked_by_chars(tmp_path):
    d = inspect_txt(str(_write(tmp_path, "plain.txt",
                               "无章节文本。" * 4000)))  # ~2.4万字, 空行分段一整段
    assert d["toc"] == []
    assert len(d["pages"]) >= 2          # 按字符预算切成多页


def test_empty_txt_rejected(tmp_path):
    with pytest.raises(ValueError, match="可读内容"):
        inspect_txt(str(_write(tmp_path, "empty.txt", "   \n\n  ")))


def test_open_txt_end_to_end(client, tmp_path):
    doc = opened(client, _write(tmp_path, "book.txt",
                                "第一章 测试\n\n你好世界。\n\n再见。\n"))
    assert doc["fmt"] == "txt"
    assert doc["pages"] == 1
    assert doc["lib"]
    r = client.get(f"/api/chapter/1?doc={doc['doc']}")
    assert r.status_code == 200 and "你好世界。" in r.text
    # TXT 不支持划线词坐标
    r = client.get(f"/api/words/1?doc={doc['doc']}")
    assert r.status_code == 400


def test_decode_prefers_big5_over_gb18030_for_traditional(tmp_path):
    """回归: Big5 正文曾被 gb18030 "成功"解码成乱码(第一章 風起雲湧 -> 材彻 癬冻撮)。

    GB18030 的字节空间几乎覆盖 Big5, 只按顺序试解码的话 big5 永远轮不到,
    必须对候选打分。
    """
    from pdfread.txt import _decode

    trad = ("台北的夜晚總是熱鬧非凡，街道上行人絡繹不絕。"
            "他說：「明天我們一起去看電影吧。」她點了點頭，臉上露出淺淺的微笑。")
    assert _decode(trad.encode("big5")) == trad

    simp = ("北京的夜晚总是热闹非凡，街道上行人络绎不绝。"
            "他说：“明天我们一起去看电影吧。”她点了点头，脸上露出浅浅的微笑。")
    assert _decode(simp.encode("gb18030")) == simp

    # GB18030 里的繁体字(big5 解不了)仍走 gb18030
    gb_trad = "繁體字也能用 GB18030 編碼儲存，這種情況並不少見。"
    assert _decode(gb_trad.encode("gb18030")) == gb_trad

    assert _decode("UTF-8 文本".encode()) == "UTF-8 文本"
    assert _decode("\ufeffBOM 文本".encode()) == "BOM 文本"
    # 截断的 UTF-16 不再直接抛异常
    assert isinstance(_decode("测试内容".encode("utf-16")[:-1]), str)
