/* 标签只存文档与交互数据，关闭标签才终止其翻译。 */
let tabs = [];
let activeTab = null;

const curTab = () => tabs.find((t) => t.id === activeTab);
const tabName = (t) => (t.info && (t.info.title || t.info.name)) || "未命名";

$("#btnCloseDoc").onclick = () => { if (activeTab) closeTab(activeTab); };

function renderTabs() {
  $("#btnCloseDoc").hidden = !tabs.length;
  const bar = $("#tabbar");
  bar.classList.toggle("on", tabs.length > 0);
  bar.innerHTML = tabs.map((t) =>
    `<div class="tab${t.id === activeTab ? " on" : ""}" data-tab="${t.id}"`
    + ` draggable="true" title="${esc(tabName(t))}（可拖拽调整顺序）">`
    + (t.running ? `<span class="dot">●</span>` : "")
    + `<span class="nm">${esc(tabName(t))}</span>`
    + `<button class="x" data-x="${t.id}" title="关闭该文档">×</button></div>`
  ).join("") + `<button id="tabAdd" class="ghost" title="打开新文件">＋</button>`;
  $("#tabAdd").onclick = openPicker;
}

$("#tabbar").addEventListener("click", (e) => {
  const x = e.target.closest(".x");
  if (x) { e.stopPropagation(); closeTab(x.dataset.x); return; }
  const tab = e.target.closest(".tab");
  if (tab) switchTab(tab.dataset.tab);
});

/* ---------------- 标签拖拽排序 ---------------- */
/* 顺序只在会话内有效(重启后按服务端 /api/docs 的顺序恢复),
   因此不用落盘, 也不需要通知服务端 */
let dragTabId = null;

function clearTabDrop() {
  $("#tabbar").querySelectorAll(".tab").forEach((t) =>
    t.classList.remove("dragging", "drop-before", "drop-after"));
}

/* 把 srcId 标签移动到 dstId 标签的前/后 */
function moveTab(srcId, dstId, after) {
  const from = tabs.findIndex((t) => t.id === srcId);
  let to = tabs.findIndex((t) => t.id === dstId);
  if (from < 0 || to < 0 || from === to) return;
  const [moved] = tabs.splice(from, 1);
  if (from < to) to--;
  tabs.splice(after ? to + 1 : to, 0, moved);
  renderTabs();
}

$("#tabbar").addEventListener("dragstart", (e) => {
  const tab = e.target.closest(".tab");
  if (!tab) { e.preventDefault(); return; }
  dragTabId = tab.dataset.tab;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", dragTabId);   // Firefox 需要 setData 才会进入拖拽
  tab.classList.add("dragging");
});
$("#tabbar").addEventListener("dragover", (e) => {
  if (!dragTabId) return;
  const tab = e.target.closest(".tab");
  if (!tab || tab.dataset.tab === dragTabId) return;
  e.preventDefault();   // 必须 preventDefault 才允许落下
  e.dataTransfer.dropEffect = "move";
  const r = tab.getBoundingClientRect();
  clearTabDrop();
  tab.classList.add(e.clientX > r.left + r.width / 2 ? "drop-after" : "drop-before");
});
$("#tabbar").addEventListener("drop", (e) => {
  if (!dragTabId) return;
  e.preventDefault();
  const tab = e.target.closest(".tab");
  clearTabDrop();
  if (!tab || tab.dataset.tab === dragTabId) { dragTabId = null; return; }
  const r = tab.getBoundingClientRect();
  moveTab(dragTabId, tab.dataset.tab, e.clientX > r.left + r.width / 2);
  dragTabId = null;
});
$("#tabbar").addEventListener("dragend", () => {
  dragTabId = null;
  clearTabDrop();
});

function snapshotTab() {
  discardPending();
  hideHlPop();
  hideTrPop();
  const t=curTab();
  if (!t) return;
  flushProgress(t);
  t.pos=left.getBoundingClientRect ? panePos(left,"L") : null;
  t.rpos=right.getBoundingClientRect ? panePos(right,"R") : null;
  t.scrollX=left.scrollLeft;
  t.qaDraft=$("#qaIn").value;
  t.pStart=$("#pStart").value;
  t.pEnd=$("#pEnd").value;
  qaSaveTab(t);
}
function restoreTab(t) {
  if (!t.translated) initReading(t);
  INFO=t.info;
  activeTab=t.id;
  sessionStorage.setItem("pdfread.doc",t.id);
  $("#docTitle").textContent=INFO.title||INFO.name;
  refreshMeta();
  $("#qaIn").value=t.qaDraft||"";
  $("#pStart").value=t.pStart||1;
  $("#pEnd").value=t.pEnd||0;
  $("#jumpTo").placeholder="页码";
  if (INFO.doc) {
    buildLeft(!t.visited);
    t.visited=true;
    const pos=t.pos||{n:Math.min(INFO.pages,INFO.progress||1),frac:0};
    holdSync(pos.n);
    const el=document.getElementById("L"+pos.n);
    if(el)scrollPaneTo(left,el,pos.frac,0);
    if (Number.isFinite(t.scrollX)) left.scrollLeft=t.scrollX;
    rememberViewport(t);
    drawTranslations(t);
    const r=t.rpos && document.getElementById("R"+t.rpos.n);
    if(r)scrollPaneTo(right,r,t.rpos.frac,0);
    if (t.rpos && !t.index) t.restoreRight=true;
    loadReading(t);
    updateStudy(t);
    smartFollow(t);
  }
  qaLoadTab(t);
  renderQA();
  renderTOC();
  syncLinkBack();
  showTask(t);
}

function switchTab(id) {
  if (!tabs.some((t) => t.id === id)) return;
  // 书架模式下标签栏仍可见: 点任一标签 = 退出书架, 进入该文档的阅读视图
  // (当前标签也要处理, 否则在书架里点正在读的那个标签会毫无反应)
  if (isShelf()) setShelf(false);
  if (id === activeTab) return;
  snapshotTab();
  restoreTab(tabs.find((t) => t.id === id));
  renderTabs();
}

async function closeTab(id) {
  const idx = tabs.findIndex((t) => t.id === id);
  if (idx < 0) return;
  if (id===activeTab) flushProgress(curTab());
  cancelTask(tabs[idx]);
  fetch("/api/docs/close", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  }).catch(() => {});
  tabs.splice(idx, 1);
  dropDocCache(id);   // 释放该文档的划线/词坐标/返回栈缓存
  if (activeTab === id) {
    activeTab = null;
    $("#btnRun").textContent = "开始翻译";
    if (tabs.length) {
      restoreTab(tabs[Math.min(idx, tabs.length - 1)]);
    } else {
      INFO = null;
      qaSessions = [];
      qaHist = [];
      $("#qaIn").value = "";
      renderQA();
      updateStudy(null);
      $("#runStatus").textContent="";
      sessionStorage.removeItem("pdfread.doc");
      syncEreadBtn();
      syncLinkBack();
      $("#docTitle").textContent = "未加载 PDF";
      $("#docMeta").textContent = "点击「打开」选择文件，或直接拖入 PDF";
      left.innerHTML = "";
      right.innerHTML = `<div class="empty">点击「打开」选择文件，或直接拖入 PDF</div>`;
    }
  }
  renderTabs();
}

/* 打开成功后的统一入口: 已有同 id 标签则重建, 否则新建标签 */
function addOrActivateTab(data) {
  if (document.body.classList.contains("lib")) loadLibrary();  // 侧栏打开时即时反映新入库
  snapshotTab();
  let t=tabs.find(x=>x.id===data.doc);
  if(t)cancelTask(t);
  else { t={id:data.doc}; tabs.push(t); }
  Object.assign(t,{info:data,visited:false,loading:null,pos:null,rpos:null,scrollX:null,restoreRight:false});
  initReading(t);
  restoreTab(t);
  renderTabs();
}

/* ---------------- 初始化 ---------------- */
async function init(data = null) {
  if (data) { addOrActivateTab(data); return; }
  // 启动/刷新: 恢复服务端仍打开的全部文档
  let list = { docs: [] };
  try { list = await (await fetch("/api/docs")).json(); } catch (e) {}
  const saved = sessionStorage.getItem("pdfread.doc") || "";
  tabs = [];
  for (const d of list.docs) {
    try {
      const r = await fetch("/api/info?doc=" + encodeURIComponent(d.id));
      if (!r.ok) continue;  // 已过期(如被并发关闭)则跳过
      const infoData = await r.json();
      tabs.push({ id: d.id, info: infoData, visited: false,
                  view: "pages",
                  pStart: 1, pEnd: 0, running: false });
    } catch (e) { /* 单个恢复失败不影响其余 */ }
  }
  if (!tabs.length) {
    activeTab = null;
    $("#docTitle").textContent = "未加载 PDF";
    $("#docMeta").textContent = "在文库中导入或打开文档";
    left.innerHTML = "";
    renderTabs();
    showLibrary();
    return;
  }
  restoreTab(tabs.find((t) => t.id === saved) || tabs[tabs.length - 1]);
  renderTabs();
}

