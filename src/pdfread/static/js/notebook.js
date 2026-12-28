/* Study dialogs keep the initiating document and ignore stale responses. */
const studyBox = $("#studyDialog"),
  studyBody = $("#studyBody");
let dialogSerial = 0;
function modal(title, html) {
  const serial = ++dialogSerial;
  $("#studyStatus").textContent = "";
  $("#studyTitle").textContent = title;
  studyBody.innerHTML = html;
  if (!studyBox.open) studyBox.showModal();
  const t = curTab();
  return () => studyBox.open && dialogSerial === serial && t === curTab();
}
$("#studyClose").onclick = () => studyBox.close();
async function postJson(path, data) {
  const r = await libPost(path, data);
  if (!r.ok) throw new Error(await errText(r));
  return r.json();
}
let studyRequests = 0;
async function busyStudy(action, work) {
  studyRequests++;
  const serial = dialogSerial;
  $("#studyStatus").textContent = "正在处理…";
  action.disabled = true;
  try {
    await work();
    if (serial === dialogSerial) $("#studyStatus").textContent = "";
  } catch (e) {
    if (serial === dialogSerial) $("#studyStatus").textContent = String(e);
  } finally {
    studyRequests--;
    action.disabled = false;
  }
}
function downloadText(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name.replace(/[\\/:*?"<>|]/g, "_");
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
const colors = { yellow: "重要结论", green: "方法创新", blue: "术语定义", pink: "待验证" };
function excerptMarkdown(t, items) {
  return (
    "# " +
    tabName(t) +
    " · 摘录\n\n" +
    items
      .map(
        (m) =>
          `## 第 ${m.page} 页 · ${colors[m.color]} · ${new Date(m.created * 1000).toLocaleString()}\n\n` +
          [
            ["原文", m.original],
            ["译文", m.translation],
            ["笔记", m.note],
            ["AI 解释", m.explanation],
          ]
            .filter((x) => x[1])
            .map(([label, value]) => "**" + label + "**\n\n" + value)
            .join("\n\n"),
      )
      .join("\n\n---\n\n")
  );
}
async function notes(editId) {
  const t = curTab();
  if (!t) return openPicker();
  const live = modal("摘录与笔记", "正在读取…");
  try {
    const r = await fetch("/api/highlights?doc=" + t.id);
    if (!r.ok) throw new Error(await errText(r));
    const { items } = await r.json();
    if (!live()) return;
    if (editId && items.some((m) => m.id === editId)) return editNote(items.find((m) => m.id === editId));
    studyBody.innerHTML =
      `<div class="flexRow"><span>${items.length} 条摘录</span><button id="notesExport" ${items.length ? "" : "disabled"}>导出 Markdown</button></div>` +
      (items.length
        ? items
            .map(
              (m) => `<div class="noteCard ${m.color}">
        <div class="flexRow"><button class="ghost" data-locate="${m.id}">第 ${m.page} 页 ↗</button><span>${colors[m.color]} · ${new Date(m.created * 1000).toLocaleDateString()}</span>
        <button class="ghost" data-edit="${m.id}">编辑笔记</button></div>
        <p>${esc(m.original || "早期划线 · 可定位到原页")}</p>
        ${[
          ["译文", m.translation],
          ["笔记", m.note],
          ["AI 解释", m.explanation],
        ]
          .filter(([, value]) => value)
          .map(([name, value]) => `<p><strong>${name}</strong> ${esc(value)}</p>`)
          .join("")}</div>`,
            )
            .join("")
        : "<p>拖选 PDF 中的文字后点击「划线」，也可点击译文后收藏选段。</p>");
    $("#notesExport").onclick = () => downloadText(tabName(t) + "-摘录.md", excerptMarkdown(t, items));
    studyBody
      .querySelectorAll("[data-edit]")
      .forEach((b) => (b.onclick = () => editNote(items.find((m) => m.id === +b.dataset.edit))));
    studyBody.querySelectorAll("[data-locate]").forEach(
      (b) =>
        (b.onclick = () => {
          const m = items.find((x) => x.id === +b.dataset.locate);
          studyBox.close();
          jumpToLink(m.page, m.rects[0][1]);
        }),
    );
  } catch (e) {
    if (live()) studyBody.textContent = String(e);
  }
}
function editNote(m) {
  const t = curTab();
  const fields = [
    ["original", "原文"],
    ["translation", "译文"],
    ["note", "个人笔记"],
    ["explanation", "AI 解释"],
  ];
  const live = modal(
    "第 " + m.page + " 页 · " + colors[m.color],
    fields
      .map(
        ([id, label]) =>
          `<label>${label}<textarea id="field-${id}" maxlength="20000" rows="3">${esc(m[id] || "")}</textarea></label>`,
      )
      .join("") +
      `<div class="flexRow"><button id="noteTr" class="ghost">翻译原文</button><button id="noteAi" class="ghost">AI 解释</button><button id="saveNote">保存笔记</button></div>`,
  );
  for (const id of ["noteTr", "noteAi"]) {
    const b = $("#" + id);
    b.onclick = () =>
      busyStudy(b, async () => {
        const data = await postJson("/api/study", {
          doc: t.id,
          action: id === "noteTr" ? "translate" : "explain",
          text: $("#field-original").value,
        });
        if (live()) $(id === "noteTr" ? "#field-translation" : "#field-explanation").value = data.answer;
      });
  }
  $("#saveNote").onclick = () =>
    busyStudy($("#saveNote"), async () => {
      const values = Object.fromEntries(fields.map(([id]) => [id, $("#field-" + id).value]));
      await postJson("/api/highlights/note", { doc: t.id, id: m.id, ...values });
      const mark = findMark(m.id);
      if (mark) Object.assign(mark.m, values);
      if (live()) notes();
    });
}
$("#btnNotes").onclick = () => notes();
$("#hlNote").onclick = () => {
  hideHlPop();
  notes(+$("#hlPop").dataset.hid);
};

function selected(t) {
  const s = t.selection;
  if (!s) return null;
  const item = t.anchors[s.page + "-" + s.idx];
  if (!item?.rects?.length) return null;
  const dst =
    (t.view === "polished" ? t.polished : t.translated)[s.page]?.find((p) => p.idx === s.idx)?.dst || "";
  return { ...s, item, dst };
}
async function clipSelection(extra = {}) {
  const t = curTab(),
    s = selected(t);
  if (!s) return;
  const first = s.item.rects[0]?.[0] || s.page;
  const rects = s.item.rects.filter((r) => r[0] === first).map((r) => r.slice(1));
  const m = await postJson("/api/highlights", {
    doc: t.id,
    page: first,
    rects,
    color: hlColor,
    original: s.text,
    translation: extra.translation || s.dst,
  });
  if (curTab() !== t) return;
  const bag = (marksByDoc[t.id] ||= {});
  (bag[first] ||= []).push(m);
  renderMarks(first);
  editNote({ ...m, ...extra });
}
$("#clipPara").onclick = () => clipSelection().catch((e) => ($("#runStatus").textContent = String(e)));
function askStudy(action, title) {
  const t = curTab(),
    s = selected(t);
  if (!s) return;
  const live = modal(
    title,
    `<div class="quote">${esc(s.text)}</div><div id="studyResult" class="qmsg bot"></div><button id="keepResult" hidden>保存到摘录</button>`,
  );
  busyStudy($("#keepResult"), async () => {
    const { answer } = await postJson("/api/study", { doc: t.id, action, text: s.text });
    if (!live()) return;
    $("#studyResult").innerHTML = mdRender(answer);
    const keep = $("#keepResult");
    keep.hidden = false;
    keep.onclick = () =>
      busyStudy(keep, () =>
        clipSelection(action === "explain" ? { explanation: answer } : { translation: answer }),
      );
  });
}
$("#explain").onclick = () => askStudy("explain", "通俗解释");
$("#retranslate").onclick = () => askStudy("translate", "重译选段");
$("#formal").onclick = () => askStudy("academic", "学术翻译");

function resetCache(t) {
  cancelTask(t, "");
  t.epoch++;
  t.loading = null;
  t.index = null;
  t.anchors = {};
  t.lineMap = {};
  t.translated = {};
  t.polished = {};
  t.view = "pages";
  t.pending = [];
  t.selection = null;
  t.locked = null;
  if (curTab() === t) {
    unpick();
    drawTranslations(t);
    loadReading(t);
  }
}
async function terms(seed = "") {
  const t = curTab();
  if (!t) return openPicker();
  const live = modal(
    "术语表",
    `<div class="termForm">
    <input id="termSrc" maxlength="100" placeholder="英文术语" value="${esc(seed.slice(0, 100))}" />
    <input id="termDst" maxlength="180" placeholder="指定译法"/>
    <select id="termScope"><option value="paper">本篇</option><option value="global">全局</option></select>
    <button id="termSave">保存</button></div>
    <div class="help">本篇译法优先。修改后将切换翻译缓存并停止相关任务。原词与译法相同表示保留英文。</div>
    <button id="termAuto" class="ghost">AI 提取候选 · 抽取全篇样本</button>
    <div id="termChoices"></div><div id="termList"></div>`,
  );
  async function save(source, target, scope, remove = false) {
    if (tabs.some((x) => x.running && (x === t || scope === "global")) && !confirm("将暂停相关翻译，继续？"))
      return;
    const data = await postJson("/api/terms", { doc: t.id, scope, source, target, remove });
    for (const tab of tabs)
      if (tab.info.fmt === "pdf" && (scope === "global" || tab === t) && tab.translated) resetCache(tab);
    if (live()) {
      $("#termSrc").value = $("#termDst").value = "";
      render(data.items);
    }
  }
  function render(items, candidate = false) {
    const list = candidate ? $("#termChoices") : $("#termList");
    list.innerHTML = items
      .map(
        (v, i) => `<div class="termRow">
      <button class="ghost" data-use="${i}">${esc(v.source)} → ${esc(v.target)}</button>
      <small>${candidate ? "点击填入" : v.scope === "paper" ? "本篇" : "全局"}</small>
      ${candidate ? "" : `<button class="ghost" data-remove="${i}">移除</button>`}</div>`,
      )
      .join("");
    list.querySelectorAll("[data-use]").forEach(
      (b) =>
        (b.onclick = () => {
          const x = items[b.dataset.use];
          $("#termSrc").value = x.source;
          $("#termDst").value = x.target;
          $("#termScope").value = x.scope || "paper";
        }),
    );
    list.querySelectorAll("[data-remove]").forEach(
      (b) =>
        (b.onclick = () => {
          const x = items[b.dataset.remove];
          busyStudy(b, () => save(x.source, x.target, x.scope, true));
        }),
    );
  }
  $("#termSave").onclick = () =>
    busyStudy($("#termSave"), () => save($("#termSrc").value, $("#termDst").value, $("#termScope").value));
  $("#termAuto").onclick = () =>
    busyStudy($("#termAuto"), async () => {
      await loadReading(t);
      if (!t.index) throw new Error("无法读取文档原文");
      const pages = t.index.filter((p) => p.length);
      const text = pages
        .map((p) =>
          p
            .map((x) => x.src)
            .join(" ")
            .slice(0, Math.floor(18000 / pages.length)),
        )
        .join(" ")
        .slice(0, 20000);
      const data = await postJson("/api/study", { doc: t.id, action: "terms", text });
      if (live()) render(data.items, true);
    });
  try {
    const r = await fetch("/api/terms?doc=" + t.id);
    if (!r.ok) throw new Error(await errText(r));
    const data = await r.json();
    if (live()) render(data.items);
  } catch (e) {
    if (live()) $("#studyStatus").textContent = String(e);
  }
}
$("#btnTerms").onclick = () => terms();
$("#hlTerm").onclick = () => {
  if (pendingMark) terms(pendingMark.text);
  discardPending();
};
