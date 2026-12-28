/* Update panel state is independent of the modal's visibility. */
let UPDATE = null,
  updatePrefs = { check: true, hours: 24, retry: true, restore: true, rollback: true, remind: 0 };
let exitArmed = false,
  installingUpdate = false,
  waitingUpdate = false,
  updateTask = "",
  updatePaused = false;
let updateMessage = "",
  updatePage = "release",
  updateChecked = 0,
  checkingUpdate = false,
  updateError = false;
const updateApi = "/api/update/";
const mb = (n) => (n / 1048576).toFixed(1) + " MB";
const stamp = (t) => (t ? new Date(t * 1000).toLocaleString() : "尚未检查");

async function getUpdate(path) {
  const r = await fetch(updateApi + path);
  if (!r.ok) throw Error(await errText(r));
  return r.json();
}
function hint(message, error = false) {
  $("#updCheckHint").textContent = message;
  $("#updCheckHint").className = "hint " + (error ? "bad" : "ok");
}
function updateStatus(message, error = false) {
  updateMessage = message;
  updateError = error;
  if (updatePage === "release") {
    $("#updHint").textContent = message;
    $("#updHint").className = "hint" + (error ? " bad" : "");
  }
}
function showUpdateButton() {
  const btn = $("#btnUpdate");
  const visible =
    UPDATE?.newer &&
    (exitArmed ||
      waitingUpdate ||
      updateTask ||
      (updatePrefs.skip !== UPDATE.latest && updatePrefs.remind < Date.now()));
  btn.style.display = visible ? "" : "none";
  let label = "新版";
  if (UPDATE?.ready) label = UPDATE.apply_block ? "已下载" : "重启更新";
  if (updatePaused) label = "继续下载";
  if (updateTask) label = "下载中";
  if (waitingUpdate) label = "等待更新";
  if (exitArmed) label = "退出时更新";
  btn.textContent = label;
  if (UPDATE?.newer) btn.title = "v" + UPDATE.current + " → v" + UPDATE.latest;
}
function action(parent, id, text, handler, primary = false) {
  const btn = document.createElement("button");
  btn.id = id;
  btn.type = "button";
  btn.textContent = text;
  if (!primary) btn.className = "ghost";
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      await handler();
    } catch (e) {
      $("#updHint").textContent = e.message;
      hint(e.message, true);
    } finally {
      btn.disabled = false;
    }
  };
  $(parent).appendChild(btn);
}
function beginPanel(mode, title, subtitle, meta) {
  updatePage = mode;
  $("#updTitle").textContent = title;
  $("#updVer").textContent = subtitle;
  $("#updMeta").textContent = meta;
  $("#updNotes").replaceChildren();
  $("#updHint").textContent = "";
  $("#updBar").hidden = true;
  $("#updActions").replaceChildren();
  $("#updLinks").replaceChildren();
  $("#upd").classList.add("on");
}
function addNotes(title, text) {
  const section = document.createElement("section");
  const heading = document.createElement("strong");
  heading.textContent = title;
  section.appendChild(heading);
  for (const line of text.split(/^## (?:下载|安装|注意|构建说明)/m)[0].split("\n")) {
    const cleaned = line
      .trim()
      .replace(/^[-*]\s+/, "")
      .replace(/[*\x60]/g, "")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
    if (!cleaned || cleaned.startsWith("|")) continue;
    const el = document.createElement(cleaned.startsWith("#") ? "h4" : "p");
    el.textContent = cleaned.replace(/^#+\s*/, "");
    section.appendChild(el);
  }
  $("#updNotes").appendChild(section);
}
function newerVersion(version, current) {
  const a = version.split(".").map(Number),
    b = current.split(".").map(Number);
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i];
  return false;
}
function openUpdateDialog() {
  if (!UPDATE?.newer) return;
  const d = UPDATE;
  beginPanel(
    "release",
    d.ready ? "更新已就绪" : "发现新版本",
    "v" + d.current + "  →  v" + d.latest,
    [d.platform, d.size ? mb(d.size) : "", d.ready ? "已验证签名与安装包" : ""].filter(Boolean).join(" · "),
  );
  const rows = (d.history || []).filter((x) => newerVersion(x.version, d.current));
  if (rows.length) for (const row of rows) addNotes("v" + row.version, row.notes);
  else addNotes("本次更新", d.notes || "请前往发布页查看完整更新说明。");
  updateStatus(updateMessage || d.apply_block || d.error || "", updateError || !!d.error);
  renderActions();
}
function renderActions() {
  showUpdateButton();
  if (updatePage !== "release" || !UPDATE) return;
  const d = UPDATE;
  $("#updLinks").replaceChildren();
  $("#updActions").replaceChildren();
  $("#updBar").hidden = !updateTask;
  if (installingUpdate) return;
  const add = (id, text, handler, primary) => action("#updActions", id, text, handler, primary);
  const link = (id, text, handler) => action("#updLinks", id, text, handler);
  link("updPage", "查看发布页", () => window.open(d.page_url, "_blank", "noopener"));
  if (updateTask) {
    add("updPause", "暂停下载", async () => {
      await postJson(updateApi + "pause?task=" + updateTask, {});
      if (updateTask) updateStatus("正在暂停…");
    });
    add("updBackground", "后台下载", closeUpdate, true);
    return;
  }
  if (exitArmed || waitingUpdate) {
    add("updCancel", "取消安排", async () => {
      waitingUpdate = false;
      await armExit(false);
    });
    add("updApply", "立即重启更新", () => installUpdate(true), true);
    return;
  }
  link("updSkip", "忽略此版本", () => deferUpdate(true));
  link("updLater", "稍后提醒", () => deferUpdate(false));
  if (d.ready) {
    if (d.apply_block) add("updFolder", "打开下载目录", openDownloads, true);
    else {
      add("updExit", "退出时更新", () => armExit(true));
      add("updApply", updateBlocker() ? "任务结束后更新" : "立即重启更新", () => installUpdate(true), true);
    }
  } else {
    if (!d.asset_url || d.error) add("updRetry", "重新检查", () => checkUpdate(true), true);
    else {
      if (!d.apply_block) add("updDl", "仅下载", () => downloadUpdate(true));
      add(
        "updApply",
        updatePaused ? "继续下载" : d.apply_block ? "下载安装包" : "下载并更新",
        () => downloadUpdate(!!d.apply_block),
        true,
      );
    }
  }
}
function closeUpdate() {
  if (installingUpdate) return;
  $("#upd").classList.remove("on");
}
$("#btnUpdate").onclick = openUpdateDialog;
$("#updClose").onclick = closeUpdate;
$("#upd").addEventListener("click", (e) => {
  if (e.target.id === "upd") closeUpdate();
});
document.addEventListener(
  "keydown",
  (e) => {
    if (e.key === "Escape" && $("#upd").classList.contains("on")) {
      e.preventDefault();
      e.stopImmediatePropagation();
      closeUpdate();
    }
  },
  true,
);

async function saveUpdatePrefs(changes) {
  updatePrefs = await postJson(updateApi + "preferences", changes);
  syncUpdatePrefs();
  showUpdateButton();
}
function syncUpdatePrefs() {
  for (const el of document.querySelectorAll("[data-update]")) el.checked = !!updatePrefs[el.dataset.update];
  $("#updHours").value = String(updatePrefs.hours);
}
async function deferUpdate(skip) {
  await saveUpdatePrefs(skip ? { skip: UPDATE.latest } : { remind: Date.now() + 86400000 });
  closeUpdate();
}
for (const el of document.querySelectorAll("[data-update],#updHours")) {
  el.onchange = async () => {
    const key = el.dataset.update || "hours",
      value = key === "hours" ? Number(el.value) : el.checked;
    try {
      await saveUpdatePrefs(key === "onExit" ? { onExit: value, manual: "" } : { [key]: value });
      if (key === "onExit" && UPDATE?.ready && !UPDATE.apply_block) await armExit(value);
      if (key === "autoDownload" && value && updatePrefs.check) void checkUpdate(false);
      hint("更新偏好已保存");
    } catch (e) {
      syncUpdatePrefs();
      hint(e.message, true);
    }
  };
}

async function checkUpdate(force) {
  if (checkingUpdate || installingUpdate) return;
  if (!force && $("#upd").classList.contains("on") && updatePage === "release") return;
  if (exitArmed || waitingUpdate || updateTask) {
    if (force) openUpdateDialog();
    return;
  }
  checkingUpdate = true;
  if (force) hint("正在检查更新…");
  try {
    const d = await getUpdate("check?force=1");
    if (d.error || !d.latest) {
      if (force) {
        const msg = d.error || "未获取到版本信息，请检查网络或代理";
        hint(msg, true);
        updateStatus(msg, true);
        if (UPDATE?.ready) openUpdateDialog();
      }
      return;
    }
    if (updateTask || exitArmed || installingUpdate) return;
    updateChecked = Date.now();
    if (d.latest !== UPDATE?.latest) {
      updatePaused = false;
      updateStatus("");
    }
    if (!force && $("#upd").classList.contains("on") && updatePage === "release") return;
    UPDATE = d;
    $("#verNow").textContent = "版本 v" + d.current;
    showUpdateButton();
    if (force) {
      hint(d.newer ? "发现新版本 v" + d.latest : "已是最新版本 v" + d.current);
      if (d.newer) openUpdateDialog();
    } else if (
      d.newer &&
      !d.ready &&
      !d.apply_block &&
      updatePrefs.autoDownload &&
      updatePrefs.skip !== d.latest &&
      updatePrefs.remind < Date.now() &&
      !updatePaused
    ) {
      void downloadUpdate(false, true);
    }
  } catch {
    if (force) hint("检查失败，请检查网络或代理设置", true);
  } finally {
    checkingUpdate = false;
  }
}
$("#btnCheckUpd").onclick = () => checkUpdate(true);

async function progressUpdate(task) {
  try {
    const p = await (await fetch("/api/progress?task=" + task)).json();
    if (task !== updateTask) return;
    const fill = $("#updBar > div");
    if (p.stage === "download" && p.total) {
      const pct = Math.min(100, Math.round((p.done / p.total) * 100));
      fill.className = "";
      fill.style.width = pct + "%";
      updateStatus(
        pct + "% · " + mb(p.done) + " / " + mb(p.total) + " · " + mb(p.speed) + "/s · 约 " + p.eta + " 秒",
      );
    } else if (p.stage === "verify") updateStatus("正在校验安装包…");
    else if (p.stage === "retry") updateStatus("网络中断，正在重试 " + p.attempt + "/3");
  } catch {}
}
async function downloadUpdate(only, automatic = false) {
  if (updateTask || !UPDATE?.newer || installingUpdate) return;
  const task = (updateTask = Math.random().toString(36).slice(2));
  const d = UPDATE;
  updatePaused = false;
  $("#updBar > div").style.width = "0%";
  $("#updBar > div").className = "indet";
  updateStatus("正在准备下载，关闭窗口后可继续阅读");
  renderActions();
  const timer = setInterval(() => progressUpdate(task), 450);
  try {
    const result = await postJson(
      updateApi + "download?task=" + task + "&version=" + encodeURIComponent(d.latest),
      {},
    );
    if (result.version !== d.latest) throw Error("版本已变化，请重新检查");
    d.ready = true;
    d.size = result.size;
    updateStatus(only ? "已下载至 " + result.path : "下载及校验完成，可在方便时安装。");
    if (!only && updatePrefs.onExit && updatePrefs.manual !== d.latest && !d.apply_block) await armExit(true);
    if (only) {
      await saveUpdatePrefs({ manual: d.latest });
    }
  } catch (e) {
    updatePaused = !d.ready;
    updateStatus(e.message, !e.message.includes("已暂停"));
  } finally {
    clearInterval(timer);
    updateTask = "";
    showUpdateButton();
    if (updatePage === "release" && $("#upd").classList.contains("on")) {
      openUpdateDialog();
      if (!automatic && d.ready && !only && !exitArmed && !updateBlocker() && !updateError)
        await installUpdate(true);
    }
  }
}

async function armExit(enable) {
  const result = await postJson(updateApi + "exit", enable ? exitPayload() : {});
  exitArmed = result.armed;
  if (updatePrefs.onExit && !enable) await saveUpdatePrefs({ manual: UPDATE.latest });
  updateStatus(enable ? "已安排退出时安装，安装后不会自动打开。" : "已取消安排，安装包已保留。");
  renderActions();
}

async function installUpdate(restart, waited = false) {
  if (installingUpdate || !UPDATE?.ready) return;
  const reason = updateBlocker();
  if (reason) {
    waitingUpdate = restart;
    updateStatus(reason + "。完成后会提醒你确认安装。");
    renderActions();
    return;
  }
  if (tabs.some((t) => !t.info.lib) && !confirm("未入库的临时文件无法自动恢复。确认已保存内容并继续？"))
    return;
  if (
    !updatePrefs.restore &&
    tabs.some((t) => (t === curTab() ? $("#qaIn").value : t.qaDraft)) &&
    !confirm("未启用阅读恢复，问答草稿不会保留。继续安装？")
  )
    return;
  if (
    restart &&
    !confirm((waited ? "任务已结束。" : "") + "将安装 v" + UPDATE.latest + " 并重启阅读器，确定继续？")
  )
    return;
  waitingUpdate = false;
  installingUpdate = true;
  flushProgress(curTab(), true);
  if (!$("#upd").classList.contains("on") || updatePage !== "release") openUpdateDialog();
  renderActions();
  updateStatus("正在复核签名并准备安装，请稍候…");
  try {
    const a = await postJson(updateApi + "apply", { ...exitPayload(), restart });
    closeTaskStreams();
    $("#upd").classList.remove("on");
    $("#bye").classList.add("on");
    document.title = "pdfread 更新中";
    $("#bye .t").textContent = restart ? "正在更新，完成后自动重启" : "正在退出并安装更新";
    $("#bye .s").textContent = "安装目录 " + a.install_dir + " · 日志 " + a.log;
  } catch (e) {
    installingUpdate = false;
    if (e.message.includes("校验失败")) {
      if (exitArmed) await armExit(false);
      UPDATE.ready = false;
    }
    updateStatus(e.message, true);
    renderActions();
  }
}

async function openDownloads() {
  await postJson(updateApi + "folder", {});
}
$("#updHistory").onclick = async () => {
  beginPanel("history", "版本历史", "pdfread", "本机版本与近期变化");
  try {
    const rows = await getUpdate("history");
    if (updatePage !== "history") return;
    for (const row of rows)
      addNotes("v" + row.version + (row.version === UPDATE?.current ? " · 当前版本" : ""), row.notes);
    if (!rows.length) addNotes("版本记录", "请在发布页查看历史记录");
    action("#updActions", "updAll", "查看全部版本", () =>
      window.open("https://github.com/fhan235/pdfread/releases", "_blank", "noopener"),
    );
  } catch (e) {
    $("#updHint").textContent = e.message;
  }
};
$("#updDiagnostics").onclick = async () => {
  beginPanel("diagnostics", "更新诊断", "本机环境", "检查安装条件和最近一次更新记录");
  try {
    const d = await getUpdate("diagnostics");
    if (updatePage !== "diagnostics") return;
    const net = $("#updHint");
    addNotes(
      "v" + d.version + " · " + d.platform,
      [
        "安装位置  " + d.target,
        d.block || "安装目录可写",
        "缓存盘可用空间  " + mb(d.free),
        "上次检查  " + stamp(d.last),
        "下载位置  " + d.downloads,
        "更新日志  " + d.log,
      ].join("\n"),
    );
    const probe = async () => {
      net.textContent = "正在检测 GitHub 连接…";
      try {
        const result = await getUpdate("check?force=1");
        if (updatePage === "diagnostics")
          net.textContent = result.error || "GitHub 连接正常 · 最新 v" + result.latest;
      } catch {
        if (updatePage === "diagnostics") net.textContent = "连接失败，请检查网络和代理";
      }
    };
    action("#updActions", "updProbe", "重新检测", probe);
    action("#updActions", "updFolder", "打开下载目录", openDownloads);
    action("#updActions", "updLog", "查看日志", () => {
      net.textContent = d.log_tail || "暂无更新日志";
    });
    await probe();
  } catch (e) {
    $("#updHint").textContent = e.message;
  }
};
$("#btnProxySave").onclick = async () => {
  try {
    await postJson("/api/settings", { proxy: $("#cfgProxy").value.trim() });
    hint("代理已保存，立即生效");
  } catch (e) {
    hint("保存失败：" + e.message, true);
  }
};

async function startUpdates() {
  let boot;
  try {
    boot = await postJson(updateApi + "startup", {});
    updatePrefs = boot.prefs;
    if (boot.result && !boot.result.ok) await saveUpdatePrefs({ manual: boot.result.version });
    if (prefs.skipVersion && !updatePrefs.skip) {
      await saveUpdatePrefs({ skip: prefs.skipVersion });
      delete prefs.skipVersion;
      savePrefs();
    }
    UPDATE = boot.available || { current: boot.current };
    updateChecked = boot.last * 1000;
    exitArmed = boot.armed;
    syncUpdatePrefs();
    $("#verNow").textContent = "版本 v" + boot.current;
    if (boot.session) await recoverReading(boot.session);
    if (boot.result) {
      const message = boot.result.ok ? "更新成功 v" + boot.current : "上次更新未成功，详见「更新诊断」";
      $("#runStatus").textContent = [message, $("#runStatus").textContent].filter(Boolean).join(" · ");
    }
    if (
      updatePrefs.onExit &&
      updatePrefs.manual !== UPDATE.latest &&
      UPDATE.ready &&
      !UPDATE.apply_block &&
      !exitArmed &&
      updatePrefs.skip !== UPDATE.latest &&
      updatePrefs.remind < Date.now()
    )
      await armExit(true);
    showUpdateButton();
  } catch {
    hint("读取更新状态失败，可手动检查", true);
    if (!boot) return;
  }
  let nextAttempt = 0;
  const tick = () => {
    if (waitingUpdate && !updateBlocker()) {
      waitingUpdate = false;
      renderActions();
      void installUpdate(true, true);
    }
    if (
      updatePrefs.check &&
      Date.now() >= nextAttempt &&
      Date.now() - updateChecked >= updatePrefs.hours * 3600000
    ) {
      nextAttempt = Date.now() + 900000;
      void checkUpdate(false);
    }
    if (updatePrefs.remind && Date.now() >= updatePrefs.remind) showUpdateButton();
  };
  setTimeout(tick, 2000);
  setInterval(tick, 30000);
  setInterval(() => {
    if (waitingUpdate) tick();
  }, 1000);
}
