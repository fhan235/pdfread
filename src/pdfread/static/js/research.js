/* Verified source links, QA scopes and opt-in visual input. */
function qaFields(t) {
  if (!t) return {};
  const scope = t.scope || "document";
  const s = t.selection;
  return {
    scope,
    page: currentPage(),
    selection: scope === "selection" && s ? { text: s.text, page: s.page } : null,
    others: scope === "compare" ? t.others || [] : [],
  };
}
function answerHTML(text, refs = []) {
  const allowed = new Set(refs);
  return mdRender(text, (fragment) =>
    fragment.replace(/\[D(\d+)P(\d+)B(\d+)\]/g, (key, d, p, b) => {
      if (!allowed.has(key)) return '<span class="unverified">[引用未验证]</span>';
      const tab = tabs.find((t) => t.info.lib === +d);
      const label = tab && tab === curTab() ? "" : "D" + d + " · ";
      return `<button class="refChip" title="${esc(tab ? tabName(tab) : "打开文献 D" + d)}" data-ref="${d}-${p}-${b}">${label}第 ${p} 页 ↗</button>`;
    }),
  );
}
$("#qaList").addEventListener("click", async (e) => {
  const ref = e.target.closest("[data-ref]");
  if (!ref) return;
  const [lib, page, block] = ref.dataset.ref.split("-").map(Number);
  const t = tabs.find((x) => x.info.lib === lib);
  if (t) switchTab(t.id);
  else await openLibDoc(lib);
  const now = curTab();
  if (now?.info.lib !== lib) return;
  await loadReading(now);
  if (now !== curTab()) return;
  const key = page + "-" + (block - 1);
  if (now.anchors?.[key]) focusAnchor(key, "both", true);
  else if (!block) scrollToPage(page);
  else qaStatus("文档结构已变化，无法核对该引用");
});
function researchPane() {
  if (isShelf()) setShelf(false);
  if (!document.body.classList.contains("qa")) toggleQA();
}
function changeScope(scope) {
  const t = curTab();
  if (!t) return;
  t.scope = scope;
  $("#qaScope").value = scope;
  $("#qaPapers").hidden = scope !== "compare";
  $("#qaCoverage").textContent =
    scope === "selection" ? t.selection?.text?.slice(0, 36) || "请先选择原文" : "";
  qaCtxEstimate();
}
$("#qaScope").onchange = (e) => {
  if (e.target.value === "compare") return comparePapers();
  changeScope(e.target.value);
};
$("#hlAsk").onclick = () => {
  const p = pendingMark;
  if (!p) return;
  unpick();
  curTab().selection = { text: p.text, page: p.page };
  discardPending();
  researchPane();
  changeScope("selection");
  $("#qaIn").focus();
};
function comparePapers() {
  const t = curTab();
  if (!t) return openPicker();
  $("#qaScope").value = t.scope || "document";
  const candidates = tabs.filter((x) => x !== t && x.info.fmt === "pdf");
  modal(
    "多篇论文对比",
    `<p>当前论文 · ${esc(tabName(t))}</p>
    <p class="help">选择另外 1 至 5 篇已打开的 PDF。只有点击发送后，才会把各篇相关段落交给问答模型。</p>` +
      (candidates.length
        ? candidates
            .map(
              (o) =>
                `<label class="paperChoice"><input type="checkbox" value="${o.id}" ${t.others?.includes(o.id) ? "checked" : ""}/>${esc(tabName(o))}</label>`,
            )
            .join("") + '<button id="prepareComparison">生成对比问题</button>'
        : '<button id="openAnother">打开更多论文</button>'),
  );
  if (!candidates.length) {
    $("#openAnother").onclick = () => {
      studyBox.close();
      openPicker();
    };
    return;
  }
  $("#prepareComparison").onclick = () => {
    const others = [...studyBody.querySelectorAll("input:checked")].map((x) => x.value);
    if (!others.length || others.length > 5) {
      $("#studyStatus").textContent = "请勾选 1 至 5 篇";
      return;
    }
    t.others = others;
    studyBox.close();
    if ($("#qaAgent").checked) $("#qaAgent").click();
    researchPane();
    changeScope("compare");
    $("#qaIn").value =
      "请用中文 Markdown 表格比较这些论文的核心创新、数据集、训练成本、推理速度、实验指标和局限。每项给出原文引用，未报告的填“未报告”，条件不同的标注不可直接比较。";
    $("#qaIn").focus();
  };
}
$("#btnCompare").onclick = $("#qaPapers").onclick = comparePapers;
$("#btnCode").onclick = () => {
  if (!INFO?.loaded) return openPicker();
  researchPane();
  changeScope("document");
  $("#codeTools").open = true;
  $("#repoName").focus();
};
$("#codeDraft").onclick = () => {
  const repo = $("#repoName")
    .value.trim()
    .replace(/^https?:\/\/github\.com\//i, "")
    .replace(/\/$/, "");
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) {
    qaStatus("请填写 owner/repo 或 GitHub 仓库地址");
    return;
  }
  if (!$("#qaAgent").checked) $("#qaAgent").click();
  changeScope("document");
  $("#qaIn").value =
    `请查阅 GitHub 仓库 ${repo}，${$("#codePreset").value}，给出源文件路径、行号和对应论文依据。`;
  $("#codeTools").open = false;
  $("#qaIn").focus();
};

function cropMode(on) {
  left.classList.toggle("cropping", on);
  $("#btnCrop").classList.toggle("on", on);
  $("#runStatus").textContent = on ? "拖动框选一张图、表格或公式 · Esc 取消" : "";
}
$("#btnCrop").onclick = () => {
  if (!INFO?.loaded) return openPicker();
  if (!left.clientWidth) {
    prefs.layout = "side";
    applyPrefs();
  }
  unpick();
  discardPending();
  cropMode(!left.classList.contains("cropping"));
};
let cropDrag = null;
left.addEventListener("pointerdown", (e) => {
  const wrap = e.target.closest(".imgwrap");
  if (!wrap || e.button !== 0 || !left.classList.contains("cropping")) return;
  e.preventDefault();
  const area = document.createElement("div");
  area.className = "cropArea";
  wrap.appendChild(area);
  wrap.setPointerCapture(e.pointerId);
  cropDrag = { wrap, area, page: +wrap.closest(".pg").id.slice(1), t: curTab(), x: e.clientX, y: e.clientY };
});
function cropCoords(e) {
  const { wrap, x, y, area } = cropDrag,
    bounds = wrap.getBoundingClientRect();
  const axis = (a, b, size) => Math.max(0, Math.min(1, (a - b) / size));
  const [x0, x1] = [x, e.clientX].map((u) => axis(u, bounds.left, bounds.width)).sort((a, b) => a - b);
  const [y0, y1] = [y, e.clientY].map((u) => axis(u, bounds.top, bounds.height)).sort((a, b) => a - b);
  Object.assign(area.style, {
    left: x0 * 100 + "%",
    top: y0 * 100 + "%",
    width: (x1 - x0) * 100 + "%",
    height: (y1 - y0) * 100 + "%",
  });
  return [x0, y0, x1, y1];
}
left.addEventListener("pointermove", (e) => {
  if (cropDrag) cropCoords(e);
});
document.addEventListener("pointercancel", () => {
  cropDrag?.area.remove();
  cropDrag = null;
});
document.addEventListener("pointerup", (e) => {
  if (!cropDrag) return;
  const { t, area, page, wrap } = cropDrag;
  const rect = cropCoords(e);
  area.remove();
  cropDrag = null;
  if (t !== curTab() || !left.classList.contains("cropping")) return;
  const [w, h] = t.info.sizes[page - 1];
  const box = rect.map((v, i) => v * (i % 2 ? h : w));
  if (box[2] - box[0] < 4 || box[3] - box[1] < 4) return;
  cropMode(false);
  const live = modal(
    "框选解读 · 第 " + page + " 页",
    `<div id="cropPreview"></div>
    <div class="help" id="visionInfo">仅在确认后发送选中区域，请使用支持图片的问答模型。</div>
    <div class="flexRow"><select id="cropAction">
      <option value="figure">解读图示</option><option value="formula">解释公式</option>
      <option value="variables">解释变量</option><option value="latex">转 LaTeX</option>
      <option value="table">分析表格</option><option value="compare">比较实验结果</option>
    </select><button id="sendCrop">确认发送选区</button></div>
    <div id="cropAnswer" class="qmsg bot"></div>`,
  );
  const preview = $("#cropPreview"),
    img = wrap.querySelector("img").cloneNode();
  const width = rect[2] - rect[0],
    height = rect[3] - rect[1];
  preview.style.aspectRatio = (w * width) / (h * height);
  preview.style.width = `min(100%, ${(280 * w * width) / (h * height)}px)`;
  Object.assign(img.style, {
    position: "absolute",
    maxWidth: "none",
    width: 100 / width + "%",
    height: 100 / height + "%",
    left: (-100 * rect[0]) / width + "%",
    top: (-100 * rect[1]) / height + "%",
  });
  preview.appendChild(img);
  const model = $("#qaModelSel").value;
  const name = (model === "__custom__" ? $("#qaModel").value.trim() : model) || t.info.model;
  $("#visionInfo").textContent =
    `确认后仅向 ${t.info.provider} 的问答模型（${name}）发送此选区，请确保模型支持图片。`;
  const send = $("#sendCrop");
  send.onclick = () =>
    busyStudy(send, async () => {
      const { answer } = await postJson("/api/study", {
        doc: t.id,
        page,
        box,
        consent: true,
        action: $("#cropAction").value,
      });
      if (live()) $("#cropAnswer").innerHTML = mdRender(answer);
    });
});
left.addEventListener(
  "click",
  (e) => {
    if (studyBox.open || left.classList.contains("cropping")) e.stopImmediatePropagation();
  },
  true,
);
