/* ---------------- 划线高亮 ---------------- */
/* 坐标以 PDF 点存储, 前端按页面尺寸换算成百分比定位,
   缩放 / 高清重取图都不会错位。
   注意: 取词/加载是异步的, 期间用户可能切换文档, 因此每次手势
   开始时捕获 doc 与 sizes 快照, 全链路使用快照而不是可变 INFO */
const marksByDoc = {};   // 运行时文档 id -> { 页码: [{id, rects, color}] }
const wordsByDoc = {};   // 运行时文档 id -> { 页码: [[x0,y0,x1,y1,词,块,行]] }
let drag = null;

/* 释放某个运行时文档的缓存。

   文档 id 是服务端生成的 uuid, 关掉再打开同一个文件也是新 id ——
   旧 key 既不会命中也不会被覆盖, 不显式删除就会随开关次数单调增长
   (wordsByDoc 每页存着几百个词的坐标, 长文档很可观)。 */
function dropDocCache(doc) {
  if (!doc) return;
  delete marksByDoc[doc];
  delete wordsByDoc[doc];
  resetLinkNav(doc);   // navBack 同理(定义在 links.js, 加载顺序在后)
}

async function loadMarks() {
  if (!INFO || !INFO.doc || !INFO.lib || INFO.fmt !== "pdf") return;
  const doc = INFO.doc;   // 快照: 异步返回时 INFO 可能已指向别的文档
  if (!marksByDoc[doc]) {
    try {
      const r = await fetch("/api/highlights?doc=" + doc);
      if (!r.ok) return;
      const d = await r.json();
      const byPage = {};
      for (const m of d.items) (byPage[m.page] = byPage[m.page] || []).push(m);
      marksByDoc[doc] = byPage;
    } catch (e) { return; }
  }
  if (INFO && INFO.doc === doc) renderAllMarks();   // 已切走则不渲染
}

function renderAllMarks() {
  if (!INFO || !INFO.doc) return;
  for (const p of Object.keys(marksByDoc[INFO.doc] || {})) renderMarks(+p);
}

function renderMarks(page) {
  const layer = document.querySelector("#L" + page + " .hlayer");
  if (!layer || !INFO || !INFO.sizes) return;
  layer.querySelectorAll(".hl").forEach((el) => el.remove());
  const [pw, ph] = INFO.sizes[page - 1] || [612, 792];
  for (const m of (marksByDoc[INFO.doc] || {})[page] || []) {
    for (const r of m.rects) layer.appendChild(hlDiv(r, pw, ph, m.id, "", m.color));
  }
}

/* 划线颜色: 与 library.VALID_COLORS 一致; 记住上次选择(新划线沿用) */
const HL_COLORS = ["yellow", "green", "blue", "pink"];
let hlColor = "yellow";
try {
  const c = localStorage.getItem("hlColor");
  if (HL_COLORS.includes(c)) hlColor = c;
} catch (e) { /* 隐私模式下不可用 */ }

function hlColorClass(c) {
  return HL_COLORS.includes(c) && c !== "yellow" ? " c-" + c : "";
}

/* 同步两处色点(新划线浮层 / 已有划线浮层)的选中态 */
function paintHlColors(current) {
  document.querySelectorAll(".hlcolors i").forEach((el) => {
    el.classList.toggle("on", el.dataset.c === current);
  });
}

function hlDiv(r, pw, ph, id, cls, color) {
  const el = document.createElement("div");
  el.className = "hl" + hlColorClass(color) + cls;
  if (id) el.dataset.hid = id;
  el.style.left = (r[0] / pw * 100) + "%";
  el.style.top = (r[1] / ph * 100) + "%";
  el.style.width = ((r[2] - r[0]) / pw * 100) + "%";
  el.style.height = ((r[3] - r[1]) / ph * 100) + "%";
  return el;
}

async function ensureWords(page, doc) {
  const bag = (wordsByDoc[doc] = wordsByDoc[doc] || {});
  if (bag[page]) return bag[page];
  const r = await fetch(`/api/words/${page}?doc=` + doc);
  if (!r.ok) throw new Error("词坐标读取失败");
  const d = await r.json();
  bag[page] = d.words;
  return d.words;
}

/* 命中词: 优先包含点的词, 否则取距离最近的词(限制阈值, 防误触) */
function hitWord(words, x, y) {
  let best = -1, bestD = 1e9;
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    if (x >= w[0] && x <= w[2] && y >= w[1] - 2 && y <= w[3] + 2) return i;
    const cy = (w[1] + w[3]) / 2;
    const dx = x < w[0] ? w[0] - x : (x > w[2] ? x - w[2] : 0);
    const dist = Math.abs(y - cy) * 10 + dx;
    if (dist < bestD) { bestD = dist; best = i; }
  }
  return bestD < 30 ? best : -1;
}

/* 起止词之间按 (块, 行) 分组合并成每行一个矩形 */
function selectionRects(words, i, j) {
  const lo = Math.min(i, j), hi = Math.max(i, j);
  const lines = new Map();
  const order = [];
  for (let k = lo; k <= hi; k++) {
    const w = words[k];
    const key = w[5] * 4096 + w[6];
    if (!lines.has(key)) {
      lines.set(key, [w[0], w[1], w[2], w[3]]);
      order.push(key);
    } else {
      const r = lines.get(key);
      r[0] = Math.min(r[0], w[0]); r[1] = Math.min(r[1], w[1]);
      r[2] = Math.max(r[2], w[2]); r[3] = Math.max(r[3], w[3]);
    }
  }
  return order.map((k) => lines.get(k));
}

/* 选区原文(按词拼接), 供划词翻译 */
function selectionText(words, i, j) {
  const lo = Math.min(i, j), hi = Math.max(i, j);
  return words.slice(lo, hi + 1).map((w) => w[4]).join(" ").slice(0, 20000);
}

function pagePoint(wrap, page, e, sizes) {
  const [pw, ph] = sizes[page - 1] || [612, 792];
  const rect = wrap.getBoundingClientRect();
  return {
    x: Math.min(Math.max((e.clientX - rect.left) / (rect.width || 1) * pw, 0), pw),
    y: Math.min(Math.max((e.clientY - rect.top) / (rect.height || 1) * ph, 0), ph),
  };
}

/* 拖选后先弹「确认划线」浮动按钮(ReadPaper 式), 确认才入库;
   点其他位置 / 开始新拖选 / 滚动都会取消待确认的预览 */
let pendingMark = null;   // {doc, page, rects, layer, text, x, y}

function discardPending() {
  hideTrPop();
  if (pendingMark) {
    pendingMark.layer.querySelectorAll(".hl.preview").forEach((el) => el.remove());
    pendingMark = null;
  }
  $("#hlConfirm").style.display = "none";
}

function previewSelection() {
  const { layer, words, start, cur, page, sizes } = drag;
  layer.querySelectorAll(".hl.preview").forEach((el) => el.remove());
  const [pw, ph] = sizes[page - 1] || [612, 792];
  for (const r of selectionRects(words, start, cur)) {
    layer.appendChild(hlDiv(r, pw, ph, 0, " preview", hlColor));
  }
}

/* 文库登记偶发失败会让 INFO.lib 缺失(后端静默容错), 导致划线整体失效。
   按下时若缺 lib 则重新拉取一次 info 尝试恢复, 并给出可见提示 */
let libRecovering = false;
async function recoverLib() {
  if (libRecovering || !INFO || !INFO.doc) return;
  libRecovering = true;
  try {
    const r = await fetch("/api/info?doc=" + encodeURIComponent(INFO.doc));
    if (!r.ok) {
      $("#runStatus").textContent = "文库状态读取失败：" + await errText(r);
      return;
    }
    const d = await r.json();
    if (d.doc !== INFO.doc) return;   // 期间切了文档, 这次结果作废
    INFO = d;
    const t = curTab();
    if (t) t.info = d;
    if (INFO.lib) {
      $("#runStatus").textContent = "";
      loadMarks();   // 之前因缺 lib 跳过的划线, 恢复后补渲染
    } else {
      $("#runStatus").textContent =
        "该文档未登记到文库，划线与阅读进度暂不可用，可尝试重新打开文档";
    }
  } catch (e) {
    $("#runStatus").textContent = "文库状态读取失败：" + e;
  } finally {
    // 必须放 finally: 早期 return 漏掉复位会让本次会话内再也无法恢复
    libRecovering = false;
  }
}

left.addEventListener("mousedown", (e) => {
  if (left.classList.contains("cropping") || e.button !== 0 || !INFO || INFO.fmt !== "pdf") return;
  if (!INFO.lib) { recoverLib(); return; }
  const wrap = e.target.closest(".imgwrap");
  if (!wrap) return;
  const pg = wrap.closest(".pg");
  if (!pg) return;
  const page = +pg.id.slice(1);
  const doc = INFO.doc, sizes = INFO.sizes;   // 快照归属, 防异步期间切文档
  e.preventDefault();   // 阻止图片拖拽/默认选区
  hideHlPop();
  discardPending();
  ensureWords(page, doc).then((words) => {
    // 词表到达时已切换文档: 放弃这次手势, 不在错误文档上建立选区
    if (!INFO || INFO.doc !== doc) return;
    const pt = pagePoint(wrap, page, e, sizes);
    drag = { doc, sizes, page, wrap, layer: wrap.querySelector(".hlayer"),
             words, start: hitWord(words, pt.x, pt.y), cur: -1,
             moved: false, sx: e.clientX, sy: e.clientY };
    drag.cur = drag.start;
  }).catch(() => {});
});

document.addEventListener("mousemove", (e) => {
  if (!drag) return;
  if (!(e.buttons & 1)) { drag = null; return; }  // 词表异步加载期间已松手
  if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 4) {
    drag.moved = true;
  }
  if (!drag.moved) return;
  const pt = pagePoint(drag.wrap, drag.page, e, drag.sizes);
  const idx = hitWord(drag.words, pt.x, pt.y);
  if (idx < 0) return;
  if (drag.start < 0) {
    // 按下点落在行距/空白处: 拖到第一个词时才确立起点, 不作废整段手势
    drag.start = idx;
    drag.cur = idx;
  } else if (idx !== drag.cur) {
    drag.cur = idx;
  }
  previewSelection();
});

/* 保留预览并弹出「划线/翻译」确认按钮 */
function confirmSelection(doc, page, layer, rects, text, x, y) {
  pendingMark = { doc, page, rects, layer, text, x, y };
  const pop = $("#hlConfirm");
  pop.style.display = "flex";   // 按钮并排
  paintHlColors(hlColor);
  pop.style.left = Math.max(4,Math.min(x, window.innerWidth-pop.offsetWidth-6)) + "px";
  pop.style.top = Math.min(y+8, window.innerHeight-pop.offsetHeight-6) + "px";
}

document.addEventListener("mouseup", (e) => {
  if (!drag) return;
  const d = drag;
  drag = null;
  discardPending();
  const valid = d.moved && d.start >= 0 && d.cur >= 0
                && INFO && INFO.doc === d.doc;
  const rects = valid ? selectionRects(d.words, d.start, d.cur) : [];
  if (!rects.length) {   // 单击/无效选区/已切文档: 清掉预览, 不弹确认
    d.layer.querySelectorAll(".hl.preview").forEach((el) => el.remove());
    return;
  }
  // 保留预览, 等用户点浮动按钮确认
  confirmSelection(d.doc, d.page, d.layer, rects,
                   selectionText(d.words, d.start, d.cur), e.clientX, e.clientY);
});

/* 双击单词: 直接选中该词, 弹出划线/翻译确认 */
left.addEventListener("dblclick", (e) => {
  if (!INFO || INFO.fmt !== "pdf") return;
  if (!INFO.lib) { recoverLib(); return; }
  const wrap = e.target.closest(".imgwrap");
  if (!wrap) return;
  const pg = wrap.closest(".pg");
  if (!pg) return;
  const page = +pg.id.slice(1);
  const doc = INFO.doc, sizes = INFO.sizes;
  ensureWords(page, doc).then((words) => {
    if (!INFO || INFO.doc !== doc) return;   // 已切换文档, 放弃
    const pt = pagePoint(wrap, page, e, sizes);
    const idx = hitWord(words, pt.x, pt.y);
    if (idx < 0) return;
    discardPending();
    const layer = wrap.querySelector(".hlayer");
    const rects = selectionRects(words, idx, idx);
    const [pw, ph] = sizes[page - 1] || [612, 792];
    for (const r of rects) layer.appendChild(hlDiv(r, pw, ph, 0, " preview", hlColor));
    confirmSelection(doc, page, layer, rects,
                     selectionText(words, idx, idx), e.clientX, e.clientY);
  }).catch(() => {});
});

$("#hlOk").onclick = () => saveSelection();

async function saveSelection(excerpt) {
  const p = pendingMark;
  pendingMark = null;
  $("#hlConfirm").style.display = "none";
  hideTrPop();
  if (!p) return;
  try {
    // 保存到发起手势时的文档快照, 即使期间切换了标签也不串档
    const r = await libPost("/api/highlights", {
      doc: p.doc, page: p.page, rects: p.rects, color: hlColor,
      original: excerpt?.original ?? p.text, translation: excerpt?.translation ?? "",
    });
    if (!r.ok) throw new Error(await errText(r));
    const m = await r.json();
    const bag = (marksByDoc[p.doc] = marksByDoc[p.doc] || {});
    (bag[p.page] = bag[p.page] || []).push(m);
    if (INFO && INFO.doc === p.doc) renderMarks(p.page);   // 永久高亮取代预览
  } catch (err) {
    p.layer.querySelectorAll(".hl.preview").forEach((el) => el.remove());
    $("#runStatus").textContent = "划线保存失败：" + err;
  }
}

/* 点击已有划线 -> 删除浮层。只认 .hlayer 内的高亮: EPUB/TXT 章节内容
   与应用同 DOM, 书里的 class="hl" 元素不得触发应用操作 */
left.addEventListener("click", (e) => {
  const hl = e.target.closest(".hl");
  if (!hl || !hl.dataset.hid || !hl.closest(".hlayer")) return;
  const pop = $("#hlPop");
  pop.dataset.hid = hl.dataset.hid;
  pop.style.display = "flex";
  paintHlColors(hlColorOf(+hl.dataset.hid));
  pop.style.left = Math.min(e.clientX, window.innerWidth - 250) + "px";
  pop.style.top = (e.clientY + 8) + "px";
});

function hideHlPop() { $("#hlPop").style.display = "none"; }

/* 在当前文档的划线里按 id 找记录(改色/取色用) */
function findMark(id) {
  const bag = (INFO && marksByDoc[INFO.doc]) || {};
  for (const p of Object.keys(bag)) {
    const m = bag[p].find((x) => x.id === id);
    if (m) return { m, page: +p };
  }
  return null;
}
function hlColorOf(id) {
  const f = findMark(id);
  return f ? f.m.color || "yellow" : hlColor;
}

/* 色点: 新划线浮层里 = 选下一次划线的颜色(并记住);
   已有划线浮层里 = 给这条划线改色。两处共用同一套色点, 靠所在浮层区分 */
document.addEventListener("click", async (e) => {
  const dot = e.target.closest(".hlcolors i");
  if (!dot) return;
  e.stopPropagation();
  const c = dot.dataset.c;
  if (!HL_COLORS.includes(c)) return;
  if (dot.closest("#hlPop")) {
    const id = +$("#hlPop").dataset.hid;
    const f = findMark(id);
    if (!f) return;
    try {
      const r = await libPost("/api/highlights/color", { id, color: c });
      if (!r.ok) throw new Error(await errText(r));
      f.m.color = c;
      renderMarks(f.page);
      paintHlColors(c);
    } catch (err) {
      $("#runStatus").textContent = "改色失败：" + err;
    }
    return;
  }
  hlColor = c;
  try { localStorage.setItem("hlColor", c); } catch (err) { /* ignore */ }
  paintHlColors(c);
  // 预览高亮同步换色, 所见即所得
  document.querySelectorAll(".hl.preview").forEach((el) => {
    el.classList.remove("c-green", "c-blue", "c-pink");
    const k = hlColorClass(c).trim();
    if (k) el.classList.add(k);
  });
}, true);

/* 原始选区一直保留。每次改动都作废旧译文，包括仍在路上的请求。 */
function positionTrPop() {
  const pop = $("#trPop");
  if (!pendingMark || pop.style.display !== "flex") return;
  const { x, y } = pendingMark;
  pop.style.left = Math.max(8, Math.min(x, window.innerWidth - pop.offsetWidth - 8)) + "px";
  pop.style.top = Math.max(8, Math.min(y + 8, window.innerHeight - pop.offsetHeight - 8)) + "px";
}
window.addEventListener("resize", positionTrPop);

function hideTrPop() {
  if ($("#trPop").style.display !== "flex") return;
  $("#trPop").style.display = "none";
  $("#trSource").value = "";
  $("#trResult").textContent = "";
}

function editSource() {
  const p = pendingMark;
  if (!p) return;
  p.request = null;
  p.excerpt = null;
  $("#trResult").textContent = "";
  $("#trSave").hidden = true;
  $("#trReset").hidden = $("#trSource").value === p.text;
  $("#trSubmit").disabled = !$("#trSource").value.trim();
  $("#trSubmit").textContent = "翻译";
  positionTrPop();
}

function openTranslation(auto) {
  const p = pendingMark;
  if (!p || !p.text) return;
  $("#hlConfirm").style.display = "none";
  $("#trPop").style.display = "flex";
  $("#trSource").value = p.text;
  $("#trSource").setSelectionRange(0, 0);
  editSource();
  if (auto) return translateSelection();
  $("#trSource").focus();
}

async function translateSelection() {
  const p = pendingMark;
  const text = $("#trSource").value.trim();
  if (!p || !text || p.request || INFO?.doc !== p.doc) return;
  const request = {};
  p.request = request;
  const current = () => pendingMark === p && p.request === request && INFO?.doc === p.doc;
  $("#trSubmit").disabled = true;
  $("#trResult").textContent = "翻译中…";
  positionTrPop();
  try {
    const r = await libPost("/api/translate-text", { doc: p.doc, text });
    if (!r.ok) throw new Error(await errText(r));
    const { dst } = await r.json();
    if (!current()) return;
    if (!dst?.trim()) throw new Error("没有收到译文");
    p.excerpt = { original: text, translation: dst };
    $("#trResult").textContent = dst;
    $("#trSave").hidden = false;
    $("#trSubmit").textContent = "已翻译";
  } catch (err) {
    if (!current()) return;
    $("#trResult").textContent = "翻译失败：" + err.message;
    $("#trSubmit").textContent = "重试";
    $("#trSubmit").disabled = false;
  }
  if (current()) {
    p.request = null;
    positionTrPop();
  }
}

$("#hlTr").onclick = () => openTranslation(true);
$("#hlEditTr").onclick = () => openTranslation(false);
$("#trSource").oninput = editSource;
$("#trReset").onclick = () => openTranslation(false);
$("#trClose").onclick = discardPending;
$("#trSubmit").onclick = translateSelection;
$("#trSave").onclick = () => {
  if (pendingMark?.excerpt) return saveSelection(pendingMark.excerpt);
};
$("#trSource").onkeydown = (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    $("#trSubmit").click();
  }
};

/* 复制选中原文: SVG 页面文字已转路径, 浏览器无法原生选择复制,
   因此在操作条提供复制按钮, 并接管有选中内容时的 Ctrl/Cmd+C */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    // 非安全上下文兜底
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e2) {}
    ta.remove();
  }
}

$("#hlCopy").onclick = async () => {
  const p = pendingMark;
  if (!p || !p.text) return;
  await copyText(p.text);
  discardPending();
  $("#runStatus").textContent = "已复制选中原文";
};

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !e.isComposing && pendingMark) discardPending();
  if (e.target.closest?.("textarea, input, [contenteditable]")) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "c"
      && pendingMark && window.getSelection().isCollapsed !== false) {
    copyText(pendingMark.text);
    $("#runStatus").textContent = "已复制选中原文";
    e.preventDefault();
  }
});

$("#hlDel").onclick = async () => {
  const id = +$("#hlPop").dataset.hid;
  hideHlPop();
  if (!INFO || !INFO.doc) return;
  await libPost("/api/highlights/delete", { id });
  const bag = marksByDoc[INFO.doc] || {};
  for (const p of Object.keys(bag)) {
    const before = bag[p].length;
    bag[p] = bag[p].filter((m) => m.id !== id);
    if (bag[p].length !== before) renderMarks(+p);
  }
};
document.addEventListener("mousedown", (e) => {
  if (!e.target.closest("#hlPop")) hideHlPop();
  if (!e.target.closest("#hlConfirm,#trPop")) discardPending();
}, true);
left.addEventListener("scroll", () => { hideHlPop(); discardPending(); },
                      { passive: true });

