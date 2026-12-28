/* Only library IDs and reading state cross an update. Never store provider settings. */
function updateBlocker() {
  if (tabs.some((t) => t.running || t.job)) return "翻译或润色仍在进行";
  if (qaBusy || studyRequests) return "AI 仍在处理请求";
  if (studyBox.open) return "请先保存笔记并关闭研读窗口";
  if (pendingMark) return "请先完成当前标记";
  if ($("#busy").classList.contains("on") && !$("#busy").classList.contains("err")) return "文档仍在加载";
  return "";
}

function readingSession() {
  const active = curTab();
  const layout = {};
  for (const key of ["layout", "layoutPrev", "zoom", "leftPct", "qa", "toc", "lib", "libW", "qaW"])
    layout[key] = prefs[key];
  return {
    layout,
    syncOn,
    showSrc,
    active: active?.info.lib,
    tabs: tabs
      .filter((t) => t.info.lib)
      .map((t) => ({
        lib: t.info.lib,
        pos: t === active && left.clientWidth ? panePos(left, "L") : t.pos,
        rpos: t === active && right.clientWidth ? panePos(right, "R") : t.rpos,
        scrollX: t === active ? left.scrollLeft : t.scrollX,
        qaDraft: t === active ? $("#qaIn").value : t.qaDraft,
        mode: t.mode,
        pending: t.job && !t.job.polish ? [...t.job.remaining, ...t.job.failed] : t.pending,
        pStart: t === active ? $("#pStart").value : t.pStart,
        pEnd: t === active ? $("#pEnd").value : t.pEnd,
      })),
  };
}

async function recoverReading(session) {
  const restored = [];
  const missed = [];
  for (const row of session.tabs) {
    try {
      const info = await postJson("/api/library/open", { id: row.lib });
      const t = { id: info.doc, info, visited: false };
      initReading(t);
      for (const key of ["pos", "rpos", "scrollX", "qaDraft", "mode", "pStart", "pEnd"])
        if (row[key] != null) t[key] = row[key];
      t.pending = (row.pending || []).filter((n) => Number.isInteger(n) && n >= 1 && n <= info.pages);
      if (t.pending.length) t.message = "翻译已暂停，点击「继续翻译」后才会请求模型";
      restored.push(t);
    } catch {
      missed.push(row);
    }
  }
  if (restored.length) {
    tabs = [...restored, ...tabs.filter((t) => !restored.some((r) => r.id === t.id))];
    for (const key of Object.keys(session.layout || {}))
      if (["layout", "layoutPrev", "zoom", "leftPct", "qa", "toc", "lib", "libW", "qaW"].includes(key))
        prefs[key] = session.layout[key];
    syncOn = session.syncOn !== false;
    showSrc = !!session.showSrc;
    $("#btnSync").textContent = "同步: " + (syncOn ? "开" : "关");
    if (isShelf()) setShelf(false);
    if (!prefs.lib) showReader();
    savePrefs();
    applyPrefs();
    restoreTab(restored.find((t) => t.info.lib === session.active) || restored[0]);
    renderTabs();
  }
  if (missed.length) {
    await postJson("/api/update/restored", { missing: missed.map((row) => row.lib) });
    $("#runStatus").textContent = missed.length + " 篇文档未能打开，已保留阅读现场，下次启动重试";
  } else await postJson("/api/update/restored", {});
}

function exitPayload() {
  return {
    version: UPDATE.latest,
    busy: !!updateBlocker(),
    session: updatePrefs.restore ? readingSession() : null,
  };
}

window.addEventListener("pagehide", () => {
  if (exitArmed && !installingUpdate) {
    const payload = new Blob([JSON.stringify(exitPayload())], { type: "application/json" });
    if (!navigator.sendBeacon("/api/update/session", payload)) {
      // Large drafts can exceed the browser beacon limit. Keep the downloaded update for next time.
      navigator.sendBeacon("/api/update/exit", new Blob(["{}"], { type: "application/json" }));
    }
  }
});

function closeTaskStreams() {
  for (const t of tabs) t.job?.stream?.close();
}

async function requestQuit(native = false) {
  if (installingUpdate) return;
  if (exitArmed) {
    if (updateBlocker()) {
      alert(updateBlocker() + "。请完成后再退出，或在更新窗口取消退出时安装。");
      return;
    }
    if (native || confirm("退出并安装已下载的更新？安装后不会重新打开。")) await installUpdate(false);
    return;
  }
  const warning = updateBlocker();
  if (!native && !confirm((warning ? warning + "，" : "") + "确定退出 pdfread 吗？")) return;
  flushProgress(curTab(), true);
  closeTaskStreams();
  $("#bye").classList.add("on");
  document.title = "pdfread 已退出";
  try {
    await fetch("/api/shutdown", { method: "POST" });
  } catch {}
}
