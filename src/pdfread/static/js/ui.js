/* ---------------- 交互 ---------------- */
// 桌面版直接切换宿主窗口。浏览器版保留不支持网页全屏时的系统快捷键。
async function toggleFullscreen() {
  try {
    if (window.pywebview?.api?.toggle_fullscreen) {
      await window.pywebview.api.toggle_fullscreen();
    } else if (document.fullscreenElement) {
      await document.exitFullscreen();
    } else {
      await document.documentElement.requestFullscreen();
    }
  } catch {
    $("#runStatus").textContent = "无法切换全屏，请使用系统的全屏快捷键。";
  }
}
$("#btnFullscreen").onclick = toggleFullscreen;
document.addEventListener("keydown", (e) => {
  if (e.key !== "F11" || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || e.defaultPrevented) return;
  if (!window.pywebview?.api?.toggle_fullscreen && !document.fullscreenEnabled) return;
  e.preventDefault();
  if (!e.repeat) toggleFullscreen();
});

$("#btnRun").onclick = run;
$("#jumpTo").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { jumpToPage(); e.target.blur(); }
});
$("#jumpTo").addEventListener("change", jumpToPage);
$("#btnPolish").onclick = togglePolish;
$("#btnSync").onclick = (e) => {
  syncOn = !syncOn;
  e.target.textContent = "同步: " + (syncOn ? "开" : "关");
};
$("#btnSrc").onclick = () => {
  showSrc = !showSrc;
  right.querySelectorAll(".para").forEach((p) =>
    p.classList.toggle("show-src", showSrc));
};
/* 顶栏快捷开关: 一键隐藏/恢复译文栏, 记住之前的布局 */
$("#btnPane").onclick = () => {
  if (prefs.layout === "pdfonly") {
    prefs.layout = prefs.layoutPrev === "pdfonly" ? "side" : (prefs.layoutPrev || "side");
  } else {
    prefs.layoutPrev = prefs.layout;
    prefs.layout = "pdfonly";
  }
  savePrefs();
  applyPrefs();
};
/* 目录大纲面板开关 */
$("#btnToc").onclick = () => {
  prefs.toc = !prefs.toc;
  savePrefs();
  applyPrefs();
};
right.addEventListener("click", (e) => {
  const p = e.target.closest(".para");
  if (p && INFO?.fmt !== "pdf") p.classList.toggle("show-src");
});

/* ---------------- 文件选择 / 上传 ---------------- */
function openPicker() { $("#picker").classList.add("on"); loadHistory(); loadDir(""); }
function closePicker() { $("#picker").classList.remove("on"); }

function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "刚刚";
  if (s < 3600) return Math.floor(s / 60) + " 分钟前";
  if (s < 86400) return Math.floor(s / 3600) + " 小时前";
  if (s < 86400 * 30) return Math.floor(s / 86400) + " 天前";
  return new Date(ts * 1000).toLocaleDateString();
}

async function loadHistory() {
  const wrap = $("#pkHistWrap"), box = $("#pkHist");
  let items = [];
  try { items = await (await fetch("/api/history")).json(); } catch (e) {}
  if (!items.length) { wrap.style.display = "none"; return; }
  wrap.style.display = "";
  box.innerHTML = items.map((h) =>
    `<div class="row${h.exists ? "" : " gone"}" data-hfile="${esc(h.path)}">`
    + `<span class="ico">▪</span><span class="nm" title="${esc(h.path)}">${esc(h.name)}</span>`
    + `<span class="sz">${ago(h.ts)}</span>`
    + `<button class="hx" data-hx="${esc(h.path)}" title="从历史移除">×</button></div>`
  ).join("");
}

$("#pkHist").addEventListener("click", async (e) => {
  const hx = e.target.closest(".hx");
  if (hx) {
    e.stopPropagation();
    await fetch("/api/history/remove", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: hx.dataset.hx }),
    });
    loadHistory();
    return;
  }
  const row = e.target.closest(".row[data-hfile]");
  if (row) openFile(row.dataset.hfile);
});

async function loadDir(dir) {
  const box = $("#pkList");
  box.innerHTML = `<div class="row"><span class="nm" style="color:var(--dim)">加载中…</span></div>`;
  let d;
  try {
    const r = await fetch("/api/browse?dir=" + encodeURIComponent(dir));
    if (!r.ok) throw new Error(await errText(r));
    d = await r.json();
  } catch (e) {
    box.innerHTML = `<div class="row"><span class="nm" style="color:#ff7a7a">${esc(String(e))}</span></div>`;
    return;
  }

  $("#pkPath").textContent = d.cwd || "可访问的目录";
  const rows = [];
  if (d.parent) rows.push(`<div class="row" data-dir="${esc(d.parent)}">`
    + `<span class="ico">↑</span><span class="nm">上一级</span></div>`);
  for (const x of d.dirs) rows.push(`<div class="row" data-dir="${esc(x.path)}">`
    + `<span class="ico">▸</span><span class="nm">${esc(x.name)}</span></div>`);
  for (const f of d.files) rows.push(`<div class="row" data-file="${esc(f.path)}">`
    + `<span class="ico">▪</span><span class="nm">${esc(f.name)}</span>`
    + `<span class="sz">${(f.size / 1048576).toFixed(1)} MB</span></div>`);
  if (!rows.length) rows.push(`<div class="row"><span class="nm" style="color:var(--dim)">`
    + `此目录下没有 PDF / EPUB / TXT，可点「上传文件」或拖入</span></div>`);
  box.innerHTML = rows.join("");
}

$("#pkList").addEventListener("click", (e) => {
  const row = e.target.closest(".row");
  if (!row) return;
  if (row.dataset.dir) loadDir(row.dataset.dir);
  else if (row.dataset.file) openFile(row.dataset.file);
});

/* ---------------- 导入查重 ---------------- */
/* 服务端按文件内容 SHA-256 判重, 命中返回 409 + 已有记录。
   这里把"下一步怎么做"交给用户: 打开已有的 / 仍然导入一份 / 取消。
   retry(force) 由各入口传入, 用于在用户选择"仍然导入"后原样重试。 */
let dupRetry = null;
let dupRestore = null;   // 取消时恢复右栏原内容, 不留"正在解析…"

function showDuplicate(d, retry, restore) {
  dupRetry = retry;
  dupRestore = restore;
  hideBusy();            // 等用户决策期间不该还转着进度
  const e = d.existing || {};
  $("#dupTitle").textContent = e.title || e.name || "(未命名)";
  const bits = [];
  if (e.pages) bits.push(e.pages + " 页");
  if (e.last_opened) bits.push("上次打开 " + ago(e.last_opened));
  else if (e.added) bits.push("导入于 " + ago(e.added));
  if (e.progress > 1) bits.push("已读到第 " + e.progress + " 页");
  $("#dupMeta").textContent = bits.join(" · ");
  $("#dupPath").textContent = e.exists === false
    ? "原文件已不在：" + (e.path || "")
    : (e.path || "");
  // 原文件丢了就别让用户选"打开已有的", 那必然失败
  $("#dupOpen").style.display = e.exists === false ? "none" : "";
  $("#dupHint").textContent = e.exists === false
    ? "文库里的那份原文件已移动或删除，建议重新导入。"
    : "打开已有的那份可以保留原有的划线、标签和阅读进度。";
  $("#dup").classList.add("on");
}

/* 关掉弹窗; restore 为 true 时把右栏恢复成打开前的样子 */
function closeDup(restore) {
  $("#dup").classList.remove("on");
  if (restore && dupRestore) dupRestore();
  dupRetry = null;
  dupRestore = null;
  hideBusy();
}

$("#dupClose").onclick = () => closeDup(true);
$("#dupCancel").onclick = () => closeDup(true);
$("#dup").addEventListener("click", (e) => {
  if (e.target.id === "dup") closeDup(true);
});
$("#dupOpen").onclick = () => {
  const id = Number($("#dupOpen").dataset.lib || 0);
  closeDup(true);        // 先恢复, openLibDoc 会自己再铺内容
  if (id) openLibDoc(id);
};
$("#dupImport").onclick = () => {
  const again = dupRetry;
  closeDup(false);       // 要重试, 不恢复(马上又会显示进度)
  if (again) again();
};

/* 统一处理打开类请求的 409: 命中查重则弹窗并返回 true */
function handleDup(data, status, retry, restore) {
  if (status !== 409 || !data || !data.duplicate) return false;
  $("#dupOpen").dataset.lib = (data.existing && data.existing.id) || 0;
  showDuplicate(data, retry, restore);
  return true;
}

async function openFile(path, force) {
  const serial = ++fileSerial;
  snapshotTab();
  closePicker();
  setBusyProg("正在解析 " + path.split(/[/\\]/).pop() + " …", null);
  const restore = () => { hideBusy(); };
  try {
    const r = await fetch("/api/open?path=" + encodeURIComponent(path)
      + (force ? "&force=1" : ""), { method: "POST" });
    const d = await r.json();
    if (serial !== fileSerial) return;
    if (handleDup(d, r.status, () => openFile(path, true), restore)) return;
    if (!r.ok) throw new Error(d.detail || r.status);
    await reload(d);
  } catch (e) {
    if (serial === fileSerial) {
      restore();
      hideBusy();
      $("#runStatus").textContent = "打开失败：" + e;
    }
  }
}

function uploadFile(file, force) {
  if (!file || !/\.(pdf|epub|txt)$/i.test(file.name)) { setBusy("仅支持 PDF / EPUB / TXT 文件", true); return; }
  if (file.size > 200 * 1024 * 1024) { setBusy("文件过大（上限 200 MB）", true); return; }
  const serial = ++fileSerial;
  snapshotTab();
  closePicker();

  const mb = (file.size / 1048576).toFixed(1);
  setBusyProg(`正在上传 ${file.name}（${mb} MB）`, 0);

  // 用 XHR 获取真实上传进度(fetch 不支持 upload progress)
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/upload" + (force ? "?force=1" : ""));
  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable && serial === fileSerial) {
      setBusyProg(`正在上传 ${file.name}（${mb} MB）`,
                  (e.loaded / e.total) * 100);
    }
  };
  xhr.upload.onload = () => {
    if (serial === fileSerial) setBusyProg("上传完成，正在解析版面 …", null);
  };
  xhr.onload = async () => {
    if (serial !== fileSerial) return;
    let data = null;
    try { data = JSON.parse(xhr.responseText); } catch (e) {}
    // 查重命中: 重试时带 force, 服务端会跳过检查
    if (handleDup(data, xhr.status, () => uploadFile(file, true),
                  () => { hideBusy(); })) return;
    if (xhr.status < 400) {
      await reload(data);
      return;
    }
    hideBusy();
    $("#runStatus").textContent = "上传失败：" + ((data && data.detail) || xhr.status);
  };
  xhr.onerror = () => {
    if (serial !== fileSerial) return;
    hideBusy();
    $("#runStatus").textContent = "上传失败：网络错误";
  };
  const fd = new FormData();
  fd.append("file", file);
  xhr.send(fd);
}

/* 浮动加载卡片(右下角): 译文栏隐藏的布局下也能看到打开进度 */
let busyErrTimer = null;
function showBusyOverlay(html, isErr) {
  const el = $("#busy");
  el.innerHTML = html;
  el.classList.toggle("err", !!isErr);
  el.classList.add("on");
  clearTimeout(busyErrTimer);
  if (isErr) busyErrTimer = setTimeout(hideBusy, 6000);   // 错误提示短暂停留
}
function hideBusy() {
  clearTimeout(busyErrTimer);
  $("#busy").classList.remove("on");
}

function setBusy(msg, err) {
  showBusyOverlay(esc(msg), err);
  if (!INFO?.loaded) right.innerHTML = `<div class="empty"${err ? ' style="color:#ff7a7a"' : ""}>${esc(msg)}</div>`;
}

/* 带进度的打开提示; pct 为 null 时显示不定态动画 */
function setBusyProg(msg, pct) {
  const bar = pct == null
    ? `<div class="indet"></div>`
    : `<div style="width:${Math.min(100, Math.max(0, pct))}%"></div>`;
  const html = `<div class="busywrap">`
    + `<div class="busymsg">${esc(msg)}</div>`
    + `<div class="busybar">${bar}</div></div>`;
  showBusyOverlay(html, false);
}

const fmtMB = (b) => (b == null ? "" : (b / 1048576).toFixed(1) + " MB");

async function reload(data) {
  hideBusy();
  addOrActivateTab(data);
}

$("#btnOpen").onclick = openPicker;
$("#pkClose").onclick = closePicker;
$("#pkUp").onclick = () => $("#pkFile").click();
/* 注意: 必须包一层箭头函数。直接 onclick = openUrl 会把 MouseEvent
   当成 force 参数传进去(真值), 导致首次点击就跳过查重 */
$("#pkOpenUrl").onclick = () => openUrl();
$("#pkUrl").addEventListener("keydown", (e) => {
  if (e.key === "Enter") openUrl();
});

async function openUrl(force) {
  const inp = $("#pkUrl"), url = inp.value.trim();
  if (!url) return;
  const serial = ++fileSerial;
  snapshotTab();
  closePicker();

  const task = Math.random().toString(36).slice(2);
  setBusyProg("正在获取链接内容 …", null);
  const timer = setInterval(async () => {
    if (serial !== fileSerial) return;
    try {
      const p = await (await fetch("/api/progress?task=" + task)).json();
      if (p.stage === "download") {
        setBusyProg(p.total
          ? `正在下载 ${fmtMB(p.done)} / ${fmtMB(p.total)}`
          : `正在下载 ${fmtMB(p.done)} …`,
          p.total ? (p.done / p.total) * 100 : null);
      } else if (p.stage === "convert") {
        setBusyProg("网页转 PDF 中，可能需要十几秒 …", null);
      } else if (p.stage === "parse") {
        setBusyProg("正在解析版面 …", null);
      }
    } catch (e) { /* 轮询失败忽略 */ }
  }, 350);

  try {
    const r = await fetch("/api/open-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, task, force: !!force }),
    });
    const d = await r.json();
    if (serial !== fileSerial) return;
    // URL 重试时输入框还没清空, 可以原样再发一次
    if (handleDup(d, r.status, () => openUrl(true),
                  () => { hideBusy(); })) return;
    if (!r.ok) throw new Error(d.detail || r.status);
    inp.value = "";
    await reload(d);
  } catch (e) {
    if (serial === fileSerial) {
      hideBusy();
      $("#runStatus").textContent = "打开失败：" + e;
    }
  } finally { clearInterval(timer); }
}
$("#pkAddRoot").onclick = addRoot;
$("#pkRoot").addEventListener("keydown", (e) => {
  if (e.key === "Enter") addRoot();
});

async function addRoot() {
  const inp = $("#pkRoot"), v = inp.value.trim();
  if (!v) return;
  const pathEl = $("#pkPath");
  try {
    const r = await fetch("/api/roots", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: v }),
    });
    if (!r.ok) throw new Error(await errText(r));
    const d = await r.json();
    inp.value = "";
    pathEl.style.color = "";
    loadDir(d.dir || v);
  } catch (e) {
    pathEl.style.color = "#ff7a7a";
    pathEl.textContent = "添加失败：" + e;
  }
}
$("#pkFile").onchange = (e) => uploadFile(e.target.files[0]);
$("#picker").addEventListener("click", (e) => {
  if (e.target.id === "picker") closePicker();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closePicker();
});

/* 拖放打开 */
let dragDepth = 0;
window.addEventListener("dragenter", (e) => {
  e.preventDefault();
  if (++dragDepth === 1) $("#drop").classList.add("on");
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("dragleave", (e) => {
  e.preventDefault();
  if (--dragDepth <= 0) { dragDepth = 0; $("#drop").classList.remove("on"); }
});
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0; $("#drop").classList.remove("on");
  const f = e.dataTransfer.files && e.dataTransfer.files[0];
  if (f) uploadFile(f);
});

