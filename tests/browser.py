"""Run explicitly with a Playwright interpreter. The server uses PDFREAD_TEST_PYTHON."""

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def check(tab, root):
    def shot(name):
        if os.environ.get("PDFREAD_SCREENSHOTS"):
            tab.screenshot(path=str(Path(os.environ["PDFREAD_SCREENSHOTS"]) / (name + ".png")))

    def jump(n):
        tab.fill("#jumpTo", str(n))
        tab.press("#jumpTo", "Enter")

    def active(n):
        tab.wait_for_function(f"currentPage()==={n}")

    def click(css):
        tab.locator(css).first.click()

    def run(mode):
        click("#runMenu summary")
        click(f"[data-run='{mode}']")

    def toggle_translation():
        click("header details:has(#btnPane) summary")
        click("#btnPane")
        tab.wait_for_function("curTab().viewport?.width === left.clientWidth")

    def check_zoom():
        image = tab.locator("#L20 .imgwrap img")
        width = image.bounding_box()["width"]
        click("header details:has(#zoomIn) summary")
        click("#zoomIn")
        expect(tab.locator("#zoomVal")).to_have_text("110%")
        assert abs(image.bounding_box()["width"] - width * 1.1) < 1
        tab.press("#zoomRange", "End")
        expect(tab.locator("#zoomVal")).to_have_text("500%")
        assert abs(image.bounding_box()["width"] - width * 5) < 1
        assert tab.evaluate("left.scrollWidth > left.clientWidth && left.scrollLeft > 0")
        active(20)
        click("#zoomVal")
        assert abs(image.bounding_box()["width"] - width) < 1
        click("header details:has(#zoomIn) summary")
        active(20)

    def source_point(page):
        # Use extracted line bounds since the PDF text layer consists of SVG paths.
        return tab.evaluate(
            """page => {
          const wrap=document.querySelector('#L'+page+' .imgwrap').getBoundingClientRect();
          const [w,h]=INFO.sizes[page-1];
          const [,x,y,x1,y1]=curTab().anchors[page+'-1'].rects[0];
          return [wrap.x+(x+x1)*wrap.width/(2*w),wrap.y+(y+y1)*wrap.height/(2*h)];
        }""",
            page,
        )

    def check_inactive(page):
        point = source_point(page)
        tab.mouse.move(*point)
        expect(tab.locator(".alignedBox, #right .aligned")).to_have_count(0)
        tab.mouse.click(*point)
        expect(tab.locator(".alignedBox, #right .aligned")).to_have_count(0)
        expect(tab.locator("#anchorTools")).to_be_hidden()
        assert tab.evaluate("!curTab().locked")

    tab.wait_for_function("!!curTab()?.index")
    shot("start")
    # Double-click selects a word. The edit-first path must not call the model until submitted.
    calls = []
    tab.on("request", lambda r: calls.append(r.post_data_json) if r.url.endswith("/api/translate-text") else None)
    x, y = tab.evaluate("""async () => {
      const word = (await ensureWords(1, INFO.doc)).find(w => w[4] === 'Trial');
      const r = document.querySelector('#L1 .imgwrap').getBoundingClientRect();
      const [w,h] = INFO.sizes[0];
      return [r.left + (word[0]+word[2])*r.width/(2*w), r.top + (word[1]+word[3])*r.height/(2*h)];
    }""")
    tab.mouse.dblclick(x, y)
    click("#hlEditTr")
    source_field = tab.locator("#trSource")
    expect(source_field).to_have_value("Trial")
    source_field.fill("  ")
    expect(tab.locator("#trSubmit")).to_be_disabled()
    click("#trReset")
    expect(source_field).to_have_value("Trial")
    assert not calls
    source_field.fill("Trial 1")
    source_field.press("Control+Enter")
    expect(tab.locator("#trSave")).to_be_visible()
    assert [r["text"] for r in calls] == ["Trial 1"]
    source_field.fill("Trial 2")
    expect(tab.locator("#trSave")).to_be_hidden()
    click("#trSubmit")
    expect(tab.locator("#trSave")).to_be_visible()
    with tab.expect_response("**/api/highlights") as saved:
        click("#trSave")
    excerpt = saved.value.json()
    assert excerpt["original"] == "Trial 2" and excerpt["translation"]
    expect(tab.locator("#trPop")).to_be_hidden()
    click("#L1 .plink")
    click("#linkBack")
    active(1)
    jump(20)
    active(20)
    tab.wait_for_timeout(760)
    tab.reload()
    tab.wait_for_function("!!curTab()?.index")
    active(20)
    for w in [980, 1280]:
        tab.set_viewport_size({"width": w, "height": 800})
        tab.wait_for_timeout(150)
        active(20)
    check_zoom()
    toggle_translation()
    check_zoom()
    tab.keyboard.press("F11")
    tab.wait_for_function("document.fullscreenElement === document.documentElement")
    tab.keyboard.press("F11")
    tab.wait_for_function("!document.fullscreenElement")
    active(20)
    toggle_translation()
    # A diagram under the mouse should stay there during Ctrl+wheel zoom.
    x, y = source_point(20)
    tab.mouse.move(x, y)
    tab.evaluate(
        """([x, y]) => document.elementFromPoint(x,y).dispatchEvent(
      new WheelEvent('wheel', {bubbles:true, cancelable:true, ctrlKey:true,
                               clientX:x, clientY:y, deltaY:-1000}))""",
        [x, y],
    )
    expect(tab.locator("#zoomVal")).to_have_text("300%")
    x2, y2 = source_point(20)
    assert abs(x2 - x) < 2 and abs(y2 - y) < 2
    click("header details:has(#zoomIn) summary")
    click("#zoomVal")
    click("header details:has(#zoomIn) summary")
    jump(20)
    active(20)
    click("#btnQA")
    tab.wait_for_timeout(200)
    active(20)
    click("#btnQA")
    active(20)
    tab.wait_for_function("curTab().viewport?.width === left.clientWidth")
    check_inactive(20)
    run("page")
    tab.wait_for_selector("#R20 .para")
    active(20)
    jump(19)
    active(19)
    check_inactive(19)
    jump(20)
    active(20)
    # Simulate a failed paragraph among successful translations without changing the cache.
    tab.evaluate("""() => renderPage(20, curTab().translated[20].map(p =>
      p.idx === 1 ? {...p, status: 'failed', dst: '译文不可用'} : p
    ))""")
    check_inactive(20)
    click("#R20 .para.err")
    expect(tab.locator(".alignedBox, #right .aligned")).to_have_count(0)
    expect(tab.locator("#anchorTools")).to_be_hidden()
    tab.reload()
    tab.wait_for_selector("#R20 .para")
    active(20)
    click("#R20 .para")
    tab.wait_for_selector("#L20 .alignedBox")
    toggle_translation()
    expect(tab.locator("#right")).to_be_hidden()
    check_inactive(20)
    toggle_translation()
    expect(tab.locator("#right")).to_be_visible()
    expect(tab.locator(".alignedBox")).to_have_count(0)
    click("#R20 .para")
    tab.wait_for_selector("#L20 .alignedBox")
    click("#explain")
    expect(tab.locator("#studyResult")).to_contain_text("示例解释")
    click("#studyClose")
    click("#dismissPara")
    run("smart")
    tab.wait_for_function("!curTab().running && curTab().smart && !!curTab().translated[22]")
    assert tab.evaluate("Object.keys(curTab().translated).length===3")
    jump(21)
    tab.wait_for_function("!curTab().running && !!curTab().translated[23]")
    assert tab.evaluate("!curTab().translated[24]")
    click("#btnRun")
    jump(20)
    point = source_point(20)
    tab.mouse.move(*point)
    expect(tab.locator("#L20 .alignedBox").first).to_be_visible()
    tab.mouse.click(*point)
    expect(tab.locator('#R20 [data-anchor="20-1"]')).to_have_class(re.compile("aligned"))
    click("#dismissPara")
    click("#R20 .para:nth-of-type(4)")
    tab.wait_for_timeout(350)
    source = tab.locator("#L20 .alignedBox").first.bounding_box()
    target = tab.locator("#R20 .aligned").bounding_box()
    assert abs(source["y"] - target["y"]) < 24
    shot("reading")
    click("#clipPara")
    tab.fill("#field-note", "保留方法差异，复现时核对两组的采样预算。")
    click("#noteAi")
    tab.wait_for_function("document.querySelector('#field-explanation').value.includes('示例解释')")
    click("#saveNote")
    tab.wait_for_selector(".noteCard")
    shot("notes")
    with tab.expect_download() as download:
        click("#notesExport")
    assert "保留方法差异" in download.value.path().read_text()
    click("#studyClose")
    click("#dismissPara")
    tab.keyboard.press("Control+f")
    tab.select_option("#findScope", "dst")
    tab.fill("#findText", "固定预算")
    expect(tab.locator("#findCount")).to_contain_text("译文")
    click("#findNext")
    click("#findPrev")
    tab.select_option("#findScope", "src")
    tab.fill("#findText", "Trial 13_2")
    expect(tab.locator("#findCount")).to_contain_text("13 页")
    active(13)
    expect(tab.locator(".alignedBox")).to_have_count(0)
    click("#findClose")
    click("#btnQA")
    tab.fill("#qaIn", "请解释试验")
    click("#qaSend")
    tab.wait_for_selector(".refChip")
    expect(tab.locator(".unverified")).to_have_count(1)
    click(".refChip")
    active(1)
    shot("question")
    click("#btnQA")
    click("#btnCrop")
    tab.wait_for_function("curTab().viewport.width===left.clientWidth")
    b = tab.locator("#L1 .imgwrap").bounding_box()
    tab.mouse.move(b["x"] + 58, b["y"] + 112)
    tab.mouse.down()
    tab.mouse.move(b["x"] + 340, b["y"] + 200, steps=8)
    tab.mouse.up()
    click("#sendCrop")
    expect(tab.locator("#cropAnswer")).to_contain_text("区域解读成功")
    click("#studyClose")
    run("full")
    tab.wait_for_function("curTab().running")
    click("#btnRun")
    expect(tab.locator("#btnRun")).to_have_text("继续翻译")
    click("#btnRun")
    tab.set_input_files("#pkFile", str(root / "Compare.pdf"))
    tab.wait_for_function("tabs.length===2 && INFO.name==='Compare.pdf'")
    assert tab.evaluate("tabs[0].running")
    click(".endMenu summary")
    click("#btnCompare")
    click(".paperChoice input")
    click("#prepareComparison")
    click("#qaSend")
    tab.wait_for_selector(".refChip")
    expect(tab.locator(".refChip")).to_have_count(2)
    click(".refChip:last-of-type")
    tab.wait_for_function("INFO.name==='Paper.pdf'")
    click("#btnQA")
    tab.wait_for_function("!curTab().running", timeout=20000)
    assert tab.evaluate("Object.keys(curTab().translated).length===24")
    jump(20)
    click("#R20 .para:nth-of-type(2)")
    tab.wait_for_timeout(350)
    shot("translated")
    click(".endMenu summary")
    click("#btnTerms")
    click("#termAuto")
    click("#termChoices button")
    click("#termSave")
    tab.wait_for_selector("#termList button")
    click("#studyClose")
    shot("final")
    # Save two real library-backed tabs before closing them and exercise a simulated restart.
    jump(20)
    active(20)
    session = tab.evaluate("""() => {
      setZoom(2.3); left.scrollLeft=110;
      document.querySelector("#qaIn").value="未发送的问题";
      curTab().pending=[21,22];
      return readingSession();
    }""")
    assert len(session["tabs"]) == 2
    click("#tabbar .tab.on .x")
    tab.wait_for_function("tabs.length===1 && INFO.name==='Compare.pdf'")
    click(".endMenu summary")
    click("#btnCloseDoc")
    tab.wait_for_function("!tabs.length && !INFO")
    expect(tab.locator("#qaList .refChip")).to_have_count(0)

    # This fixture never downloads or executes an installer.
    applied = []

    def mock_updater(route):
        path = route.request.url.split("/api/update/")[-1].split("?")[0]
        if path == "check":
            route.fulfill(
                json={
                    "current": "1.6.0",
                    "latest": "1.6.2",
                    "newer": True,
                    "platform": "macos-arm64",
                    "asset_url": "mock",
                    "size": 50100000,
                    "history": [
                        {"version": "1.6.2", "notes": "- 优化阅读体验"},
                        {"version": "1.6.1", "notes": "- 修复缩放问题"},
                    ],
                }
            )
        elif path == "startup":
            route.fulfill(
                json={
                    "current": "1.6.0",
                    "prefs": {
                        "check": False,
                        "restore": True,
                        "retry": True,
                        "rollback": True,
                        "hours": 24,
                        "remind": 0,
                    },
                    "session": session,
                    "last": 0,
                }
            )
        elif path == "download":
            route.fulfill(json={"version": "1.6.2", "size": 50100000, "path": "test.zip"})
        elif path == "exit":
            route.fulfill(json={"armed": bool(route.request.post_data_json.get("version"))})
        elif path == "apply":
            applied.append(route.request.post_data_json)
            route.fulfill(json={"install_dir": "mock", "log": "mock"})
        else:
            route.fulfill(json={"ok": True})

    tab.route("**/api/update/**", mock_updater)
    tab.reload()
    tab.wait_for_function("tabs.length===2 && INFO?.name==='Paper.pdf' && !!curTab()?.index")
    active(20)
    assert tab.evaluate("left.scrollLeft===110 && prefs.zoom===2.3 && !curTab().running")
    expect(tab.locator("#qaIn")).to_have_value("未发送的问题")
    expect(tab.locator("#btnRun")).to_have_text("继续翻译")
    click("#btnCfg")
    click("#btnCheckUpd")
    expect(tab.locator("#updNotes")).to_contain_text("修复缩放问题")
    shot("update")
    tab.once("dialog", lambda dialog: dialog.dismiss())
    click("#updApply")
    expect(tab.locator("#updTitle")).to_have_text("更新已就绪")
    click("#updExit")
    expect(tab.locator("#btnUpdate")).to_have_text("退出时更新")
    click("#updCancel")
    tab.evaluate("qaBusy=true")
    click("#updApply")
    expect(tab.locator("#updHint")).to_contain_text("AI")
    assert not applied
    click("#updCancel")
    tab.evaluate("qaBusy=false")
    tab.once("dialog", lambda dialog: dialog.accept())
    click("#updApply")
    expect(tab.locator("#bye")).to_be_visible()
    assert applied[0]["session"]["tabs"][0]["pending"] == [21, 22]
    assert applied[0]["version"] == "1.6.2" and applied[0]["restart"]


def main():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        api = subprocess.Popen(
            [
                os.environ.get("PDFREAD_TEST_PYTHON", sys.executable),
                str(Path(__file__).with_name("browser_server.py")),
                folder,
            ]
        )
        try:
            for _ in range(150):
                if api.poll() is not None:
                    raise RuntimeError("server exited")
                try:
                    url = "http://127.0.0.1:" + (root / "port").read_text()
                    with urlopen(url + "/api/docs", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("server timeout")
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.set_default_timeout(6000)
                errors = []
                page.on("pageerror", lambda e: (errors.append(str(e)), print("JS error", e)))
                page.route(
                    "**/*",
                    lambda r: (
                        r.continue_()
                        if r.request.url.startswith(url + "/") and "/api/update/" not in r.request.url
                        else r.abort()
                    ),
                )
                page.goto(url)
                try:
                    check(page, root)
                    assert not errors, errors
                finally:
                    if os.environ.get("PDFREAD_SCREENSHOTS"):
                        page.screenshot(path=str(Path(os.environ["PDFREAD_SCREENSHOTS"]) / "last.png"))
                    browser.close()
                print("Playwright reading flow passed")
        finally:
            (root / "stop").touch()
            try:
                api.wait(timeout=8)
            except subprocess.TimeoutExpired:
                api.terminate()
                api.wait(timeout=5)


if __name__ == "__main__":
    main()
