/* PDF paragraph ↔ line boxes. Source offsets remain valid across zoom and stitching. */
function indexAnchors(t) {
  t.lineMap = {};
  t.anchors = {};
  t.index.forEach((items, i) =>
    items.forEach((p) => {
      const key = i + 1 + "-" + p.idx;
      t.anchors[key] = p;
      for (const [page, ...r] of p.rects || []) (t.lineMap[page] ||= []).push({ key, r });
    }),
  );
}
function updateStudy(t) {
  const pdf = t?.info.fmt === "pdf";
  document
    .querySelectorAll(
      '[data-run="smart"],[data-run="quick"],#qaScope option[value="compare"],#qaScope option[value="selection"]',
    )
    .forEach((el) => (el.hidden = !pdf));
  for (const id of ["btnCrop", "btnNotes", "btnTerms", "btnCompare", "btnCode"]) $("#" + id).hidden = !pdf;
  if (!t || t.id !== $("#anchorTools").dataset?.doc) {
    $("#anchorTools").hidden = true;
    $("#findBar").hidden = true;
    $("#btnCrop").classList.remove("on");
    left.classList.remove("cropping");
  }
  if (t) {
    $("#anchorTools").dataset.doc = t.id;
    if (t.locked && t.anchors?.[t.locked]) {
      $("#lockPara").textContent = "解锁";
      $("#anchorTools").hidden = !pdf || !$("#findBar").hidden;
    }
    $("#qaScope").value = t.scope || "document";
    $("#qaPapers").hidden = t.scope !== "compare";
    $("#qaCoverage").textContent = "";
    $("#qaIn").placeholder = t.scope === "selection" ? "就选区提问…" : "就当前文档提问，Enter 发送";
  }
}
function pickedLine(e) {
  const t = curTab(),
    wrap = e.target.closest(".imgwrap");
  if (!wrap || !t?.lineMap || !right.clientWidth || e.target.closest(".plink,.hl")) return;
  const n = +wrap.closest(".pg").id.slice(1);
  const { x, y } = pagePoint(wrap, n, e, t.info.sizes);
  return t.lineMap[n]?.find(({ r }) => x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3])?.key;
}
// 只认当前视图里实际显示的成功译文，其他页的缓存和翻译失败提示都不算。
function pairedParagraph(key) {
  if (!key || !right.clientWidth || !right.clientHeight) return null;
  const page = document.getElementById("R" + key.split("-")[0]);
  const paragraph = page?.querySelector(`.para[data-anchor="${key}"]:not(.err)`);
  return paragraph?.querySelector(".dst")?.textContent.trim() ? paragraph : null;
}
function refreshAnchor(t) {
  if (!t || t !== curTab()) return;
  const s = t.selection;
  // 拖选文字的问答选区没有段落编号，关闭译文栏时保留它。
  if (s?.idx != null && !pairedParagraph(s.page + "-" + s.idx)) return unpick();
  if (t.locked || t.hoverKey) paintAnchor(t.locked || null, true);
}
function paintAnchor(key = null, stick = false) {
  const t = curTab();
  if (!t || (t.locked && !stick)) return;
  if (t.hoverKey === key && !stick) return;
  const paragraph = pairedParagraph(key);
  if (!paragraph && !t.hoverKey && !stick) return;
  t.hoverKey = paragraph ? key : null;
  left.querySelectorAll(".alignedBox").forEach((el) => el.remove());
  right.querySelectorAll(".aligned").forEach((el) => el.classList.remove("aligned"));
  const item = t.anchors?.[key];
  if (!paragraph || !item) return;
  for (const [page, x, y, x1, y1] of item.rects || []) {
    const wrap = $("#L" + page + " .imgwrap");
    if (!wrap) continue;
    const [w, h] = t.info.sizes[page - 1];
    const div = document.createElement("div");
    div.className = "alignedBox";
    Object.assign(div.style, {
      left: (x / w) * 100 + "%",
      top: (y / h) * 100 + "%",
      width: ((x1 - x) / w) * 100 + "%",
      height: ((y1 - y) / h) * 100 + "%",
    });
    wrap.appendChild(div);
  }
  paragraph.classList.add("aligned");
}
function focusAnchor(key, from = "both", remember = false) {
  const t = curTab(),
    p = t?.anchors?.[key];
  if (!p) return;
  const [page, idx] = key.split("-").map(Number);
  const box = p.rects?.[0];
  const paragraph = pairedParagraph(key);
  // 搜索和引用仍可跳到未译原文，普通点击不滚动、不锁定。
  if (!paragraph && from !== "both") {
    if (t.selection?.idx != null) unpick();
    return;
  }
  // Align the counterpart with the selected line, keeping the page header in view
  // when the matching passage is near the top of its page.
  const margin = (pane, el, pg, desired, delta = 0) => {
    const available = el.getBoundingClientRect().top - pg.getBoundingClientRect().top + delta;
    return Math.min(available + 6, Math.max(20, Math.min(desired, pane.clientHeight - 85)));
  };
  if (remember && t.info.fmt === "pdf") jumpToLink(box?.[0] || page, box?.[2] || 0);
  else if (from !== "left") {
    if (box) {
      const [n, , y] = box;
      const wrap = $("#L" + n + " .imgwrap");
      if (wrap) {
        const frac = y / t.info.sizes[n - 1][1];
        const desired =
          from === "right" && paragraph
            ? paragraph.getBoundingClientRect().top - right.getBoundingClientRect().top + 6
            : 60;
        scrollPaneTo(
          left,
          wrap,
          frac,
          margin(left, wrap, wrap.closest(".pg"), desired, frac * wrap.offsetHeight),
        );
      }
    } else scrollToPage(page, true);
  }
  holdSync(page);
  if (from !== "right") {
    const pg = $("#R" + page);
    if (pg) {
      const counterpart = paragraph || pg;
      const wrap = box && $("#L" + box[0] + " .imgwrap");
      const desired =
        from === "left" && wrap
          ? wrap.getBoundingClientRect().top -
            left.getBoundingClientRect().top +
            (box[2] / t.info.sizes[box[0] - 1][1]) * wrap.offsetHeight -
            6
          : 55;
      scrollPaneTo(right, counterpart, 0, margin(right, counterpart, pg, desired));
    }
  }
  rememberViewport(t);
  if (!paragraph) {
    if (!remember && box) flashTarget(box[0], box[2] / t.info.sizes[box[0] - 1][1]);
    return unpick();
  }
  t.selection = { page, idx, text: p.src };
  if (t.scope === "selection") $("#qaCoverage").textContent = p.src.slice(0, 36);
  t.locked = key;
  paintAnchor(key, true);
  $("#lockPara").textContent = "解锁";
  $("#anchorTools").hidden = t.info.fmt !== "pdf";
}
function unpick() {
  const t = curTab();
  if (t) {
    t.locked = null;
    t.selection = null;
    paintAnchor(null, true);
    if (t.scope === "selection") $("#qaCoverage").textContent = "请先选择原文";
  }
  $("#anchorTools").hidden = true;
}
left.addEventListener("mousemove", (e) => {
  if (e.buttons || left.classList.contains("cropping")) return;
  paintAnchor(pickedLine(e));
});
left.addEventListener("mouseleave", () => paintAnchor(null));
right.addEventListener("mouseover", (e) => paintAnchor(e.target.closest("[data-anchor]")?.dataset.anchor));
right.addEventListener("mouseleave", () => paintAnchor(null));
left.addEventListener("click", (e) => {
  if (
    pendingMark ||
    e.detail > 1 ||
    (linkDown && Math.hypot(e.clientX - linkDown.x, e.clientY - linkDown.y) > 4)
  )
    return;
  const key = pickedLine(e);
  if (key) focusAnchor(key, "left");
});
right.addEventListener("click", (e) => {
  const key = e.target.closest("[data-anchor]")?.dataset.anchor;
  if (key && !window.getSelection()?.toString() && INFO?.fmt === "pdf") focusAnchor(key, "right");
});
$("#lockPara").onclick = () => {
  const t = curTab();
  if (t.locked) {
    t.locked = null;
    $("#lockPara").textContent = "锁定";
  } else if (t.selection) focusAnchor(t.selection.page + "-" + t.selection.idx);
};
$("#dismissPara").onclick = unpick;

function findIn(t, query, scope) {
  const q = query.trim().toLowerCase(),
    hits = [];
  if (!q || !t?.index) return hits;
  for (const [key, p] of Object.entries(t.anchors)) {
    const [page, idx] = key.split("-").map(Number);
    const dst = (t.view === "polished" ? t.polished : t.translated)[page]?.find((x) => x.idx === idx)?.dst;
    for (const [type, text] of [
      ["src", p.src],
      ["dst", dst],
    ]) {
      if (!text || (scope !== "all" && scope !== type)) continue;
      const lower = text.toLowerCase();
      for (let at = lower.indexOf(q); at !== -1; at = lower.indexOf(q, at + q.length))
        hits.push({ key, page, type, text, at, len: q.length });
    }
  }
  return hits;
}
function findStep(dir = 0) {
  const t = curTab();
  if (!t || $("#findBar").hidden) return;
  if (!dir || !t.hits) {
    t.hits = findIn(t, $("#findText").value, $("#findScope").value);
    t.hit = -1;
  }
  const count = t.hits.length;
  $("#findCount").textContent = "0 处";
  $("#findPreview").textContent = "";
  if (!count) {
    unpick();
    return;
  }
  t.hit = (t.hit + (dir || 1) + count) % count;
  const h = t.hits[t.hit];
  $("#findCount").textContent =
    `${t.hit + 1} / ${count} · 第 ${h.page} 页 · ${h.type === "src" ? "原文" : "译文"}`;
  $("#findPreview").innerHTML =
    esc(h.text.slice(Math.max(0, h.at - 35), h.at)) +
    "<mark>" +
    esc(h.text.slice(h.at, h.at + h.len)) +
    "</mark>" +
    esc(h.text.slice(h.at + h.len, h.at + h.len + 55));
  focusAnchor(h.key);
  $("#anchorTools").hidden = true;
}
$("#btnFind").onclick = async () => {
  const t = curTab();
  if (!t) return openPicker();
  $("#findBar").hidden = false;
  $("#findText").focus();
  $("#findText").select();
  await loadReading(t);
  if (t === curTab()) findStep();
};
$("#findNext").onclick = () => findStep(1);
$("#findPrev").onclick = () => findStep(-1);
$("#findText").oninput = $("#findScope").onchange = () => findStep();
$("#findClose").onclick = () => {
  $("#findBar").hidden = true;
  unpick();
};
document.addEventListener("keydown", (e) => {
  if ($("#studyDialog").open) return;
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f" && INFO?.loaded) {
    e.preventDefault();
    $("#btnFind").click();
  }
  if (e.key === "Escape") {
    if (!$("#findBar").hidden) $("#findClose").click();
    else unpick();
    left.classList.remove("cropping");
    $("#btnCrop").classList.remove("on");
    closeMenus();
  }
  if (e.target.id === "findText" && e.key === "Enter" && !e.isComposing) findStep(e.shiftKey ? -1 : 1);
});

function closeMenus(except) {
  document.querySelectorAll("header details[open]").forEach((d) => {
    if (d !== except) d.open = false;
  });
}
document.addEventListener("click", (e) => {
  const button = e.target.closest("button");
  closeMenus(!button || button.closest(".zoomctl") ? e.target.closest("details") : null);
  const mode = button?.closest("header") && button.dataset.run;
  if (!mode) return;
  const t = curTab();
  if (t?.job || t?.smart) cancelTask(t);
  if (t) t.view = "pages";
  run(mode);
});
