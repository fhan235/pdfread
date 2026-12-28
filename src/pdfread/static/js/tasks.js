/* 每个标签持有自己的翻译结果和 SSE。网络回调只更新所属标签。 */
function currentPage() {
  const p = left.clientWidth ? topPage(left) : topPage(right);
  return p?.n || INFO?.progress || 1;
}
function sectionRange(info, page) {
  const entries = (info.toc || []).filter((x) => x[2] > 0).sort((a, b) => a[2] - b[2]);
  if (!entries.length) return [page, page];
  const current = entries.filter((x) => x[2] <= page).pop();
  const next = entries.find((x) => x[2] > page && (!current || x[0] <= current[0]));
  return [current?.[2] || 1, (next?.[2] || info.pages + 1) - 1];
}
function rangePages(a, b) {
  return Array.from({ length: b - a + 1 }, (_, i) => a + i);
}
function quickPages(t) {
  const pages = new Set([1]);
  let inside = false;
  for (let n = 1; n <= t.info.pages; n++) {
    for (const p of t.index?.[n - 1] || []) {
      if (p.kind !== "heading") continue;
      if (/abstract|introduction|conclusion|摘要|引言|结论/i.test(p.src)) inside = true;
      else inside = false;
      if (inside) pages.add(n);
    }
    if (inside) pages.add(n);
  }
  for (const [, name, n] of t.info.toc || []) {
    if (/abstract|introduction|conclusion|摘要|引言|结论/i.test(name))
      rangePages(...sectionRange(t.info, n)).forEach((k) => pages.add(k));
  }
  return [...pages].sort((a, b) => a - b);
}

function initReading(t) {
  t.translated = {};
  t.polished = {};
  t.view = "pages";
  t.pending = [];
  t.smart = false;
  t.message = "";
  t.index = null;
  t.selection = null;
  t.hoverKey = null;
  t.viewport = null;
  t.anchors = {};
  t.lineMap = {};
  t.locked = null;
  t.loading = null;
  t.running = false;
  t.job = null;
  t.mode = t.info.fmt === "pdf" ? "smart" : "range";
  t.epoch = (t.epoch || 0) + 1;
}

async function loadReading(t) {
  if (!t.info.doc || t.loading || t.index) return t.loading;
  const epoch = t.epoch;
  t.loading = (async () => {
    try {
      const r = await fetch("/api/reading?doc=" + t.id);
      if (!r.ok) throw new Error(await errText(r));
      const data = await r.json();
      if (!tabs.includes(t) || t.epoch !== epoch) return;
      t.index = data.pages;
      t.index.forEach((items, i) => {
        if (items.some((p) => p.dst) && !t.translated[i + 1]) t.translated[i + 1] = items;
      });
      indexAnchors(t);
      if (curTab() === t) {
        if (!t.job && t.view === "pages") drawTranslations(t);
        if (t.restoreRight && t.rpos) {
          const r = document.getElementById("R" + t.rpos.n);
          if (r) scrollPaneTo(right, r, t.rpos.frac, 0);
          t.restoreRight = false;
        }
        updateStudy(t);
      }
    } catch (e) {
      if (t.epoch === epoch && t === curTab()) $("#runStatus").textContent = "读取原文与缓存失败 • " + e;
    } finally {
      if (epoch === t.epoch) t.loading = null;
    }
  })();
  return t.loading;
}

function completePage(t, n) {
  const items = t.translated[n];
  return !!items && items.every((p) => p.status !== "failed" && (p.needed !== true || !!p.dst));
}
function renderOne(t, n) {
  const box = document.getElementById("R" + n);
  if (!box) return;
  const polished = t.view === "polished";
  const items = (polished ? t.polished : t.translated)[n];
  const waiting = t.job?.remaining.has(n);
  if (items && (!waiting || (!polished && items.some((p) => p.dst)))) {
    renderPage(n, items);
    if (!items.some((p) => p.dst) && t.index?.[n - 1]?.length)
      box.querySelector(".skeleton").textContent = "已按设置跳过";
    return;
  }
  const text = waiting
    ? polished
      ? "润色中…"
      : "翻译中…"
    : polished
      ? "尚未润色"
      : t.pending.includes(n)
        ? "已暂停 · 继续翻译"
        : "翻译此页";
  box.innerHTML =
    `<span class="pgno">${n} / ${t.info.pages}</span><div class="skeleton${waiting ? " loading" : ""}">` +
    (waiting || polished ? text : `<button class="ghost" data-one="${n}">${text}</button>`) +
    "</div>";
}
function drawTranslations(t) {
  if (t !== curTab()) return;
  right.classList.toggle("polish-mode", t.view === "polished");
  const focus = currentPage();
  if (!t.job && !t.pending.length && !Object.keys(t.translated).length && t.view !== "polished") {
    if (t.info.fmt !== "pdf") {
      right.innerHTML = '<div class="empty">选择页码范围后开始翻译</div>';
    } else {
      right.innerHTML = `<div class="readerStart"><h3>从第 ${focus} 页开始</h3>
      <p>${t.info.ready ? "智能翻译会预读后两页，随阅读继续。" : "可以先读原文，翻译前请配置模型。"}</p>
      <button data-mode="smart">智能翻译</button>
      <button class="ghost" data-mode="page">只翻当前页</button>
      <button class="ghost" data-mode="quick">速览论文</button></div>`;
    }
  } else {
    right.innerHTML = rangePages(1, t.info.pages)
      .map((n) => `<div class="pg" id="R${n}"></div>`)
      .join("");
    for (let n = 1; n <= t.info.pages; n++) renderOne(t, n);
    alignRight(focus);
  }
  refreshAnchor(t);
}
function alignRight(n) {
  const box = document.getElementById("R" + n);
  if (box) {
    suppress.right = performance.now() + 300;
    scrollPaneTo(right, box, 0, 6);
  }
}
function showTask(t) {
  if (t !== curTab()) return;
  const job = t.job;
  const polishing = !!job?.polish;
  const labels = {
    smart: "智能翻译",
    quick: "速览论文",
    page: "翻译当前页",
    chapter: "翻译本章",
    range: "翻译范围",
    full: "翻译全文",
  };
  const primary = $("#btnRun");
  primary.textContent = polishing
    ? "停止润色"
    : job || t.smart
      ? "暂停"
      : t.view === "polished"
        ? "返回逐页"
        : t.pending.length
          ? "继续翻译"
          : labels[t.mode] || "翻译";
  primary.title = primary.textContent === "智能翻译" ? "翻译当前页，随阅读预读后两页" : primary.textContent;
  $("#btnPolish").textContent = polishing ? "停止润色" : t.view === "polished" ? "返回逐页" : "全文润色";
  $("#runStatus").textContent = job
    ? `${job.polish ? "润色" : "翻译"} · ${job.total - job.remaining.size} / ${job.total} 页`
    : t.message || "";
  $("#bar > div").style.width = job ? (1 - job.remaining.size / job.total) * 100 + "%" : "0";
}
function cancelTask(t, msg = "已暂停") {
  if (!t) return;
  t.smart = false;
  const job = t.job;
  if (job) {
    job.stream.close();
    if (!job.polish) t.pending = [...new Set([...job.remaining, ...job.failed])];
    t.job = null;
    t.running = false;
  }
  t.message = msg;
  if (t === curTab()) {
    if (job) for (const n of job.remaining) renderOne(t, n);
    showTask(t);
  }
  renderTabs();
}
function startPages(t, numbers, focus, polish = false) {
  if (!numbers.length || t.job) return;
  t.pending = [];
  t.view = polish ? "polished" : "pages";
  if (!polish) t.polished = {};
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  const a = sorted[0],
    b = sorted.at(-1);
  const query = b - a + 1 === sorted.length ? "" : "&only=" + sorted.join(",");
  const url = polish
    ? "/api/polish?doc=" + t.id
    : `/api/translate?doc=${t.id}&start=${a}&end=${b}&focus=${focus}${query}`;
  const stream = new EventSource(url);
  const job = (t.job = { stream, polish, total: sorted.length, remaining: new Set(sorted), failed: [] });
  t.running = true;
  renderTabs();
  showTask(t);
  if (t.smart && right.querySelector(".pg") && !right.classList.contains("polish-mode")) {
    for (const n of sorted) renderOne(t, n);
  } else drawTranslations(t);
  stream.addEventListener("page", (ev) => {
    if (t.job !== job) return;
    const d = JSON.parse(ev.data);
    if (d.doc !== t.id || !job.remaining.delete(d.page)) return;
    const items = d.items || [];
    (polish ? t.polished : t.translated)[d.page] = items;
    if (items.some((x) => x.status === "failed")) job.failed.push(d.page);
    if (t === curTab()) {
      const top = topPage(right);
      renderOne(t, d.page);
      if (t.hoverKey?.startsWith(d.page + "-") || t.selection?.page === d.page) refreshAnchor(t);
      if (top?.n && d.page < top.n) {
        suppress.right = performance.now() + 300;
        scrollPaneTo(right, document.getElementById("R" + top.n), top.frac, 0);
      }
      showTask(t);
    }
  });
  function end(err) {
    if (t.job !== job) return;
    const smart = t.smart && !err && !job.failed.length;
    cancelTask(
      t,
      err ||
        (job.failed.length
          ? `${job.failed.length} 页有失败段落 · 点击继续翻译重试`
          : polish
            ? "润色完成"
            : smart
              ? "智能翻译已开启，滚动继续预读"
              : "翻译完成"),
    );
    t.smart = smart;
    showTask(t);
    if (smart && t === curTab()) smartFollow(t);
  }
  stream.addEventListener("done", () => end(""));
  stream.addEventListener("failure", (ev) => end(JSON.parse(ev.data).message || "任务中断"));
  stream.onerror = () => end("连接中断，请检查模型配置并重试");
}

function smartFollow(t) {
  if (t !== curTab() || !t?.smart || t.job || isShelf()) return;
  const n = currentPage();
  const wanted = rangePages(n, Math.min(n + 2, t.info.pages)).filter((i) => !completePage(t, i));
  if (wanted.length) startPages(t, wanted, n);
}
function run(mode) {
  if (!INFO?.loaded) return openPicker();
  if (!INFO.ready) return openCfg();
  const t = curTab();
  if (t?.job || t?.smart) return cancelTask(t);
  if (t?.view === "polished") return togglePolish();
  const n = t ? currentPage() : 1;
  if (t && mode === "quick" && !t.index) {
    loadReading(t).then(() => {
      if (curTab() === t && t.index) run("quick");
    });
    return;
  }
  mode = typeof mode === "string" ? mode : t?.pending?.length ? "resume" : t?.mode || "range";
  let a = Number($("#pStart").value),
    b = Number($("#pEnd").value) || INFO.pages;
  if (mode === "page") {
    a = b = n;
  }
  if (mode === "full") {
    a = 1;
    b = INFO.pages;
  }
  if (mode === "chapter") {
    if (!INFO.toc?.length) {
      $("#runStatus").textContent = "未识别到章节，请选择当前页或指定范围";
      return;
    }
    [a, b] = sectionRange(INFO, n);
  }
  if (mode === "smart") {
    a = n;
    b = Math.min(n + 2, INFO.pages);
  }
  if (["resume", "quick"].includes(mode)) {
    a = 1;
    b = INFO.pages;
  }
  if (!Number.isInteger(a) || !Number.isInteger(b) || a < 1 || a > b || b > INFO.pages) {
    $("#runStatus").textContent = "请输入有效页码范围";
    return;
  }
  const pages = mode === "resume" ? t.pending : mode === "quick" ? quickPages(t) : rangePages(a, b);
  if (!t) return;
  if (
    mode === "quick" &&
    pages.length > Math.max(3, INFO.pages / 2) &&
    !confirm("速览匹配了 " + pages.length + " 页，继续翻译？")
  )
    return;
  if (["range", "quick"].includes(mode) && !pages.includes(n)) scrollToPage(pages[0], true);
  t.smart = mode === "smart" || (mode === "resume" && t.mode === "smart");
  if (mode !== "resume") t.mode = mode;
  startPages(t, pages, pages.includes(n) ? n : pages[0]);
}
function togglePolish() {
  const t = curTab();
  if (!t) return openPicker();
  if (t.job?.polish) return cancelTask(t, "润色已停止");
  if (t.job) return;
  t.smart = false;
  if (t.view === "polished") {
    t.view = "pages";
    drawTranslations(t);
    showTask(t);
    return;
  }
  if (!INFO.ready) return openCfg();
  if (!Object.keys(t.translated).length) {
    $("#runStatus").textContent = "请先翻译";
    return;
  }
  if (!confirm("对已翻译页面逐页润色，将产生额外模型费用。继续？")) return;
  startPages(t, rangePages(1, t.info.pages), currentPage(), true);
}
right.addEventListener("click", (e) => {
  const t = curTab(),
    b = e.target.closest("[data-one],[data-mode]");
  if (!t || !b) return;
  if (b.dataset.mode) return run(b.dataset.mode);
  if (!t.info.ready) return openCfg();
  if (t.job) return;
  t.smart = false;
  startPages(t, [+b.dataset.one], +b.dataset.one);
});
