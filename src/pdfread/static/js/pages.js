/* ------------- 左栏：懒加载页面矢量图 ------------- */
/* 页面以 SVG 矢量渲染(文字转路径), 任意缩放/分屏都清晰,
   不再需要按宽度计算 DPI 或布局变化后重取 */

function buildLeft(fresh=true) {
  left.innerHTML = "";
  // 重新解析后词坐标与划线坐标都可能变化, 一起清掉强制重取
  // (只清 words 不清 marks 的话, 旧划线会按新页面尺寸错位渲染)
  if (fresh && INFO.doc) {
    delete wordsByDoc[INFO.doc];
    delete marksByDoc[INFO.doc];
  }
  if(fresh) resetLinkNav(INFO.doc);   // 页面重建, 旧的返回位置作废
  const epub = INFO.fmt !== "pdf";   // EPUB/TXT 均走章节渲染
  for (let i = 1; i <= INFO.pages; i++) {
    const [w, h] = INFO.sizes[i - 1] || [612, 792];
    const d = document.createElement("div");
    d.className = epub ? "pg" : "pg pdfPage";
    d.id = "L" + i;
    d.innerHTML = `<span class="pgno">${i} / ${INFO.pages}</span>`
      + (epub
        ? `<div class="echapter" data-p="${i}"><span class="loading">章节加载中…</span></div>`
        : `<div class="imgwrap"><img data-p="${i}" style="aspect-ratio:${w}/${h}"`
          + ` alt="第 ${i} 页" draggable="false" /><div class="hlayer"></div>`
          + `<div class="llayer"></div></div>`);
    left.appendChild(d);
  }
  attachLeftObserver();
  centerLeft();   // 持久化的放大倍率下, 打开文档即居中
  loadMarks();
}

/* 进入视口才真正请求内容，98 页也不卡; 标签恢复后也需要重新接管占位图 */
function attachLeftObserver() {
  if (leftObserver) leftObserver.disconnect();
  if (!INFO || !INFO.doc) return;
  const documentId = INFO.doc;
  const epub = INFO.fmt !== "pdf";
  const io = new IntersectionObserver((ents) => {
    ents.forEach((e) => {
      if (!e.isIntersecting) return;
      const el = e.target;
      const p = +el.dataset.p;
      if (epub) {
        // done 只在成功后设置: 请求中途切标签时页面会重建,
        // 恢复后 observer 会重新拉取, 不再卡在"章节加载中"
        if (el.dataset.done || el.dataset.loading) return;
        el.dataset.loading = "1";
        fetch(`/api/chapter/${p}?doc=${documentId}`)
          .then((r) => r.ok ? r.text() : Promise.reject(r.status))
          .then((html) => {
            // 图片占位前缀替换为包内资源端点
            el.innerHTML = html.replaceAll("__EPUB_RES__",
              `/api/epub-res/${p}?doc=${documentId}&path=`);
            el.dataset.done = "1";
            delete el.dataset.loading;
            io.unobserve(el);
          })
          .catch(() => {
            delete el.dataset.loading;   // 失败允许重试
            el.innerHTML = `<span class="loading">章节加载失败，滚动重试</span>`;
          });
        return;
      }
      if (!el.src) el.src = `/api/page/${p}.svg?doc=${documentId}`;   // SVG 与缩放无关, 加载一次即可
      // 链接层单独标记完成: 切回标签时会重建页面, 恢复后重新拉取
      const ll = el.parentElement && el.parentElement.querySelector(".llayer");
      if (ll && !ll.dataset.done) { loadLinks(p, documentId); return; }
      io.unobserve(el);
    });
  }, { rootMargin: "700px" });
  leftObserver = io;
  left.querySelectorAll(epub ? ".echapter" : "img").forEach((i) => io.observe(i));
}

/* ---------------- 页码跳转 ---------------- */
/* 用几何坐标计算面板内偏移, 不受页眉/标签栏高度影响;
   silent 时不写状态栏(目录点击/进度恢复用) */
function scrollToPage(n, silent) {
  const paneY = (pane, el) =>
    el.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
  suppress.left = suppress.right = performance.now() + 400;
  lastTop.left = lastTop.right = n;
  const l = document.getElementById("L" + n);
  if (l) left.scrollTop = paneY(left, l) - 6;
  const r = document.getElementById("R" + n);
  if (r) {
    right.scrollTop = paneY(right, r) - 6;
    if (!silent) $("#runStatus").textContent = "";
  } else if (!silent) {
    $("#runStatus").textContent = `已跳到原文第 ${n} 页（该页译文尚未生成）`;
  }
}

function jumpToPage() {
  if (!INFO || !INFO.loaded) { openPicker(); return; }
  const n = Number($("#jumpTo").value);
  if (!Number.isInteger(n) || n < 1 || n > INFO.pages) {
    $("#runStatus").textContent = `请输入 1–${INFO.pages} 之间的页码`;
    return;
  }
  scrollToPage(n);
  $("#jumpTo").value = "";
  $("#jumpTo").placeholder = n + " / " + INFO.pages;
}

/* ---------------- 目录大纲 ---------------- */
function renderTOC() {
  const box = $("#tocList");
  const toc = (INFO && INFO.toc) || [];
  box.innerHTML = toc.length
    ? toc.map(([lvl, title, page]) =>
        `<div class="tocitem" data-pg="${page}" title="第 ${page} 页"`
        + ` style="padding-left:${(Math.min(Math.max(lvl, 1), 4) - 1) * 14 + 10}px"`
        + `>${esc(title)}</div>`).join("")
    : `<div class="tocitem" style="color:var(--dim);cursor:default">该文档没有目录</div>`;
}

$("#tocList").addEventListener("click", (e) => {
  const it = e.target.closest("[data-pg]");
  if (it && INFO && INFO.loaded) scrollToPage(+it.dataset.pg, true);
});

/* 切换、关闭、刷新时立即提交防抖中的进度。 */
let progTimer, followTimer;
function flushProgress(t, beacon=false) {
  if (!t || t!==curTab() || !t.info.lib || !left.children?.length) return;
  clearTimeout(progTimer);
  const page=currentPage();
  if (!page || page===t.info.progress) return;
  const body={id:t.info.lib,page};
  t.info.progress=page;
  const url="/api/library/progress";
  if (beacon) navigator.sendBeacon(url,new Blob([JSON.stringify(body)],{type:"application/json"}));
  else libPost(url,body).catch(()=>{ if(t.info.progress===page) t.info.progress=0; });
}
window.addEventListener("pagehide",()=>flushProgress(curTab(),true));
// Viewport widths change when dragging a splitter, toggling QA or resizing the window.
// Capture the page before reflow. Ignore scroll events caused by that reflow.
function rememberViewport(t) {
  if (!left.clientWidth || t.info.fmt !== "pdf") return;
  t.viewport={width:left.clientWidth, pos:topPage(left)};
}
if(typeof ResizeObserver !== "undefined"){
  new ResizeObserver(()=>{
    const t=curTab();
    if(!t || !left.clientWidth || t.info.fmt!=="pdf")return;
    const prev=t.viewport;
    if(prev?.pos && prev.width!==left.clientWidth){
      const {n, frac}=prev.pos;
      const el=document.getElementById("L"+n);
      if(el){
        holdSync(n);
        scrollPaneTo(left,el,frac,0);
        if(syncOn)alignRight(n);
      }
    }
    rememberViewport(t);
  }).observe(left);
}
function readingScroll(){
  const t=curTab();
  if(!t) return;
  if(t.viewport?.width===left.clientWidth) rememberViewport(t);
  clearTimeout(progTimer); clearTimeout(followTimer);
  progTimer=setTimeout(()=>flushProgress(t),500);
  followTimer=setTimeout(()=>smartFollow(t),350);
  const title=right.querySelector(".readerStart h3");
  if(title) title.textContent="从第 "+currentPage()+" 页开始";
  if (INFO?.loaded) $("#jumpTo").placeholder = currentPage()+" / "+INFO.pages;
}
left.addEventListener("scroll",readingScroll,{passive:true});
right.addEventListener("scroll",()=>{if(!left.clientWidth)readingScroll()},{passive:true});

function renderPage(n, items) {
  const box = document.getElementById("R" + n);
  if (!box) return;
  const head = `<span class="pgno">${n} / ${INFO.pages}</span>`;
  // 未翻译的块(按设置跳过的图内标签等)不占据译文版面
  const shown = items.filter((it) => it.dst);
  if (!shown.length) {
    box.innerHTML = head
      + `<div class="skeleton" style="opacity:.4">（本页无正文）</div>`;
    return;
  }
  box.innerHTML = head + shown.map((it) => {
    const bad = it.status === "failed" || it.dst.startsWith("[翻译失败]");
    const dst = tidy(it.dst);
    return `<div data-anchor="${n}-${it.idx}" class="para ${it.kind}${bad ? " err" : ""}${showSrc ? " show-src" : ""}">`
      + `<div class="dst">${esc(dst)}</div>`
      + `<div class="src">${esc(it.src)}</div></div>`;
  }).join("");
}

/* 清理模型返回的多余换行/空白，避免译文出现大量断行 */
function tidy(s) {
  return s.replace(/\r/g, "")
          .replace(/\s*\n\s*/g, " ")
          .replace(/[ \t\u3000]{2,}/g, " ")
          .trim();
}

const esc = (s) => s.replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------------- 滚动同步 ---------------- */
// 滚动同步防振荡: 记录每栏最近一次被"程序滚动"的时间,
// 该栏随后的回弹事件在抑制窗口内忽略; 配合滞回阈值,
// 阻断左右栏因页面高度不同、比例换算舍入造成的来回拉扯(自动漂移)
const suppress = { left: 0, right: 0 };
const lastTop = { left: 0, right: 0 };
function topPage(pane, prefix) {
  const y = pane.scrollTop;
  const kids = pane.children;
  for (let i = 0; i < kids.length; i++) {
    const k = kids[i];
    if (!k.id || !/^[LR]\d+$/.test(k.id)) continue;
    if (k.offsetTop + k.offsetHeight > y + 40) {
      return { n: +k.id.slice(1), frac: (y - k.offsetTop) / (k.offsetHeight || 1) };
    }
  }
  return null;
}
function sync(from, to) {
  if (!syncOn) return;
  const fk = from === left ? "left" : "right";
  const tk = to === left ? "left" : "right";
  // 源栏刚被程序滚动过(它是上一次同步的目标), 忽略其回弹事件
  if (performance.now() < suppress[fk]) return;
  const cur = topPage(from);
  if (!cur) return;
  const tgt = to.querySelector("#" + (to === left ? "L" : "R") + cur.n);
  if (!tgt) return;
  const y = tgt.offsetTop + Math.max(0, cur.frac) * tgt.offsetHeight;
  const pageChanged = cur.n !== lastTop[fk];
  lastTop[fk] = cur.n;
  // 页码没变且偏差很小 -> 不动, 这是阻断振荡的关键滞回
  if (!pageChanged && Math.abs(to.scrollTop - y) < 28) return;
  if (Math.abs(to.scrollTop - y) < 4) return;
  suppress[tk] = performance.now() + 250;
  to.scrollTop = y;
}
left.addEventListener("scroll", () => sync(left, right), { passive: true });
right.addEventListener("scroll", () => sync(right, left), { passive: true });

