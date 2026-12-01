"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  csrf: "", today: "", now: "", ledger: null, sync: null, syncBusy: false, syncGeneration: 0, syncPreviewPending: false,
  ledgerRequest: 0, projectsRequest: 0, reconciliationsRequest: 0, reconciliationView: null,
  config: {revision: 0, projects: []}, analysis: null, tab: "daily", page: 1,
  rows: [], total: 0, cursor: null, nextCursor: null, cursors: [null], dailyDate: "", selected: new Map(), batches: [], batch: null,
  busy: false, pendingBatch: null, claimAnalysis: null, revision: null, lifecycle: null, noticeTimer: null, stopped: false,
  filterGeneration: 0, analysisRequest: 0, previewRequest: 0, trendRequest: 0,
  sources: [], sourceSettings: null, sourceSave: null, syncCancelling: false, dataDirectory: "",
  backupBusy: false, backupGeneration: 0, backupJob: null, backupUpload: null, backupController: null,
  pendingBackupUploads: [],
  backupLimits: {archive_bytes: 4 * 1024 ** 3, chunk_bytes: 4 * 1024 ** 2},
  activePage: "usage", associations: null, associationGeneration: 0,
  associationSummaryRequest: 0, associationRecordsRequest: 0, associationPreviewRequest: 0,
  associationRows: [], associationPage: 1, associationCursor: null, associationNextCursor: null,
  associationCursors: [null], associationSelected: new Map(), associationAllFiltered: false,
  associationPreview: null, projectEditor: null, projectGeneration: 0,
  directoryView: null, directoryRequest: 0, directoryLoading: false, directoryRefreshRequired: false,
  directoryVisibilityRevision: 0, directoryCommitMessage: "",
  directorySelected: {hide: new Set(), restore: new Set()},
};
const labels = {draft: "草稿", submitted: "已提交", reimbursed: "已报销", voided: "已作废"};
const origins = {directory_binding: "目录整体关联", manual: "手动分配", directory_rule: "目录匹配", session_binding: "会话默认归属", history_restore: "历史依据恢复", identity_confirmation: "身份核对归属", retained: "已保存归属", unassigned: "未归属"};
const associationReasons = {recoverable: "历史依据可恢复", directory_unbound: "有目录，待确认归属", missing: "缺少目录依据", conflict: "目录依据存在冲突"};
const counts = (value) => new Intl.NumberFormat("zh-CN").format(value ?? 0);
const money = (value) => String(value ?? "0").replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1");
const lines = (value) => value.split(/\r?\n/).map((part) => part.trim()).filter(Boolean);
const timeContext = () => ({now: state.now, coverage: state.ledger?.coverage});
const timeRange = AhaTimeRange.create($("time-range-control"), {
  id: "usage-range", context: timeContext, onApply: applyTimeRange,
});
timeRange.setIntent({kind: "preset", preset: "last_14d", follow_now: true});
const revisionTimeRange = AhaTimeRange.create($("revision-range-control"), {
  id: "revision-range", label: "修订时间范围", context: timeContext, onApply: applyRevisionTimeRange,
});

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined && text !== null) item.textContent = String(text);
  return item;
}
function initializeConfirmationReason(field) {
  const reason = "已人工确认";
  field.placeholder = reason;
  field.value = reason;
}
function hasUsage(summary) {
  try { return BigInt(summary?.record_count ?? 0) > 0n; } catch { return false; }
}
function dateTime(value, showSeconds = false, compact = false) {
  if (!value) return "时间未提供";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", ...(compact ? {} : {year: "numeric"}), month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", ...(showSeconds ? {second: "2-digit"} : {}),
  }).format(date);
}
function clearFeedback() {
  clearTimeout(state.noticeTimer);
  state.noticeTimer = null;
  document.querySelectorAll(".dialog-message").forEach((item) => item.remove());
  const notice = $("notice");
  notice.hidden = true;
  notice.replaceChildren();
  notice.className = "notice";
}
function notify(message, kind = "success") {
  clearFeedback();
  if (kind === "error") {
    const dialog = document.activeElement?.closest?.("dialog[open]")
      || ["overlap-dialog", "claim-dialog"].map($).find((item) => item.open)
      || document.querySelector("dialog[open]");
    if (dialog) {
      const alert = node("p", "dialog-message", message); alert.setAttribute("role", "alert");
      const heading = dialog.querySelector(".dialog-heading");
      heading?.after(alert);
    }
  }
  const notice = $("notice");
  notice.replaceChildren(node("span", "", message));
  notice.className = `notice ${kind}`;
  notice.hidden = false;
  if (kind === "success") state.noticeTimer = setTimeout(() => { notice.hidden = true; }, 4500);
}
async function api(path, body, isCurrent = () => true) {
  const options = {credentials: "same-origin", cache: "no-store", headers: {}};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.headers["X-AHA-CSRF"] = state.csrf;
    options.body = JSON.stringify(body);
  }
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("连接中断。请确认程序仍在运行，必要时重新启动。"); }
  let result;
  try { result = await response.json(); }
  catch { throw new Error("程序返回了无法读取的结果，请重新打开页面。"); }
  if (!response.ok) {
    const error = new Error(result.message || "操作未完成，请重试。");
    error.code = result.code;
    if (isCurrent() && ["analysis_expired", "classification_changed", "availability_changed", "usage_claimed", "data_changed", "stale_analysis", "ledger_changed"].includes(error.code)) {
      invalidate("用量已变化，请更新预览");
      error.invalidated = true;
    }
    throw error;
  }
  return result;
}
async function run(label, action, {rethrow = false} = {}) {
  if (state.busy || state.stopped) return;
  clearFeedback();
  state.busy = true;
  $("busy-label").textContent = label;
  $("busy").hidden = false;
  const focused = document.activeElement;
  const controls = [...document.querySelectorAll("button:not([data-sync-control]):not([data-backup-cancel]),input,textarea,select")];
  const previous = controls.map((control) => control.disabled);
  controls.forEach((control) => { control.disabled = true; });
  AhaForms.closeAll(); AhaForms.sync();
  try { return await action(); }
  catch (error) {
    notify(error.message || "操作未完成，请重试。", "error");
    if (rethrow) throw error;
  }
  finally {
    controls.forEach((control, index) => { control.disabled = previous[index]; });
    state.busy = false;
    $("busy").hidden = true;
    syncActions();
    if (document.activeElement === document.body && focused?.isConnected && !focused.disabled && focused.getClientRects().length) focused.focus({preventScroll: true});
    refreshPendingSyncPreview();
  }
}
function refreshPendingSyncPreview() {
  if (!state.syncPreviewPending || state.syncBusy || state.busy || state.stopped) return;
  state.syncPreviewPending = false;
  void run("正在更新本地预览…", analyze);
}
function syncActions() {
  if (state.stopped) {
    document.querySelectorAll("button,input,textarea,select").forEach((control) => { control.disabled = true; });
    AhaForms.sync(); timeRange.setDisabled(true); revisionTimeRange.setDisabled(true);
    return;
  }
  const start = $("load-default");
  const stop = $("cancel-sync");
  const focused = document.activeElement;
  const cancellable = state.syncBusy && state.sync?.status === "running" && Boolean(state.sync.id);
  start.hidden = cancellable;
  start.disabled = !state.ledger || state.syncBusy || Boolean(state.sourceSave);
  stop.hidden = !cancellable;
  stop.disabled = !cancellable || state.syncCancelling;
  stop.textContent = state.syncCancelling ? "正在停止…" : "停止同步";
  if ((focused === start || focused === stop) && focused.disabled) {
    const next = !start.disabled ? start : !stop.disabled ? stop : $("sync-details").querySelector("summary");
    next?.focus({preventScroll: true});
  }
  syncSourceSettings();
  $("analyze").disabled = state.busy || !state.ledger;
  $("view-details").disabled = state.busy || !state.analysis;
  syncClaimActions();
  $("refresh-availability").disabled = state.busy || !state.ledger;
  $("save-revision").disabled = state.busy || !state.revision || ($("revision-basis").value === "current" && (!state.revision.analysis || !hasUsage(state.revision.analysis.summary)));
  $("assign").disabled = state.busy || state.selected.size === 0;
  $("prev-page").disabled = state.busy || state.page <= 1;
  $("next-page").disabled = state.busy || !state.nextCursor;
  $("clear-daily-selection").disabled = state.busy || !state.analysis || !state.dailyDate;
  $("revision-analyze").disabled = state.busy || !state.revision || !state.ledger;
  $("view-all-history").disabled = state.busy || !state.ledger?.coverage?.start_date;
  $("create-full-backup").disabled = state.busy || state.backupBusy;
  $("restore-backup").disabled = state.busy || state.backupBusy;
  $("restore-file").disabled = state.busy || state.backupBusy;
  $("restore-destination").disabled = state.busy || state.backupBusy;
  $("cancel-backup").disabled = !state.backupBusy;
  $("clear-unfinished-uploads").disabled = state.busy || state.backupBusy;
  document.querySelectorAll("[data-usage-select]").forEach((control) => { control.disabled = state.busy || control.getAttribute("data-unselectable") === "true"; });
  syncAssociationActions();
  syncProjectActions();
  syncDirectoryActions();
  syncReconciliationActions();
  quotaCycles.updateControls();
  timeRange.setDisabled(state.busy || !state.now);
  revisionTimeRange.setDisabled(state.busy || !state.now || !state.revision || $("revision-basis").value !== "current");
  AhaForms.sync();
}
function page(name) {
  state.activePage = name;
  if (name !== "projects") {
    state.associationSummaryRequest += 1;
    state.associationRecordsRequest += 1;
    state.directoryRequest += 1;
    state.directoryLoading = false;
  }
  const titles = {usage: "用量与费用", quota: "周期统计", projects: "项目管理", batches: "报销记录"};
  document.querySelectorAll(".page").forEach((item) => { item.hidden = item.id !== `page-${name}`; });
  document.querySelectorAll("[data-page]").forEach((item) => {
    item.classList.toggle("active", item.dataset.page === name);
    if (item.dataset.page === name) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
  $("breadcrumb").textContent = titles[name];
  quotaCycles.activate(name === "quota");
  if (name === "projects") void refreshProjectDirectories();
}
function empty(target, title, description) {
  const wrap = node("div", "empty-state");
  wrap.append(node("span", "empty-icon", "▤"), node("h3", "", title), node("p", "", description));
  target.replaceChildren(wrap);
}
function invalidate(message = "条件已更改，请更新预览") {
  state.filterGeneration += 1;
  state.analysis = null;
  state.pendingBatch = null;
  state.selected.clear();
  state.rows = [];
  state.page = 1; state.cursor = null; state.nextCursor = null; state.cursors = [null];
  state.dailyDate = "";
  $("trend-heading").textContent = "费用趋势";
  $("trend-plot").replaceChildren();
  setTrendStatus("更新预览后显示趋势。");
  renderDailySelection();
  invalidateRevision();
  timeRange.markPending();
  $("reconciliation-note").hidden = true;
  $("empty-range-note").hidden = true;
  $("assignment-coverage-note").hidden = true;
  ["metric-cost", "metric-count", "metric-tokens", "metric-unassigned"].forEach((id) => { $(id).textContent = "—"; });
  $("availability-panel").hidden = true;
  $("token-strip").hidden = true;
  $("coverage-note").hidden = true;
  $("analysis-warnings").replaceChildren();
  $("pagination").hidden = true;
  $("assignment-bar").hidden = true;
  $("analyze").hidden = false;
  $("filter-status").textContent = message;
  $("preview-caption").textContent = "";
  empty($("preview-table"), state.ledger ? "请更新预览" : "正在读取本地资料",
    state.ledger ? "按所选项目和时间查看本地台账。" : "本地资料加载后即可查询。");
  syncActions();
}
function invalidateRevision(message = "用量已变化，请点击“更新用量”。") {
  if (!state.revision || $("revision-basis").value !== "current") return;
  state.revision.analysis = null;
  state.revision.filterGeneration += 1;
  if (state.pendingBatch?.batchId === state.revision.batchId) state.pendingBatch = null;
  revisionTimeRange.markPending();
  $("revision-preview").replaceChildren(node("p", "", message));
}
async function applyTimeRange(intent) {
  if (state.busy || state.stopped) throw new Error("请等待当前操作完成后重试。");
  timeRange.setIntent(intent);
  await run("正在更新预览…", analyze, {rethrow: true});
}
async function applyRevisionTimeRange(intent) {
  if (state.busy || !state.revision || $("revision-basis").value !== "current") throw new Error("请重新打开当前报销记录后选择用量。");
  revisionTimeRange.setIntent(intent);
  await run("正在更新用量…", prepareRevisionPreview, {rethrow: true});
}
function rangeDescription(result) {
  return AhaTimeRange.describe(AhaTimeRange.fromAnalysis(result)) || `${result.start_date} 至 ${result.end_date}`;
}
function refreshRequest(requestKey, isCurrent) {
  const request = ++state[requestKey];
  return () => request === state[requestKey] && isCurrent() && !state.stopped;
}
async function currentResult(path, isCurrent) {
  try { return await api(path, undefined, isCurrent); }
  catch (error) { if (isCurrent()) throw error; return null; }
}
async function refreshLedger(isCurrent = () => true) {
  const active = refreshRequest("ledgerRequest", isCurrent);
  const ledger = await currentResult("/api/ledger", active);
  if (!active()) return;
  state.ledger = ledger;
  renderSource();
  if (state.activePage === "projects") {
    await refreshProjectDirectories(() => active() && state.activePage === "projects");
  }
}
function syncStatus(attempt) {
  const status = attempt?.status || attempt?.state;
  const result = attempt?.result?.status || attempt?.result?.state;
  return status === "completed" && result === "needs_review" ? result : status || result;
}
const sourceNames = {windows: "Windows", wsl: "WSL"};
const sourceStates = {
  unconfigured: "待确认", ready: "已确认", queued: "等待同步", running: "同步中", completed: "已同步",
  no_change: "无新增", partial: "部分覆盖", unavailable: "暂不可用", cancelled: "已取消", failed: "失败",
};
const sourceIssueLabels = {
  directory_unavailable: "目录不可读",
  file_unavailable: "日志不可读",
  file_changed_or_unavailable: "日志正在变化或不可读",
  incomplete_tail: "日志末尾尚未写完",
  scan_limit: "达到本次读取上限",
  scan_stalled: "读取进度停滞",
  inventory_limit: "达到文件列举上限",
  inventory_timeout: "清点日志超时",
  line_limit: "单条日志过长",
  invalid_archive: "归档无法解压",
  archive_expansion_limit: "达到归档读取上限",
  archive_input_limit: "达到归档读取上限",
  archive_event_limit: "达到归档读取上限",
  invalid_line: "日志格式无法识别",
  invalid_header: "缺少有效会话信息",
  metadata_header_missing: "缺少有效会话信息",
  thread_identity_conflict: "会话身份存在冲突",
  invalid_response_usage: "用量记录无法核实",
  invalid_cumulative_usage: "累计用量无法核实",
  cumulative_baseline_unconfirmed: "累计用量的起点待确认",
  snapshot_receipt_mismatch: "用量快照与请求记录不符",
  invalid_usage_time: "发生时间无法核实",
};
function sourceIssueSummary(issues) {
  const groups = new Map();
  for (const [key, count] of Object.entries(issues || {})) {
    if (!Number.isSafeInteger(count) || count <= 0) continue;
    const label = sourceIssueLabels[key] || "其他读取限制";
    groups.set(label, (groups.get(label) || 0) + count);
  }
  return [...groups].map(([label, count]) => `${label} ${counts(count)} 处`).join(" · ");
}
function syncMatchesSources(job) {
  if (!Array.isArray(job?.sources)) return Boolean(job);
  const configured = state.sources.filter((source) => source.configured);
  const attempted = job.sources.filter((source) => source.configured);
  return configured.length === attempted.length && configured.every((source) =>
    attempted.some((candidate) => candidate.kind === source.kind && candidate.root === source.root
      && (candidate.distribution ?? null) === (source.distribution ?? null)
      && (candidate.since ?? null) === (source.since ?? null)));
}
function updateSources(sources) {
  if (!Array.isArray(sources)) return;
  state.sources = Object.keys(sourceNames).map((kind) => sources.find((source) => source.kind === kind)
    || state.sources.find((source) => source.kind === kind)).filter(Boolean);
  if (state.sync && !syncMatchesSources(state.sync)) {
    state.sync = null;
    state.syncBusy = false;
    state.syncCancelling = false;
    state.syncGeneration += 1;
  }
}
function syncProgressSize(read, total) {
  for (const [unit, scale] of [["GiB", 1024 ** 3], ["MiB", 1024 ** 2], ["KiB", 1024], ["B", 1]]) {
    if (total < scale && scale > 1) continue;
    const format = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 1});
    return `${format.format(read / scale)} / ${format.format(total / scale)} ${unit}`;
  }
}
const syncProgressStages = {inventory: "清点中", reading: "读取中", committing: "入账中"};
const incompleteSources = new Set(["partial", "unavailable", "failed"]);
function sourceStatusText(source, status = source.status) {
  if (status === "running" && syncProgressStages[source.progress?.phase]) return syncProgressStages[source.progress.phase];
  return sourceStates[status] || "状态未知";
}
function syncProgressCopy(phase, source, progress, compact, failure) {
  const name = sourceNames[source?.kind];
  const batch = progress?.batch;
  switch (phase) {
    case "inventory":
      return name ? ["正在清点日志", `正在确定 ${name} 本次需要读取的日志范围。`]
        : ["正在准备同步", "已入账的用量仍可查询。"];
    case "reading":
      return [`正在读取 ${name} 日志`, batch > 1
        ? `第 ${counts(batch - 1)} 批已入账，正在自动读取第 ${counts(batch)} 批。`
        : "这一批入账后会自动读取剩余日志。"];
    case "committing":
      return ["正在核对并入账", progress.read_bytes === progress.total_bytes && progress.total_bytes > 0
        ? `${name} 本次范围内的日志已读完，正在保存用量明细。`
        : `正在保存 ${name} 本批用量及读取进度。`];
    case "complete":
      return compact ? ["同步完成，无新增用量", ""] : ["同步完成", "本次范围内的日志已全部处理。"];
    case "paused":
      return ["同步已停止", "继续同步时从已保存的位置接着读。"];
    case "blocked": {
      const issues = sourceIssueSummary(source?.result?.issues);
      const reason = source?.message || (!issues && failure?.reason);
      const detail = [reason, issues && `${issues}。`, failure?.context].filter(Boolean).join(" ");
      if (detail) {
        return [name ? `${name} 同步未完成` : "同步未完成", detail];
      }
      return ["本次同步需要核对", "可在“台账设置”中的“数据核对”查看待核对记录。"];
    }
  }
}
function renderSyncProgress(attempt, status, running, failure) {
  const sources = (attempt?.sources || []).filter((source) => source.configured);
  const withProgress = sources.filter((source) => source.progress);
  const active = sources.find((source) => source.status === "running");
  const phase = running ? (syncProgressStages[active?.progress?.phase] ? active.progress.phase : "inventory")
    : {completed: "complete", cancelled: "paused", failed: "blocked", needs_review: "blocked"}[status];
  const card = $("sync-progress-card");
  const announcement = $("sync-progress-announcement");
  card.hidden = state.stopped || !phase || (!running && !withProgress.length);
  if (card.hidden) {
    announcement.textContent = "";
    return false;
  }
  const source = running ? active
    : phase === "paused" ? withProgress.find((entry) => entry.progress.phase === "paused" && entry.progress.total_bytes != null)
      || withProgress.find((entry) => entry.progress.phase === "paused")
    : phase === "blocked" ? sources.find((entry) => incompleteSources.has(entry.status))
    : withProgress.findLast((entry) => entry.progress.total_bytes > 0) || withProgress.at(-1);
  const progress = source?.progress;
  const compact = phase === "complete" && sources.every((entry) => entry.status === "no_change");
  const [title, explanation] = syncProgressCopy(phase, source, progress, compact, failure);
  card.dataset.phase = phase;
  card.dataset.compact = String(compact);
  $("sync-progress-title").textContent = title;
  $("sync-progress-explanation").textContent = explanation;
  $("sync-progress-explanation").hidden = !explanation;

  const total = progress?.total_bytes;
  const showSize = !compact && Number.isSafeInteger(total) && total > 0;
  const meter = $("sync-progress-meter");
  meter.hidden = !showSize && !(running && total == null);
  $("sync-progress-number").hidden = !showSize;
  const saved = phase === "paused" || phase === "blocked";
  const batch = progress?.batch;
  const batchNumber = Number.isSafeInteger(batch) && batch > 0 ? counts(batch) : "";
  const batchLabel = batchNumber
    ? phase === "complete" ? `${sourceNames[source.kind]} · 共 ${batchNumber} 批` : `第 ${batchNumber} 批` : "";
  let amount = "";
  if (showSize) {
    const value = saved ? progress.committed_bytes : progress.read_bytes;
    const read = Number.isSafeInteger(value) ? Math.max(0, Math.min(value, total)) : 0;
    const percent = read === total ? 100 : Math.min(99, Math.round(100 * (read / total)));
    const size = syncProgressSize(read, total);
    amount = saved ? `已保存 ${size}` : size;
    $("sync-progress-percent").textContent = String(percent);
    meter.style.setProperty("--read-percent", `${percent}%`);
    meter.setAttribute("aria-valuenow", String(percent));
    meter.setAttribute("aria-valuetext", [saved ? amount : `已读取 ${size}`, batchLabel].filter(Boolean).join("，"));
  } else {
    meter.removeAttribute("aria-valuenow");
    meter.removeAttribute("aria-valuetext");
  }
  $("sync-progress-size").textContent = amount;
  $("sync-progress-batch").textContent = batchLabel;
  $("sync-progress-measures").hidden = compact || !(amount || batchLabel);

  const otherSources = running && active ? sources.filter((entry) => entry !== active) : sources;
  const statuses = $("sync-progress-sources");
  statuses.hidden = !otherSources.length;
  statuses.replaceChildren(...otherSources.map((entry) => {
    const label = sourceStatusText(entry, entry.status === "ready" ? "queued" : entry.status);
    const item = node("span", "sync-progress-source", `${sourceNames[entry.kind]} ${label}`);
    item.dataset.kind = incompleteSources.has(entry.status) ? "warning"
      : ["completed", "no_change"].includes(entry.status) ? "success" : "";
    return item;
  }));
  const newCount = sources.reduce((sum, entry) => sum + (entry.progress?.new_count ?? entry.result?.new_count ?? 0), 0);
  const revisedCount = sources.reduce((sum, entry) => sum + (entry.result?.revised_count ?? 0), 0);
  const rows = $("sync-progress-rows");
  rows.hidden = phase === "inventory" && !newCount && !revisedCount;
  rows.textContent = `${phase === "complete" ? "本次新增" : "已入账"} ${counts(newCount)} 条`
    + (revisedCount ? ` · 更新 ${counts(revisedCount)} 条` : "");
  $("sync-progress-footer").hidden = compact || (statuses.hidden && rows.hidden);
  const message = [title, explanation].filter(Boolean).join("。");
  if (announcement.textContent !== message) announcement.textContent = message;
  return true;
}
function renderSourceEndpoints() {
  const target = $("source-endpoints");
  target.hidden = !state.sources.length;
  target.replaceChildren(...state.sources.map((source) => {
    const name = [sourceNames[source.kind], source.distribution].filter(Boolean).join(" · ");
    const starting = state.syncBusy && !state.sync?.id && source.configured;
    const status = (starting || state.syncBusy && source.status === "ready") ? "queued" : source.status;
    const card = node("article", "source-endpoint");
    const heading = node("div", "source-title");
    heading.append(node("strong", "", name), node("span", "tag", sourceStatusText(source, status)));
    card.append(heading);
    if (!source.configured) {
      card.append(node("p", "", "在“数据来源”中选择 Codex 数据目录。"));
      return card;
    }
    const last = source.last_success_at;
    card.append(node("p", "", last ? `上次成功 ${dateTime(last, true)}` : "尚无成功同步"));
    if (source.since) card.append(node("p", "", `读取范围自 ${source.since} 起（北京时间）`));
    const result = source.result;
    const progress = source.progress;
    if (status === "running" && Number.isSafeInteger(progress?.total_bytes) && progress.total_bytes > 0) {
      card.append(node("p", "", `第 ${counts(progress.batch)} 批 · ${syncProgressSize(progress.read_bytes, progress.total_bytes)}`));
    }
    const hasCurrentRange = result?.coverage_from && result?.coverage_through;
    const range = hasCurrentRange ? result : source.last_success_range;
    if (range?.coverage_from && range?.coverage_through) {
      const from = dateTime(range.coverage_from, true);
      const through = dateTime(range.coverage_through, true);
      const label = hasCurrentRange ? "已核实记录时间" : "上次成功覆盖";
      card.append(node("p", "", `${label}（北京时间）${from} 至 ${through}`));
    }
    if (!starting && status !== "queued" && status !== "running" && result) {
      const parts = [];
      if (result.new_count != null) parts.push(`新增 ${counts(result.new_count)} 条`);
      if (result.revised_count) parts.push(`更新 ${counts(result.revised_count)} 条`);
      if (result.unchanged_count != null) parts.push(`重复 ${counts(result.unchanged_count)} 条`);
      if (result.pending_count) parts.push(`待核对 ${counts(result.pending_count)} 条`);
      if (result.files != null) parts.push(`检查 ${counts(result.files)} 个文件`);
      if (parts.length) card.append(node("p", "", parts.join(" · ")));
      const issues = sourceIssueSummary(result.issues);
      if (issues) card.append(node("p", "", issues));
    }
    if (!starting && source.message) {
      const error = ["failed", "unavailable"].includes(status);
      card.append(node("p", error ? "source-endpoint-error" : "", source.message));
    }
    return card;
  }));
}
function renderSource() {
  const ledger = state.ledger;
  const amount = ledger?.counts || {};
  const coverage = ledger?.coverage || {};
  const attempt = state.sync;
  const status = syncStatus(attempt);
  const running = state.syncBusy || status === "running";
  const configured = state.sources.filter((source) => source.configured);
  const succeeded = configured.filter((source) => ["completed", "no_change"].includes(source.status));
  const unavailable = state.sources.find((source) => ["failed", "unavailable"].includes(source.status));
  const partial = state.sources.some((source) => source.status === "partial") || (succeeded.length && unavailable);
  const failed = !running && (status === "failed" || !status && unavailable && !partial);
  const needsReview = !running && !failed && status === "needs_review";
  const paused = status === "cancelled";
  const last = ledger?.last_successful_sync_at;
  const bindingRequired = !configured.length;
  const mode = running ? "同步中" : paused ? (attempt?.sources?.some((source) => source.progress) ? "已停止" : "已取消") : failed ? "同步失败"
    : partial ? "部分完成" : needsReview ? "需要核对" : bindingRequired ? "待确认本机来源"
    : status === "completed" || succeeded.length === configured.length ? "已同步" : "本地资料";
  const modeLabel = $("source-mode");
  if (modeLabel.textContent !== mode) modeLabel.textContent = mode;
  modeLabel.dataset.kind = running ? "running" : failed ? "error" : partial || needsReview || bindingRequired ? "warning" : mode === "已同步" ? "success" : "";
  const period = coverage.start_date ? ` · ${coverage.start_date} 至 ${coverage.end_date}` : "";
  $("source-description").textContent = ledger
    ? `${counts(amount.detail_count)} 条明细${period} · ${last ? `上次成功同步 ${dateTime(last)}` : "尚无成功同步"}`
    : "正在读取本地资料。";
  const reason = attempt?.result?.error_message || attempt?.message || unavailable?.message || "同步未完成，请稍后重试。";
  const saved = last || amount.detail_count > 0;
  const failureContext = `${saved ? "当前显示已保存的本地数据。" : ""}${last ? "" : "尚未成功同步，当前统计不代表实际用量。"}`;
  const progressVisible = renderSyncProgress(attempt, status, running, failed ? {reason, context: failureContext} : null);
  const retry = failed || unavailable || configured.some((source) => source.status === "partial" && sourceIssueSummary(source.result?.issues));
  const start = $("load-default");
  start.textContent = state.syncBusy ? "正在同步…" : bindingRequired ? "确认数据来源"
    : paused ? "继续同步" : retry ? "重试同步" : "立即同步";
  start.classList.toggle("primary", !running && !bindingRequired && Boolean(paused || retry));
  $("sync-error").hidden = progressVisible || (!failed && (running || !partial));
  $("sync-error").textContent = failed ? `${reason} ${failureContext}`
    : !running && partial ? "部分用量未同步。展开同步状态查看原因。" : "";
  renderSourceEndpoints();
  quotaCycles.syncChanged();
  syncActions();
}
async function refreshReconciliations(isCurrent = () => true) {
  const active = refreshRequest("reconciliationsRequest", isCurrent);
  const result = await currentResult("/api/reconciliations/summary", active);
  if (!active()) return;
  $("reconciliation-count").textContent = counts(result.total);
}
function handleSyncError(error) {
  const message = error.message || "同步未完成，原本地数据仍可查询。";
  const status = syncStatus(state.sync);
  if (["completed", "needs_review"].includes(status)) state.syncPreviewPending = false;
  if (!["completed", "failed", "needs_review", "cancelled"].includes(status)) {
    state.sync = {status: "failed", message};
  }
  notify(message, "error");
}
async function watchSync(job, generation = state.syncGeneration) {
  const isCurrent = () => generation === state.syncGeneration && !state.stopped;
  if (!isCurrent()) return;
  const published = new Set();
  let dataRevision = state.ledger?.data_revision ?? -1;
  const accept = (latest) => {
    state.sync = latest;
    state.syncBusy = latest.status === "running";
    if (!state.syncBusy) state.syncCancelling = false;
    updateSources(latest.sources);
    let changed = false;
    for (const source of latest.sources || []) {
      const revision = source.result?.data_revision;
      if (Number.isSafeInteger(revision)) {
        published.add(source.kind);
        if (revision > dataRevision) {
          dataRevision = revision;
          changed = true;
        }
      } else if (!published.has(source.kind) && ["completed", "no_change", "partial"].includes(source.status)) {
        published.add(source.kind);
        changed = true;
      }
    }
    if (!published.size && ["completed", "needs_review"].includes(syncStatus(latest))) {
      published.add("job");
      changed = true;
    }
    if (changed) {
      invalidate("本地用量已更新，请更新预览");
      invalidateAssociations("用量已更新，请刷新项目费用与归属记录。");
      state.syncPreviewPending = true;
    }
    renderSource();
  };
  accept(job);
  while (isCurrent() && state.sync?.status === "running") {
    await new Promise((resolve) => setTimeout(resolve, 450));
    if (!isCurrent()) return;
    const latest = await api(`/api/sync/${encodeURIComponent(job.id)}`, undefined, isCurrent);
    if (!isCurrent()) return;
    accept(latest);
  }
  if (!isCurrent()) return;
  const finished = state.sync;
  await Promise.all([refreshLedger(isCurrent), refreshProjects(isCurrent), refreshReconciliations(isCurrent)]);
  if (!isCurrent() || state.sync !== finished) return;
  if (published.size && state.syncPreviewPending && !state.busy) {
    await run("正在更新本地预览…", analyze);
  }
  if (!isCurrent() || state.sync !== finished) return;
  renderSource();
  const status = syncStatus(state.sync);
  if (state.activePage === "usage" && !$("sync-progress-card").hidden) return;
  if (status === "cancelled") {
    const batched = state.sync.sources?.some((source) => source.progress);
    const message = !published.size ? "已取消同步，已有台账仍可查询。"
      : batched ? "同步已停止，已入账的批次已保留。" : "已取消同步，完成的来源已入账。";
    notify(message, "info");
    return;
  }
  if (status === "failed") return;
  const sources = state.sync.sources || [];
  const partial = sources.some((source) => ["partial", "unavailable", "failed"].includes(source.status));
  if (partial) notify("本次同步仅完成部分读取。请查看各来源的结果。", "info");
  else if (status === "needs_review") notify("本次来源需要核对，已保留本地用量。请查看“数据核对”。", "info");
  else notify("同步已完成。后续查询使用本地台账。");
}
async function loadSource() {
  if (state.syncBusy || state.sourceSave || state.stopped) return;
  if (!state.sources.some((source) => source.configured)) {
    await openSourceSettings($("load-default"));
    return;
  }
  const generation = ++state.syncGeneration;
  const isCurrent = () => generation === state.syncGeneration && !state.stopped;
  const sourcesAtRequest = state.sources;
  state.syncCancelling = false;
  state.syncBusy = true; state.sync = {status: "running"}; renderSource();
  try {
    let job;
    try { job = await api("/api/sync", {trigger: "manual"}, isCurrent); }
    catch (error) {
      if (!isCurrent()) return;
      if (error.code === "source_binding_required") {
        state.sync = null;
        state.syncBusy = false;
        await openSourceSettings($("load-default"));
        return;
      }
      if (error.code !== "sync_in_progress") throw error;
      const status = await api("/api/status", undefined, isCurrent);
      if (!isCurrent()) return;
      if (state.sources === sourcesAtRequest) updateSources(status.sources);
      job = status.sync;
      if (!job) throw error;
    }
    if (!isCurrent()) return;
    if (state.sources !== sourcesAtRequest && !syncMatchesSources(job)) {
      state.sync = null;
      return;
    }
    await watchSync(job, generation);
  } catch (error) {
    if (isCurrent()) handleSyncError(error);
  } finally {
    if (isCurrent()) { state.syncBusy = false; renderSource(); refreshPendingSyncPreview(); }
  }
}
async function cancelSync() {
  const id = state.sync?.id;
  const generation = state.syncGeneration;
  const isCurrent = () => id && generation === state.syncGeneration && !state.stopped
    && state.syncBusy && state.sync?.id === id && state.sync.status === "running";
  if (!isCurrent() || state.syncCancelling) return;
  state.syncCancelling = true;
  syncActions();
  try { await api(`/api/sync/${encodeURIComponent(id)}/cancel`, {}, isCurrent); }
  catch (error) {
    if (!isCurrent()) return;
    state.syncCancelling = false;
    syncActions();
    notify(error.message, "error");
  }
}
async function refreshProjects(isCurrent = () => true) {
  const active = refreshRequest("projectsRequest", isCurrent);
  const config = await currentResult("/api/projects", active);
  if (!active()) return;
  if (state.config.revision !== config.revision) expireProjectBinding("项目配置已更新，请重新查看关联影响。");
  state.config = config;
  const previous = $("project-select").value;
  const select = $("project-select");
  const all = node("option", "", "全部项目（含未归属）"); all.value = "all";
  const unassigned = node("option", "", "未归属"); unassigned.value = "unassigned";
  select.replaceChildren(all, unassigned);
  const assignment = $("assignment-project");
  const previousAssignment = assignment.value;
  const clear = node("option", "", "取消逐条人工例外"); clear.value = "";
  assignment.replaceChildren(clear);
  for (const project of state.config.projects) {
    const option = node("option", "", project.name); option.value = project.id;
    select.append(option);
    assignment.append(option.cloneNode(true));
  }
  assignment.value = state.config.projects.some((project) => project.id === previousAssignment) ? previousAssignment : "";
  select.value = previous;
  if (select.selectedIndex < 0) select.value = "all";
  if (state.revision && $("revision-dialog").open) {
    const revisionProject = $("revision-project"); const selectedProject = revisionProject.value;
    revisionProject.replaceChildren(...[...select.options].map((option) => option.cloneNode(true)));
    revisionProject.value = selectedProject;
    if (revisionProject.selectedIndex < 0) revisionProject.value = "all";
  }
  for (const [id, options, fallback] of [
    ["association-filter-project", [["unassigned", "待归属记录"], ["all", "全部项目（含未归属）"]], "unassigned"],
    ["association-target-project", [["", "请选择项目"]], ""],
  ]) {
    const target = $(id); const selected = target.value;
    target.replaceChildren();
    for (const [value, label] of options) {
      const option = node("option", "", label); option.value = value; target.append(option);
    }
    for (const project of state.config.projects) {
      const option = node("option", "", project.name); option.value = project.id; target.append(option);
    }
    target.value = options.some(([value]) => value === selected) || state.config.projects.some((project) => project.id === selected) ? selected : fallback;
  }
  AhaForms.sync();
  renderAssignmentMode();
  $("project-nav-count").textContent = counts(state.config.projects.length);
  renderProjects();
}
function renderProjects() {
  const target = $("project-list");
  if (!state.config.projects.length) {
    empty(target, "暂无项目", "新建项目并选择它的工作目录。");
    return;
  }
  const usages = new Map((state.associations?.projects || []).map((usage) => [usage.id, usage]));
  const list = table([
    {title: "项目", wrap: true, value: (project) => {
      const name = node("strong", "", project.name);
      if (project.description) name.append(node("span", "subline", project.description));
      return name;
    }},
    {title: "工作目录", wrap: true, value: (project) => {
      if (!project.directories.length) return "未添加";
      const directories = node("ul");
      for (const directory of project.directories) directories.append(node("li", "", directory));
      const details = node("details", "project-directories");
      details.append(node("summary", "", `${counts(project.directories.length)} 个目录`), directories);
      if (!project.directory_managed) details.append(node("p", "field-help", "待确认目录关联"));
      return details;
    }},
    {title: "已归属用量", wrap: true, value: (project) => {
      const usage = usages.get(project.id);
      if (!usage) return "—";
      const cell = node("span", "", `${counts(usage.detail_count)} 条明细`);
      if (usage.start_date) cell.append(node("span", "subline", `${usage.start_date} 至 ${usage.end_date}（北京时间）`));
      if (usage.pending_count) cell.append(node("span", "subline", `${counts(usage.pending_count)} 条待核对`));
      return cell;
    }},
    {title: "参考成本 USD", numeric: true, value: (project) => {
      const usage = usages.get(project.id);
      return usage ? money(usage.total_cost_usd) : "—";
    }},
    {title: "操作", value: (project) => {
      const actions = node("div", "table-actions");
      actions.append(actionButton("查看费用", () => run("正在查询项目费用…", async () => {
        $("project-select").value = project.id; $("availability-mode").value = "all";
        timeRange.setIntent({kind: "preset", preset: "all", follow_now: false});
        AhaForms.sync(); page("usage"); await analyze();
      }), "text-button"), actionButton("管理目录", () => openProject(project), "text-button"));
      if (!project.directory_managed && project.directories.length) {
        actions.append(actionButton("确认目录关联", () => {
          openProject(project); void run("正在检查目录关联影响…", saveProject);
        }, "text-button project-confirm-directories"));
      }
      return actions;
    }},
  ], state.config.projects);
  list.className = "compact-table";
  target.replaceChildren(list);
}
function syncDirectoryActions() {
  const unavailable = state.directoryRefreshRequired || !state.directoryView;
  const disabled = state.busy || unavailable || state.directoryLoading;
  $("refresh-directories").disabled = state.busy || state.directoryLoading;
  $("directory-list").hidden = state.directoryRefreshRequired;
  $("hidden-directory-list").hidden = state.directoryRefreshRequired;
  for (const action of ["hide", "restore"]) {
    const selected = state.directorySelected[action].size;
    $(`${action}-directories`).disabled = disabled || selected === 0;
    $(`${action}-directory-count`).textContent = selected && !unavailable ? `已选 ${counts(selected)} 个目录` : "";
  }
  document.querySelectorAll("[data-directory-visibility]").forEach((control) => {
    control.disabled = state.busy || unavailable;
  });
}
function setDirectoryStatus(message) {
  const status = $("directory-visibility-status");
  status.textContent = message;
  status.hidden = !message;
}
function renderDirectoryRows(target, entries, action, summary) {
  const selected = state.directorySelected[action];
  const focused = document.activeElement;
  const focusedKey = target.contains(focused) ? focused.dataset.directoryKey : null;
  const eligible = new Set();
  let focusTarget;
  const controls = entries.map((directory) => {
    const row = node("div", "directory-row");
    const path = node("code", "", directory.path);
    if (action === "restore" || !directory.project_id) {
      eligible.add(directory.key);
      const label = node("label");
      const check = node("input");
      check.type = "checkbox";
      check.value = directory.path;
      check.dataset.directoryKey = directory.key;
      check.setAttribute("data-directory-visibility", action);
      check.checked = selected.has(directory.key);
      check.disabled = state.busy;
      check.addEventListener("change", () => {
        if (check.checked) selected.add(directory.key);
        else selected.delete(directory.key);
        syncDirectoryActions();
      });
      if (focusedKey === directory.key) focusTarget = check;
      label.append(check, path);
      row.append(label);
    } else row.append(path);
    const owner = state.directoryView.project_names?.[directory.project_id];
    const details = [`${counts(directory.session_count)} 个会话`];
    if (directory.project_id) details.push(action === "restore" ? "已关联项目，当前可见" : owner || "已关联项目");
    row.append(node("span", "", details.join(" · ")));
    return row;
  });
  for (const key of selected) if (!eligible.has(key)) selected.delete(key);
  target.replaceChildren(...controls);
  if (!controls.length) target.append(node("p", "field-help", action === "hide" ? "暂无可显示的工作目录。" : "暂无已隐藏目录。"));
  if (focusedKey) (focusTarget && !focusTarget.disabled ? focusTarget : summary).focus({preventScroll: true});
}
function renderDirectories() {
  const view = state.directoryView;
  const coverage = state.ledger?.metadata_coverage;
  const known = coverage ? `已识别 ${counts(coverage.matched_sessions)} / ${counts(coverage.total_sessions)} 个会话。` : "";
  $("directory-summary").textContent = `${known}当前显示 ${counts(view.directories.length)} 个工作目录。${view.directories_truncated ? "清单最多显示 1,000 项。" : ""}`;
  $("hidden-directory-toggle").textContent = `已隐藏目录 · ${counts(view.hidden_directories.length)}`;
  renderDirectoryRows($("directory-list"), view.directories, "hide", $("directory-panel-toggle"));
  renderDirectoryRows($("hidden-directory-list"), view.hidden_directories, "restore", $("hidden-directory-toggle"));
}
async function refreshProjectDirectories(isCurrent = () => state.activePage === "projects", message = "") {
  if (!isCurrent() || state.stopped) return false;
  const active = refreshRequest("directoryRequest", isCurrent);
  const request = state.directoryRequest;
  state.directoryLoading = true;
  syncDirectoryActions();
  try {
    const view = await currentResult("/api/projects/directories", active);
    if (!active()) return false;
    if (view.visibility_revision < state.directoryVisibilityRevision) throw new Error("目录清单已过期。");
    state.directoryView = view;
    state.directoryVisibilityRevision = view.visibility_revision;
    state.directoryRefreshRequired = false;
    setDirectoryStatus(message || state.directoryCommitMessage);
    state.directoryCommitMessage = "";
    renderDirectories();
    return true;
  } catch {
    if (active()) {
      state.directoryRefreshRequired = true;
      setDirectoryStatus(`${message || state.directoryCommitMessage}目录清单读取未完成，请刷新目录。`);
    }
    return false;
  } finally {
    if (!state.stopped && request === state.directoryRequest) {
      state.directoryLoading = false;
      syncDirectoryActions();
      if (active() && state.projectEditor && $("project-dialog").open && !$("project-editor").hidden && !state.busy) {
        renderProjectCandidates();
      }
    }
  }
}
async function changeDirectoryVisibility(action) {
  const view = state.directoryView;
  if (!view || state.directoryRefreshRequired || state.directoryLoading) return;
  const active = () => state.activePage === "projects" && !state.stopped;
  const hiding = action === "hide";
  const selected = state.directorySelected[action];
  const entries = (hiding ? view.directories : view.hidden_directories)
    .filter((directory) => selected.has(directory.key));
  if (!entries.length) return;
  state.directoryCommitMessage = "";
  setDirectoryStatus("");
  let result;
  try {
    result = await api("/api/projects/directories/visibility", {
      action, paths: entries.map((directory) => directory.path), expected_revision: view.visibility_revision,
    }, active);
  } catch (error) {
    if (!active()) return;
    if (error.code && !["stale_directory_visibility", "directory_not_hideable"].includes(error.code)) {
      setDirectoryStatus(error.code === "request_too_large" ? "本次选择过多，请减少勾选后分批操作。" : error.message);
      return;
    }
    state.directoryRefreshRequired = true;
    const refreshed = await refreshProjectDirectories(active, error.code ? error.message : "保存结果待核对。");
    if (refreshed && !error.code) {
      const hidden = new Set(state.directoryView.hidden_directories.map((directory) => directory.key));
      setDirectoryStatus(entries.every((directory) => hidden.has(directory.key) === hiding)
        ? "已核对目录显示状态。" : "保存结果无法确认，请核对清单后重试。");
    }
    return;
  }
  if (!active()) return;
  state.directoryVisibilityRevision = Math.max(state.directoryVisibilityRevision, result.visibility_revision);
  state.directoryRefreshRequired = true;
  state.directoryCommitMessage = result.changed_count
    ? `已${hiding ? "隐藏" : "恢复"} ${counts(result.changed_count)} 个目录。` : "目录显示状态已更新。";
  setDirectoryStatus(state.directoryCommitMessage);
  await refreshProjectDirectories(active);
}
function projectDraft() {
  const selected = [...$("project-candidates").querySelectorAll("input:checked")].map((input) => input.value);
  const id = $("edit-project-id").value;
  return {
    ...(id ? {project_id: id} : {}), name: $("edit-project-name").value,
    description: $("edit-project-description").value,
    directories: [...new Set([...selected, ...lines($("edit-project-directories").value)])],
  };
}
function syncProjectActions() {
  const editor = state.projectEditor;
  $("preview-project-binding").disabled = state.busy || !editor || Boolean(editor.applied || editor.submitting);
  $("apply-project-binding").disabled = state.busy || !editor?.preview || Boolean(editor.submitting);
  $("apply-project-binding").textContent = editor?.applied ? "刷新已保存结果" : editor?.uncertain ? "重试确认保存结果" : "确认保存并关联";
  $("back-project-editor").disabled = state.busy || !editor || Boolean(editor.applied || editor.submitting || editor.uncertain);
}
function showProjectEditor(message = "") {
  $("project-editor").hidden = false;
  $("project-binding-impact").hidden = true;
  $("project-edit-status").textContent = message;
  $("project-dialog-title").textContent = $("edit-project-id").value ? "管理项目目录" : "新建项目";
  syncProjectActions();
}
function expireProjectBinding(message = "设置已更改，请重新查看关联影响。") {
  const editor = state.projectEditor;
  if (!editor || editor.applied) return;
  editor.request += 1;
  if (editor.submitting || editor.uncertain) {
    editor.stale = true;
    return;
  }
  editor.preview = null; editor.signature = null; editor.key = null; editor.stale = false;
  showProjectEditor(message);
}
function openProject(project = null) {
  clearFeedback();
  state.projectEditor = {generation: ++state.projectGeneration, request: 0, preview: null,
    signature: null, key: null, applied: false, submitting: false, trigger: document.activeElement};
  $("edit-project-id").value = project?.id || "";
  $("edit-project-name").value = project?.name || "";
  $("edit-project-description").value = project?.description || "";
  $("edit-project-directories").value = "";
  renderProjectCandidates(new Set(project?.directories || []));
  showProjectEditor();
  $("project-dialog").showModal();
}
function renderProjectCandidates(initialSelection = null) {
  const target = $("project-candidates");
  const checks = [...target.querySelectorAll("input:checked")];
  const selected = initialSelection || new Set(checks.map((input) => input.value));
  const selectedByKey = new Map(checks.map((input) => [input.dataset.directoryKey, input]));
  const view = state.directoryRefreshRequired ? null : state.directoryView;
  const projectId = $("edit-project-id").value;
  const configured = view ? view.configured_directories : state.config.projects.flatMap((project) => (
    project.directories.map((path) => ({key: path, path, project_id: project.id}))
  ));
  const candidates = new Map((view?.directories || []).map((candidate) => [candidate.key, candidate]));
  for (const saved of configured) {
    const candidate = candidates.get(saved.key);
    if (candidate?.configured && selected.has(candidate.path)) continue;
    candidates.set(saved.key, {...candidate, ...saved, configured: true});
  }
  const known = new Set();
  const focused = document.activeElement;
  const focusedKey = !initialSelection && target.contains(focused) ? focused.dataset.directoryKey : null;
  let focusTarget;
  target.replaceChildren();
  for (const candidate of candidates.values()) {
    const selectedInput = initialSelection ? null : selectedByKey.get(candidate.key);
    const value = selectedInput?.value ?? candidate.path;
    known.add(value);
    const label = node("label", "candidate-item");
    const check = node("input"); check.type = "checkbox"; check.value = value;
    check.dataset.directoryKey = candidate.key;
    check.checked = selected.has(value);
    if (candidate.key === focusedKey) focusTarget = check;
    const owner = view?.project_names?.[candidate.project_id]
      || state.config.projects.find((saved) => saved.id === candidate.project_id)?.name;
    const text = node("span");
    text.append(node("code", "", candidate.path));
    const detail = candidate.session_count === undefined ? "尚无本机识别记录" : `${counts(candidate.session_count)} 个会话`;
    const assignment = candidate.project_id
      ? `当前属于 ${owner || "已关联项目"}${candidate.configured && candidate.project_id !== projectId ? "，选中后整体转入" : ""}`
      : "尚未绑定项目";
    text.append(node("small", "", `${detail} · ${assignment}`));
    label.append(check, text); target.append(label);
  }
  const supplemental = $("edit-project-directories");
  const manual = new Set(lines(supplemental.value));
  const missing = [...selected].filter((path) => !known.has(path) && !manual.has(path));
  if (missing.length) supplemental.value = [supplemental.value, ...missing].filter(Boolean).join("\n");
  const status = $("project-directory-status");
  status.textContent = state.directoryRefreshRequired && !state.directoryLoading
    ? "目录清单读取未完成。可补充完整路径，或回到项目管理刷新目录。"
    : !view ? "正在读取目录清单。也可补充完整路径。"
      : view.directories_truncated ? "目录清单最多显示 1,000 项，可补充完整路径。" : "";
  status.hidden = !status.textContent;
  if (focusedKey) (focusTarget || supplemental).focus({preventScroll: true});
}
function renderProjectBindingImpact(result) {
  const summary = result.summary || {};
  $("project-editor").hidden = true;
  $("project-binding-impact").hidden = false;
  $("project-dialog-title").textContent = "确认目录关联";
  $("project-binding-caption").textContent = result.project.directories.length
    ? `以下目录将整体关联到“${result.project.name}”。请核对已有记录和费用变化。`
    : `将保存“${result.project.name}”。当前未选择目录，暂不关联用量。`;
  const target = $("project-binding-summary");
  target.replaceChildren(
    node("p", "", `${counts(result.project.directories.length)} 个目录 · ${counts(summary.detail_count)} 条已有明细 · ${counts(summary.session_count)} 个会话`),
    node("p", "project-binding-cost", `参考成本 ${money(summary.total_cost_usd)} USD`),
    node("p", "", `已有 ${counts(summary.already_assigned_count)} 条属于此项目；本次将更新 ${counts(summary.changed_count)} 条记录的归属或关联依据。`));
  if (!summary.detail_count && result.project.directories.length) target.append(node("p", "field-help", "这些目录目前没有可确定的已有记录，确认后识别到的新用量会自动归入。"));
  if (summary.claimed_count) target.append(node("p", "field-help", `其中 ${counts(summary.claimed_count)} 条已有报销占用；占用及已保存材料保持不变。`));
  if (summary.pending_count) target.append(node("p", "field-help", `其中 ${counts(summary.pending_count)} 条用量待核对，参考金额以核对结果为准。`));
  if (summary.recovered_sessions) target.append(node("p", "field-help", `将采用已保存的唯一有效历史目录，恢复 ${counts(summary.recovered_sessions)} 个会话的目录依据。`));
  const directories = $("project-binding-directories"); directories.replaceChildren();
  for (const directory of result.directories || []) {
    const item = node("div", "project-binding-directory");
    item.append(node("code", "", directory.path), node("span", "field-help", `${counts(directory.detail_count)} 条明细 · ${counts(directory.session_count)} 个会话 · ${money(directory.total_cost_usd)} USD`));
    directories.append(item);
  }
  const changes = $("project-binding-changes"); changes.replaceChildren();
  if (result.changes?.length) changes.append(node("h3", "", "已有记录归属对照"), table([
    {title: "原项目", value: (row) => row.from_project_name || "未归属", wrap: true},
    {title: "归入项目", value: (row) => row.to_project_name || result.project.name, wrap: true},
    {title: "明细", value: (row) => counts(row.detail_count), numeric: true},
    {title: "参考成本 USD", value: (row) => money(row.total_cost_usd), numeric: true},
  ], result.changes));
  const transfers = $("project-binding-transfers"); transfers.replaceChildren();
  for (const transfer of result.transfers || []) transfers.append(node("p", "warning", `目录 ${transfer.path} 将从“${transfer.from_project_name}”整体转入“${result.project.name}”，原项目不再绑定这个目录。`));
  const warnings = $("project-binding-warnings"); warnings.replaceChildren();
  for (const warning of result.warnings || []) warnings.append(node("p", "warning", typeof warning === "string" ? warning : warning.message || warning.code));
  syncProjectActions();
}
async function saveProject() {
  const editor = state.projectEditor;
  if (!editor) throw new Error("请重新打开项目设置。");
  if (editor.applied || editor.uncertain) return applyProjectBinding();
  const draft = projectDraft();
  const request = ++editor.request;
  const active = () => state.projectEditor === editor && editor.request === request && !state.stopped;
  editor.preview = null; editor.signature = null; editor.key = null; editor.stale = false;
  $("project-edit-status").textContent = "正在核对这些目录的全部已有记录与费用…";
  syncProjectActions();
  let result;
  try { result = await api("/api/projects/preview", draft, active); }
  catch (error) { if (!active()) return; $("project-edit-status").textContent = "未能完成影响检查，项目与目录尚未保存。可重试。"; throw error; }
  if (!active()) return;
  editor.preview = result;
  editor.signature = JSON.stringify(draft);
  editor.key = crypto.randomUUID();
  renderProjectBindingImpact(result);
}
async function applyProjectBinding() {
  const editor = state.projectEditor;
  if (!editor?.preview?.preview_id) throw new Error("请重新查看目录关联影响后再确认。");
  const active = () => state.projectEditor === editor && !state.stopped;
  if (!editor.applied) {
    if (editor.signature !== JSON.stringify(projectDraft())) {
      expireProjectBinding();
      throw new Error("项目设置已更改，请重新查看关联影响。");
    }
    editor.submitting = true;
    syncProjectActions();
    let result;
    try { result = await api("/api/projects/apply", {preview_id: editor.preview.preview_id, idempotency_key: editor.key}, active); }
    catch (error) {
      if (!active()) return;
      editor.submitting = false;
      editor.uncertain = !error.code;
      if (editor.uncertain) $("project-binding-caption").textContent = "保存结果尚未确认，请重试确认结果。重试会沿用同一次操作，不会重复创建项目。";
      if (["project_binding_preview_required", "project_binding_preview_expired"].includes(error.code) || editor.stale && !editor.uncertain) expireProjectBinding("台账或目录依据已变化，请重新查看关联影响。");
      syncProjectActions();
      throw error;
    }
    if (!active()) return;
    editor.submitting = false; editor.uncertain = false; editor.applied = true; editor.result = result;
    $("edit-project-id").value = result.project.id;
    state.directoryRefreshRequired = true;
    invalidate("项目目录已关联，请重新预览");
    invalidateAssociations("目录关联已保存，请刷新项目费用。");
    syncProjectActions();
  }
  try {
    await refreshProjects(active);
    await refreshLedger(active);
    if (state.activePage === "projects") await refreshAssociations(active);
  } catch (error) {
    if (!active()) return;
    $("project-binding-caption").textContent = "项目与目录关联已保存。刷新结果未完成，点击下方按钮重试刷新。";
    syncProjectActions();
    throw new Error(`项目与目录关联已保存，但刷新未完成。${error.message || ""}`);
  }
  if (!active()) return;
  $("project-dialog").close();
  notify("项目与目录已保存，已有记录已整体关联；以后新增用量随同步自动归入。");
}

function associationFilters() {
  const filters = {project_id: $("association-filter-project").value || "unassigned"};
  for (const [field, id] of [["reason", "reason"], ["directory", "directory"], ["session_id", "session"], ["start_date", "start"], ["end_date", "end"]]) {
    const value = $(`association-filter-${id}`).value.trim();
    if (value && value !== "all") filters[field] = value;
  }
  if (filters.start_date && filters.end_date && filters.start_date > filters.end_date) throw new Error("开始日期不能晚于结束日期。");
  return filters;
}
function clearAssociationPreview(close = true) {
  state.associationPreviewRequest += 1;
  state.associationPreview = null;
  if (close && $("association-dialog").open) $("association-dialog").close();
  syncAssociationActions();
}
function clearAssociationSelection() {
  state.associationGeneration += 1;
  state.associationSelected.clear(); state.associationAllFiltered = false;
  $("association-all-filtered").checked = false;
  clearAssociationPreview();
  renderAssociationSelection();
}
function invalidateAssociations(message) {
  expireProjectBinding("台账或目录依据已更新，请重新查看关联影响。");
  clearAssociationSelection();
  state.associationSummaryRequest += 1; state.associationRecordsRequest += 1;
  state.associations = null; state.associationRows = [];
  state.associationPage = 1; state.associationCursor = null; state.associationNextCursor = null; state.associationCursors = [null];
  $("association-overview").hidden = true;
  renderAssociationRecords(); renderProjects();
  $("association-status").textContent = message || "归属依据已更新，请重新查询记录。";
}
function syncAssociationActions() {
  const selected = state.associationAllFiltered || state.associationSelected.size > 0;
  for (const id of ["refresh-associations", "search-associations", "recover-associations"]) $(id).disabled = state.busy || !state.ledger;
  $("preview-assignment").disabled = state.busy || !selected || !$("association-target-project").value;
  $("preview-reclassification").disabled = state.busy || !selected;
  $("clear-association-selection").disabled = state.busy || !selected;
  $("association-prev-page").disabled = state.busy || state.associationPage <= 1;
  $("association-next-page").disabled = state.busy || !state.associationNextCursor;
  const filter = $("association-filter-project").value;
  const includesManaged = state.config.projects.some((project) => project.directory_managed && (filter === "all" || filter === project.id));
  $("association-all-filtered").disabled = state.busy || includesManaged;
  const operation = state.associationPreview;
  const summary = operation?.result?.summary;
  const actionable = operation?.applied || summary && (summary.changed_count > 0 || summary.recovered_sessions > 0 || operation.request.bind_sessions && summary.session_count > 0);
  $("apply-associations").disabled = state.busy || !operation || !actionable;
  $("apply-associations").textContent = operation?.applied ? "刷新已保存结果" : "确认保存归属";
  $("association-reason").readOnly = Boolean(operation?.applied);
  document.querySelectorAll("[data-association-select]").forEach((control) => { control.disabled = state.busy || state.associationAllFiltered || control.getAttribute("data-directory-managed") === "true"; });
  document.querySelectorAll("[data-association-group]").forEach((control) => { control.disabled = state.busy; });
}
function renderAssociationSelection() {
  $("association-selection-description").textContent = state.associationAllFiltered
    ? "已选择当前全部筛选结果，包含其他分页。确切数量和费用以预览为准；取消全选后可逐条选择。"
    : state.associationSelected.size ? `已选择 ${counts(state.associationSelected.size)} 条记录（可跨页），将按完整选择预览。`
      : "选择记录后，先预览影响，再确认归属。";
  syncAssociationActions();
}
async function refreshAssociationOverview(isCurrent = () => true) {
  const active = refreshRequest("associationSummaryRequest", isCurrent);
  const result = await currentResult("/api/project-associations", active);
  if (!active()) return;
  state.associations = result;
  renderAssociationOverview(); renderProjects();
}
function renderAssociationOverview() {
  const result = state.associations;
  const overview = $("association-overview");
  overview.hidden = !result;
  if (!result) return;
  const summary = result.summary || {};
  overview.replaceChildren();
  for (const [label, value, help] of [
    ["已归属明细", counts(summary.assigned_detail_count), "消费与项目关系已保存"],
    ["待归属明细", counts(summary.unassigned_detail_count)],
    ["待归属参考成本", `${money(summary.unassigned_cost_usd)} USD`, "已核实部分，按原消费金额"],
    ["历史依据可恢复", counts(summary.recoverable_detail_count), `${counts(summary.recoverable_sessions)} 个会话可重新关联项目${result.metadata_scan_truncated ? "（已检查部分）" : ""}`],
  ]) {
    const card = node("section", "association-metric");
    card.append(node("span", "field-help", label), node("strong", "", value));
    if (help) card.append(node("p", "field-help", help));
    overview.append(card);
  }
  const groups = $("association-groups"); groups.replaceChildren();
  if (!result.groups?.length) {
    groups.append(node("p", "field-help", "当前没有可分组的待归属记录。可查询全部项目，单独调整已确认的历史归属。"));
  }
  for (const group of result.groups || []) {
    const button = node("button", "association-group"); button.type = "button";
    button.setAttribute("data-association-group", ""); button.disabled = state.busy;
    button.append(node("strong", "", associationReasons[group.reason] || "待归属"),
      node("span", "association-group-directory", group.directory || "没有可用的工作目录"),
      node("span", "field-help", `${counts(group.detail_count)} 条明细 · ${money(group.total_cost_usd)} USD`));
    button.addEventListener("click", () => { void run("正在查询待归属记录…", async () => {
      $("association-filter-project").value = "unassigned";
      $("association-filter-reason").value = group.reason;
      $("association-filter-directory").value = group.directory || "";
      $("association-filter-session").value = "";
      AhaForms.sync();
      await refreshAssociations();
    }); });
    groups.append(button);
  }
  if (result.metadata_scan_truncated) groups.append(node("p", "field-help", "目录依据仅检查了部分会话，分组及可恢复数量只包含已检查部分；待归属总量仍为完整台账，可按具体会话继续检查。"));
  else if (result.groups_truncated) groups.append(node("p", "field-help", "原因分组仅展示前 1,000 组；可继续按目录、会话或日期查询完整记录。"));
}
async function refreshAssociationRecords(isCurrent = () => true) {
  const generation = state.associationGeneration;
  const active = refreshRequest("associationRecordsRequest", () => generation === state.associationGeneration && isCurrent());
  const params = new URLSearchParams({...associationFilters(), size: "50"});
  if (state.associationCursor) params.set("cursor", state.associationCursor);
  $("association-status").textContent = "正在读取符合条件的本地记录…";
  let result;
  try { result = await currentResult(`/api/project-associations/records?${params}`, active); }
  catch (error) {
    if (!active()) return;
    $("association-status").textContent = "本次读取未完成，请重新查询；已保存的消费和归属继续保留。";
    throw error;
  }
  if (!active()) return;
  state.associationRows = result.rows || [];
  state.associationNextCursor = result.next_cursor || null;
  renderAssociationRecords();
  $("association-status").textContent = "记录已更新。修改筛选后请重新查询；项目合计与材料按实际保存的归属计算。";
}
async function refreshAssociations(isCurrent = () => true) {
  if (!isCurrent()) return;
  associationFilters();
  clearAssociationSelection();
  state.associationPage = 1; state.associationCursor = null;
  state.associationNextCursor = null; state.associationCursors = [null];
  const generation = state.associationGeneration;
  const active = () => generation === state.associationGeneration && isCurrent() && !state.stopped;
  await Promise.all([refreshAssociationOverview(active), refreshAssociationRecords(active)]);
}
function renderAssociationRecords(focus = null) {
  const rows = state.associationRows;
  const target = $("association-records");
  let focusTarget = null;
  target.replaceChildren();
  if (!rows.length) empty(target, "当前筛选没有记录", "可调整项目、原因、目录或时间，再查询待归属或已确认的历史消费。");
  else {
    const item = node("table"); const head = node("thead"); const header = node("tr");
    const selectCell = node("th", "table-check"); const select = node("input"); select.type = "checkbox";
    select.setAttribute("data-association-select", "");
    const selectableRows = rows.filter((row) => row.assignment_origin !== "directory_binding");
    select.setAttribute("data-directory-managed", String(!selectableRows.length));
    select.checked = state.associationAllFiltered || selectableRows.length > 0 && selectableRows.every((row) => state.associationSelected.has(row.record_key));
    select.disabled = state.busy || state.associationAllFiltered || !selectableRows.length;
    select.setAttribute("aria-label", "选择当前页全部归属记录");
    select.addEventListener("change", () => {
      selectableRows.forEach((row) => select.checked ? state.associationSelected.set(row.record_key, row) : state.associationSelected.delete(row.record_key));
      clearAssociationPreview(); renderAssociationRecords({page: true});
    });
    if (focus?.page) focusTarget = select;
    selectCell.append(select); header.append(selectCell);
    for (const label of ["日期 / 模型", "当前项目", "目录 / 会话", "待处理原因", "参考成本 USD"]) header.append(node("th", "", label));
    head.append(header); item.append(head); const body = node("tbody");
    for (const row of rows) {
      const selected = state.associationAllFiltered || state.associationSelected.has(row.record_key);
      const line = node("tr", selected ? "selected-row" : "");
      const cell = node("td", "table-check"); const check = node("input"); check.type = "checkbox"; check.checked = selected;
      check.setAttribute("data-association-select", "");
      const managed = row.assignment_origin === "directory_binding";
      check.setAttribute("data-directory-managed", String(managed));
      check.disabled = state.busy || state.associationAllFiltered || managed;
      check.setAttribute("aria-label", `选择 ${row.date || ""} ${row.model || ""} 消费明细`);
      check.addEventListener("change", () => {
        if (managed) return;
        check.checked ? state.associationSelected.set(row.record_key, row) : state.associationSelected.delete(row.record_key);
        clearAssociationPreview(); renderAssociationRecords({key: row.record_key});
      });
      if (focus?.key === row.record_key) focusTarget = check;
      cell.append(check); line.append(cell);
      const date = node("td", "wrap", row.date || "—");
      if (row.model) date.append(node("span", "subline", row.model));
      const project = node("td", "wrap"); project.append(projectCell(row));
      const basis = node("td", "wrap", row.cwd || "尚无目录依据");
      if (row.session_id) basis.append(node("span", "subline association-session", row.session_id));
      const reason = node("td", "wrap", associationReasons[row.reason] || (row.project_id ? "已确认归属" : "待分配项目"));
      const cost = node("td", "numeric", money(row.total_cost_usd));
      line.append(date, project, basis, reason, cost); body.append(line);
    }
    item.append(body); target.append(item);
  }
  $("association-pagination").hidden = !rows.length && state.associationPage <= 1;
  $("association-page-label").textContent = `第 ${counts(state.associationPage)} 页 · 本页 ${counts(rows.length)} 条。筛选全选包含所有分页。`;
  renderAssociationSelection();
  focusTarget?.focus({preventScroll: true});
}
function associationPreviewRequest(action) {
  const request = {action, filters: associationFilters()};
  if (action !== "recover") {
    if (!state.associationAllFiltered && !state.associationSelected.size) throw new Error("请勾选记录，或选择全部筛选结果。");
    if (!state.associationAllFiltered) request.keys = [...state.associationSelected.keys()];
  }
  if (action === "assign") {
    request.project_id = $("association-target-project").value;
    if (!request.project_id) throw new Error("请选择这些消费所属的项目。");
    request.bind_sessions = $("association-bind-sessions").checked;
  }
  return request;
}
async function previewAssociations(action) {
  const request = associationPreviewRequest(action);
  const generation = state.associationGeneration;
  const sequence = ++state.associationPreviewRequest;
  const active = () => sequence === state.associationPreviewRequest && generation === state.associationGeneration && !state.stopped;
  state.associationPreview = null;
  $("association-dialog-title").textContent = {assign: "预览项目分配", recover: "恢复历史项目关联", reclassify: "重新归属历史消费"}[action];
  $("association-preview-caption").textContent = "正在核对所选记录、项目和费用影响…";
  $("association-preview-summary").replaceChildren(); $("association-preview-projects").replaceChildren(); $("association-preview-warnings").replaceChildren();
  initializeConfirmationReason($("association-reason"));
  if (!$("association-dialog").open) $("association-dialog").showModal();
  syncAssociationActions();
  let result;
  try { result = await api("/api/project-associations/preview", request, active); }
  catch (error) { if (!active()) return; $("association-preview-caption").textContent = "预览未完成，可返回调整范围后重试。"; throw error; }
  if (!active()) return;
  state.associationPreview = {result, request, key: null, signature: null, applied: false};
  const summary = result.summary || {};
  $("association-preview-caption").textContent = action === "recover"
    ? "根据已保存的历史依据与当前项目规则重建关联。不能确定项目的记录仍保留待归属。"
    : action === "reclassify" ? "将按当前目录规则追溯调整所选记录。请核对项目和费用影响后确认。"
      : "以下预览包含所选的全部记录，包含跨页选择；确认后保存到项目台账。";
  $("association-preview-summary").append(
    node("p", "", `${counts(summary.selected_detail_count)} 条明细 · 参考成本 ${money(summary.total_cost_usd)} USD`),
    node("p", "", `预计调整 ${counts(summary.changed_count)} 条记录${summary.recovered_sessions ? `，恢复 ${counts(summary.recovered_sessions)} 个会话目录` : ""}。`));
  if (summary.directory_only_sessions) $("association-preview-summary").append(node("p", "field-help", `${counts(summary.directory_only_sessions)} 个会话仅能恢复目录，项目仍需分配。`));
  if (request.bind_sessions) $("association-preview-summary").append(node("p", "field-help", `已展开到所选 ${counts(summary.session_count)} 个会话的全部现存明细，包含当前筛选以外的成员；后续新增明细也沿用目标项目，已有逐条人工例外保持优先。`));
  if (result.projects?.length) $("association-preview-projects").append(table([
    {title: "目标项目", value: (row) => row.name || row.project_name || "未归属", wrap: true},
    {title: "明细", value: (row) => counts(row.detail_count ?? row.record_count), numeric: true},
    {title: "参考成本 USD", value: (row) => money(row.total_cost_usd), numeric: true},
  ], result.projects));
  for (const warning of result.warnings || []) $("association-preview-warnings").append(node("p", "warning", warning));
  syncAssociationActions();
}
async function applyAssociations() {
  const operation = state.associationPreview;
  if (!operation?.result?.preview_id) throw new Error("请重新预览项目归属后再保存。");
  const reason = $("association-reason").value.trim();
  if (!reason) throw new Error("请说明消费归属或调整的依据。");
  const generation = state.associationGeneration;
  const active = () => state.associationPreview === operation && generation === state.associationGeneration && !state.stopped;
  if (!operation.applied) {
    const body = {preview_id: operation.result.preview_id, reason};
    const signature = JSON.stringify(body);
    if (operation.signature !== signature) { operation.signature = signature; operation.key = crypto.randomUUID(); }
    body.idempotency_key = operation.key;
    invalidate("正在保存项目归属，完成后重新预览");
    operation.analysisGeneration = state.filterGeneration;
    let result;
    try { result = await api("/api/project-associations/apply", body, active); }
    catch (error) {
      if (!active()) return;
      if (["association_preview_expired", "association_preview_required"].includes(error.code)) {
        clearAssociationPreview(false);
        $("association-preview-caption").textContent = "记录或归属依据已变化，请返回重新预览；本次未部分应用。";
      }
      throw error;
    }
    if (!active()) return;
    operation.applied = result.applied === true;
    if (!operation.applied) throw new Error("归属未确认保存，请刷新并重新预览。");
  }
  $("association-preview-caption").textContent = "归属已保存，正在更新项目费用和当前预览…";
  state.associationPage = 1; state.associationCursor = null; state.associationCursors = [null];
  try {
    await Promise.all([refreshLedger(active), refreshProjects(active), refreshAssociationOverview(active), refreshAssociationRecords(active)]);
    if (!active()) return;
    if (operation.analysisGeneration === state.filterGeneration && state.ledger) await analyze();
    if (!active()) return;
  } catch (error) {
    if (!active()) return;
    syncAssociationActions();
    throw new Error(`归属已保存，但刷新未完成。可点击“刷新已保存结果”重试。${error.message || ""}`);
  }
  clearAssociationSelection(); renderAssociationRecords();
  notify("已保存项目归属，并更新项目费用与当前预览。");
}

function renderAssignmentCoverage(result) {
  const coverage = result.assignment_coverage;
  $("assignment-coverage-note").hidden = !coverage || coverage.status !== "incomplete";
  if (coverage?.status !== "incomplete") return;
  $("assignment-coverage-description").textContent = `同期有 ${counts(coverage.unassigned_detail_count)} 条明细待归属，参考成本 ${money(coverage.unassigned_cost_usd)} USD。`;
}
function reviewAction() {
  const button = actionButton("查看待核对", () => { void openReconciliations(button); }, "text-button");
  return button;
}
function setTrendStatus(message = "", retry = false) {
  $("trend-status").textContent = message;
  $("trend-status").hidden = !message;
  $("trend-retry").hidden = !retry;
}
function trendHeights(points) {
  const parts = points.map((point) => String(point.total_cost_usd).split("."));
  const precision = Math.max(...parts.map(([, fraction = ""]) => fraction.length));
  const amounts = parts.map(([integer, fraction = ""]) => BigInt(integer + fraction.padEnd(precision, "0")));
  const largest = amounts.reduce((max, amount) => amount > max ? amount : max, 0n);
  // Only a dimensionless ratio passes through Number. Amounts stay exact.
  return amounts.map((amount) => largest && amount > 0n ? Number(amount * 10000n / largest) / 100 : 0);
}
function renderDailySelection() {
  $("daily-selection").hidden = !state.dailyDate;
  $("daily-selection-label").textContent = state.dailyDate ? `仅看 ${state.dailyDate}` : "";
  $("trend-plot").querySelectorAll(".trend-bar").forEach((button) => {
    if (button.dataset.day) button.setAttribute("aria-pressed", String(button.dataset.day === state.dailyDate));
  });
}
function renderTrend(result, analysis) {
  const {grain, points} = result;
  $("trend-heading").textContent = {day: "每日费用趋势", month: "月度费用趋势", year: "年度费用趋势"}[grain] || "费用趋势";
  if (!points.some(hasUsage)) {
    setTrendStatus("当前筛选没有用量。");
    return;
  }
  const heights = trendHeights(points);
  const bars = node("div", "trend-bars");
  bars.setAttribute("role", "group");
  bars.setAttribute("aria-label", "参考成本（美元）");
  const last = points.length - 1;
  const ticks = [0, Math.round(last / 3), Math.round(last * 2 / 3), last];
  const buttons = points.map((point, index) => {
    const period = point.start_date === point.end_date ? point.start_date : `${point.start_date} 至 ${point.end_date}`;
    const usage = hasUsage(point);
    const cost = `${money(point.total_cost_usd)} USD`;
    const price = !usage ? "无用量" : point.unpriced_count > 0
      ? (point.unpriced_count === point.record_count ? "缺参考价" : `${cost} · ${counts(point.unpriced_count)} 条缺价`)
      : cost;
    const bar = node("button", "trend-bar");
    bar.type = "button";
    bar.tabIndex = index === 0 ? 0 : -1;
    if (money(point.total_cost_usd) !== "0") bar.classList.add("has-cost");
    bar.style.setProperty("--bar-height", `${heights[index]}%`);
    bar.setAttribute("aria-label", `${period}，${price}${grain === "day" ? "，查看当天用量" : ""}`);
    if (grain === "day") {
      bar.dataset.day = point.start_date;
      bar.setAttribute("aria-controls", "usage-preview");
    } else bar.setAttribute("aria-expanded", "false");
    const fill = node("span", "trend-fill");
    const tip = node("span", "trend-tip", `${period} · ${price}`);
    fill.setAttribute("aria-hidden", "true");
    tip.setAttribute("aria-hidden", "true");
    bar.append(fill, tip);
    if (points.length <= 4 || ticks.includes(index)) {
      const label = grain === "day" ? point.start_date.slice(5).replace("-", "/")
        : grain === "month" ? point.start_date.slice(0, 7) : point.start_date.slice(0, 4);
      const tick = node("span", "trend-tick", label);
      tick.setAttribute("aria-hidden", "true");
      bar.append(tick);
    }
    bar.addEventListener("click", () => {
      if (state.analysis !== analysis || state.busy || state.stopped) return;
      if (grain === "day") {
        void run("正在查看当天用量…", async () => {
          await selectPreviewTab("daily", point.start_date);
          if (state.analysis === analysis) {
            $("usage-preview-heading").focus({preventScroll: true});
            $("usage-preview").scrollIntoView?.({block: "nearest"});
          }
        });
      } else {
        const open = bar.getAttribute("aria-expanded") !== "true";
        buttons.forEach((button) => button.setAttribute("aria-expanded", String(open && button === bar)));
      }
    });
    return bar;
  });
  bars.addEventListener("keydown", (event) => {
    const index = buttons.indexOf(event.target);
    if (index < 0) return;
    const move = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: last}[event.key];
    if (move === undefined) return;
    event.preventDefault();
    buttons[Math.max(0, Math.min(last, move))].focus();
  });
  bars.addEventListener("focusin", (event) => {
    if (!buttons.includes(event.target)) return;
    buttons.forEach((button) => { button.tabIndex = button === event.target ? 0 : -1; });
  });
  bars.append(...buttons);
  $("trend-plot").replaceChildren(bars);
  renderDailySelection();
  setTrendStatus(points.some((point) => point.unpriced_count > 0) ? "部分用量缺参考价。" : "");
}
async function loadTrend(analysis = state.analysis) {
  if (!analysis || state.stopped) return;
  const generation = state.filterGeneration;
  const active = refreshRequest("trendRequest", () => state.analysis === analysis && generation === state.filterGeneration);
  $("trend-plot").replaceChildren();
  setTrendStatus("正在读取趋势…");
  try {
    const result = await api(`/api/analysis/${encodeURIComponent(analysis.analysis_id)}/trend`, undefined, active);
    if (active()) renderTrend(result, analysis);
  } catch (error) {
    if (active()) setTrendStatus("趋势未加载。", true);
  }
}
async function analyze() {
  if (!state.ledger) throw new Error("请先加载本地资料。");
  state.syncPreviewPending = false;
  invalidate("正在更新预览…");
  const generation = state.filterGeneration; const request = ++state.analysisRequest;
  const isCurrent = () => generation === state.filterGeneration && request === state.analysisRequest && !state.stopped;
  let result;
  try {
    result = await api("/api/analysis", {
      classification_revision: state.config.revision, time_range: timeRange.getIntent(),
      project_id: $("project-select").value, availability_mode: $("availability-mode").value,
    }, isCurrent);
  } catch (error) {
    if (!isCurrent() && !error.invalidated) return;
    if (isCurrent()) $("filter-status").textContent = "预览未更新。";
    throw error;
  }
  if (!isCurrent()) return;
  state.analysis = result; state.page = 1; state.cursor = null; state.nextCursor = null; state.cursors = [null]; state.selected.clear();
  if (result.time_range?.resolved_at) state.now = result.time_range.resolved_at;
  timeRange.setResolved(AhaTimeRange.fromAnalysis(result));
  renderAvailability(result);
  const summary = result.summary;
  renderEmptyRange(result);
  const availableOnly = result.availability_mode === "available";
  const pending = result.pending_count || 0;
  const reconciliationNote = $("reconciliation-note");
  reconciliationNote.hidden = !pending || (availableOnly && Boolean(result.availability));
  reconciliationNote.replaceChildren();
  if (!reconciliationNote.hidden) reconciliationNote.append(node("span", "", `${counts(pending)} 项待核对，未计入费用。`), reviewAction());
  $("metric-cost-label").textContent = availableOnly ? "可用参考成本" : "已核实参考成本";
  $("metric-count-label").textContent = availableOnly ? "可用用量" : "用量记录数";
  $("metric-token-label").textContent = availableOnly ? "可用 Token" : "总 Token";
  $("metric-cost").textContent = money(summary.total_cost_usd);
  $("metric-count").textContent = counts(summary.record_count);
  $("metric-tokens").textContent = counts(summary.total_tokens);
  $("metric-unassigned").textContent = counts(result.unassigned_count);
  renderAssignmentCoverage(result);
  $("token-input").textContent = counts(summary.fresh_input_tokens);
  $("token-output").textContent = counts(summary.output_tokens);
  $("token-read").textContent = counts(summary.cache_read_tokens);
  $("token-write").textContent = counts(summary.cache_creation_tokens);
  $("token-strip").hidden = false;
  const coverage = result.metadata_coverage || state.ledger.metadata_coverage || {matched_sessions: 0, total_sessions: 0};
  $("coverage-note").textContent = `已识别 ${counts(coverage.matched_sessions)} / ${counts(coverage.total_sessions)} 个会话的工作目录。项目按已确认的工作目录整体关联。`;
  $("coverage-note").hidden = false;
  $("analysis-warnings").replaceChildren();
  for (const warning of result.warnings || []) {
    $("analysis-warnings").append(node("div", "warning", typeof warning === "string" ? warning : warning.message || warning.code));
  }
  $("analyze").hidden = true;
  $("filter-status").textContent = "";
  $("preview-caption").textContent = `${result.project_name} · ${rangeDescription(result)}（北京时间）`;
  void loadTrend(result);
  await renderPreview(); syncActions();
}
function table(columns, rows, selectable = false, highlightSelection = true) {
  const canSelect = (row) => !row.cwd && row.assignment_origin !== "directory_binding";
  const selectableRows = selectable ? rows.filter(canSelect) : [];
  const item = node("table"); const head = node("thead"); const tr = node("tr");
  if (selectable) {
    const cell = node("th", "table-check"); const check = node("input");
    check.type = "checkbox"; check.setAttribute("aria-label", "选择当前页全部无目录记录");
    check.setAttribute("data-usage-select", ""); check.setAttribute("data-unselectable", String(!selectableRows.length));
    check.disabled = state.busy || !selectableRows.length;
    check.checked = selectableRows.length > 0 && selectableRows.every((row) => state.selected.has(row.record_key));
    check.addEventListener("change", () => {
      selectableRows.forEach((row) => check.checked ? state.selected.set(row.record_key, row) : state.selected.delete(row.record_key));
      renderRowTable(); renderSelection();
    });
    cell.append(check); tr.append(cell);
  }
  for (const column of columns) {
    const heading = node("th", column.numeric ? "numeric" : "", column.title);
    heading.scope = "col";
    tr.append(heading);
  }
  head.append(tr); item.append(head); const body = node("tbody");
  for (const row of rows) {
    const line = node("tr", highlightSelection && state.selected.has(row.record_key) ? "selected-row" : "");
    if (selectable) {
      const cell = node("td", "table-check"); const check = node("input");
      check.type = "checkbox"; check.checked = state.selected.has(row.record_key);
      check.setAttribute("data-usage-select", ""); check.setAttribute("data-unselectable", String(!canSelect(row)));
      check.disabled = state.busy || !canSelect(row);
      check.setAttribute("aria-label", `选择 ${row.time || row.date} ${row.model} 记录`);
      check.addEventListener("change", () => {
        if (!canSelect(row)) return;
        check.checked ? state.selected.set(row.record_key, row) : state.selected.delete(row.record_key);
        line.classList.toggle("selected-row", check.checked); renderSelection();
      }); cell.append(check); line.append(cell);
    }
    for (const column of columns) {
      const cell = node("td", `${column.numeric ? "numeric" : ""}${column.wrap ? " wrap" : ""}`);
      const value = column.value(row);
      if (value instanceof Node) cell.append(value); else cell.textContent = value ?? "—";
      line.append(cell);
    }
    body.append(line);
  }
  item.append(body); return item;
}
function costCell(row) {
  const text = node("span", "", money(row.total_cost_usd));
  if (row.pricing_status === "unpriced") text.append(node("span", "subline", "未计价"));
  if (row.pricing_status === "missing_basis") text.append(node("span", "subline", "沿用历史金额"));
  return text;
}
function detailModelCell(row) {
  const text = node("span", "", row.model);
  const source = row.data_source === "codex_native" ? "Codex 原生日志" : "台账历史";
  text.append(node("span", "subline", source));
  if (row.pricing_basis) text.append(node("span", "subline", row.pricing_basis));
  return text;
}
function projectCell(row) {
  const text = node("span", "", row.project_name || "未归属");
  text.append(node("span", "subline", origins[row.assignment_origin] || row.assignment_origin || "未归属"));
  return text;
}
function aggregateColumns(kind) {
  const result = kind === "daily" ? [
    {title: "日期", value: (row) => row.date}, {title: "项目", value: (row) => row.project_name, wrap: true},
  ] : [];
  return [...result, {title: "模型", value: (row) => row.model},
    {title: "明细数", numeric: true, value: (row) => counts(row.detail_count)},
    {title: "输入", numeric: true, value: (row) => counts(row.fresh_input_tokens)},
    {title: "输出", numeric: true, value: (row) => counts(row.output_tokens)},
    {title: "总 Token", numeric: true, value: (row) => counts(row.total_tokens)},
    {title: "参考成本 USD", numeric: true, value: costCell}];
}
function renderRowTable() {
  const columns = [
    {title: "北京时间", value: (row) => row.time?.replace("T", " ").replace("+08:00", ""), wrap: false},
    {title: "项目", value: projectCell, wrap: true},
    ...(state.analysis?.availability_mode === "all" ? [{title: "使用状态", value: usageCell, wrap: true}] : []),
    {title: "模型与来源", value: detailModelCell, wrap: true},
    {title: "输入", numeric: true, value: (row) => counts(row.fresh_input_tokens)},
    {title: "输出", numeric: true, value: (row) => counts(row.output_tokens)},
    {title: "缓存读取", numeric: true, value: (row) => counts(row.cache_read_tokens)},
    {title: "缓存写入", numeric: true, value: (row) => counts(row.cache_creation_tokens)},
    {title: "参考成本 USD", numeric: true, value: costCell},
  ];
  $("preview-table").replaceChildren(table(columns, state.rows, $("usage-legacy-tools").open));
}
function renderSelection() {
  $("assignment-bar").hidden = state.tab !== "details" || !$("usage-legacy-tools").open || !state.selected.size;
  $("selection-count").textContent = `已选 ${counts(state.selected.size)} 条明细`;
  renderAssignmentMode();
  syncActions();
}
function renderAssignmentMode() {
  const sessionScope = state.tab === "details" && $("session-scope").checked;
  const hasTarget = Boolean($("assignment-project").value);
  const empty = [...$("assignment-project").options].find((option) => option.value === "");
  if (empty) empty.textContent = sessionScope ? "解除会话默认（历史归属保留）" : "取消逐条人工例外";
  $("assign").textContent = hasTarget ? "分配项目" : sessionScope ? "解除会话默认" : "取消逐条例外";
  $("assignment-mode-description").textContent = hasTarget
    ? sessionScope ? "分配所选会话的全部现存明细及后续新增明细；有效的逐条人工例外保留。" : "仅对已选记录设置人工项目例外；后续新增消费沿用其会话默认或目录规则。"
    : sessionScope ? "只解除会话的后续默认，已确认的历史归属保留。需要追溯调整时，请到项目管理中单独预览。" : "取消所选记录的逐条人工例外，返回已保存的项目归属依据。";
  AhaForms.sync();
}
async function renderPreview() {
  $("assignment-bar").hidden = true; $("pagination").hidden = true;
  if (!state.analysis) return;
  const kind = state.tab === "details" ? "detail" : state.tab;
  const params = new URLSearchParams({kind, size: "50"});
  if (state.cursor) params.set("cursor", state.cursor);
  const day = kind === "daily" ? state.dailyDate : "";
  if (day) params.set("day", day);
  const currentId = state.analysis.analysis_id;
  const tab = state.tab; const cursor = state.cursor; const generation = state.filterGeneration;
  const request = ++state.previewRequest;
  const isCurrent = () => state.analysis?.analysis_id === currentId && state.tab === tab
    && state.cursor === cursor && state.dailyDate === day && state.filterGeneration === generation
    && state.previewRequest === request && !state.stopped;
  $("preview-table").replaceChildren(node("p", "empty-state", "正在读取用量…"));
  let result;
  try {
    result = await api(`/api/analysis/${encodeURIComponent(currentId)}/details?${params}`, undefined, isCurrent);
  } catch (error) {
    if (isCurrent()) {
      $("preview-table").replaceChildren(node("p", "empty-state", "明细未加载。请更新预览。"));
      $("filter-status").textContent = "明细未加载。";
      $("analyze").hidden = false;
    } else if (!error.invalidated) return;
    throw error;
  }
  if (!isCurrent()) return;
  state.rows = result.rows; state.total = result.total; state.nextCursor = result.next_cursor || null;
  if (!state.rows.length) empty($("preview-table"), day ? `${day} 没有可显示的用量` : "当前筛选没有用量",
    day ? "清除日期筛选可查看整个预览。" : "可调整项目或时间。");
  else if (["daily", "models"].includes(state.tab)) $("preview-table").replaceChildren(table(aggregateColumns(state.tab), state.rows));
  else renderRowTable();
  $("page-label").textContent = result.total === null || result.total === undefined
    ? `本页 ${counts(state.rows.length)} 行 · 第 ${state.page} 页`
    : `共 ${counts(result.total)} 行 · 第 ${state.page} 页`;
  $("pagination").hidden = !state.rows.length;
  if (state.tab === "details") renderSelection();
  syncActions();
}
async function applyAssignment() {
  const selected = [...state.selected.values()];
  const sessionScope = state.tab === "details" && $("session-scope").checked;
  const body = {project_id: $("assignment-project").value || null};
  if (sessionScope) body.session_ids = [...new Set(selected.map((row) => row.session_id))];
  else body.keys = selected.map((row) => row.record_key);
  await api("/api/assignments", body);
  invalidateAssociations("人工归属已更新，请刷新项目费用。");
  await refreshProjects(); invalidate("人工归属已更新"); await analyze();
  notify("已更新项目归属。");
}
function claim(prefix = "claim") {
  return {purpose: $(`${prefix}-purpose`).value, amount: $(`${prefix}-amount`).value.trim(),
    currency: $(`${prefix}-currency`).value, amount_note: $(`${prefix}-note`).value};
}
function canCreateClaim(analysis) {
  return analysis?.availability_mode === "available" && !analysis.target_batch_id && hasUsage(analysis.summary);
}
function syncClaimActions() {
  const allowed = canCreateClaim(state.analysis);
  const stale = $("claim-dialog").open && state.claimAnalysis !== state.analysis;
  $("open-claim").disabled = state.busy || !allowed;
  $("create-batch").disabled = state.busy || !allowed || !$("claim-dialog").open || stale;
  const lock = $("claim-lock");
  lock.hidden = !state.analysis || allowed;
  lock.textContent = state.analysis?.availability_mode === "all" ? "切回可用用量可生成材料。" : "当前范围没有可用记录。";
  const refresh = $("claim-refresh-preview");
  refresh.hidden = !stale || Boolean(state.analysis && !allowed);
  refresh.disabled = state.busy || !state.ledger;
  refresh.textContent = state.analysis ? "采用最新预览" : "更新预览";
  const explanation = $("claim-explanation");
  explanation.hidden = !stale;
  const message = !stale ? "" : refresh.hidden
    ? "当前没有可报销用量。请调整筛选后再试。"
    : "用量已变化。请核对最新预览再保存。";
  if (explanation.textContent !== message) explanation.textContent = message;
}
function setClaimAnalysis(analysis) {
  state.claimAnalysis = analysis;
  $("claim-preview-project").textContent = analysis.project_name;
  $("claim-preview-range").textContent = `${rangeDescription(analysis)}（北京时间）`;
  $("claim-preview-count").textContent = `${counts(analysis.summary.record_count)} 条记录`;
  $("claim-preview-cost").textContent = `${money(analysis.summary.total_cost_usd)} USD`;
  syncClaimActions();
}
function openClaimDialog() {
  if (state.busy || state.stopped || !canCreateClaim(state.analysis) || $("claim-dialog").open) return;
  clearFeedback();
  for (const id of ["claim-amount", "claim-note"]) $(id).removeAttribute("aria-invalid");
  setClaimAnalysis(state.analysis);
  $("claim-dialog").showModal();
  syncClaimActions();
  $("claim-purpose").focus({preventScroll: true});
}
async function refreshClaimPreview() {
  if (state.busy || !$("claim-dialog").open) return;
  await run("正在更新用量…", async () => {
    if (!state.analysis) await analyze();
    if ($("claim-dialog").open && canCreateClaim(state.analysis)) setClaimAnalysis(state.analysis);
  });
  if ($("claim-dialog").open && state.claimAnalysis === state.analysis) $("claim-purpose").focus({preventScroll: true});
}
function claimValidationError(value) {
  if (!value.amount) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(value.amount)) return {field: "amount", message: "请填写非负金额，最多两位小数。"};
  if (!value.amount_note.trim()) return {field: "note", message: "请填写金额依据。"};
  return null;
}
function validateClaim(value) {
  const error = claimValidationError(value);
  if (error) throw new Error(error.message);
}
function submitClaim() {
  if (state.busy || state.stopped || !$("claim-dialog").open) return;
  const analysis = state.claimAnalysis;
  if (analysis !== state.analysis || !canCreateClaim(analysis)) return;
  const value = claim();
  const error = claimValidationError(value);
  for (const id of ["claim-amount", "claim-note"]) $(id).removeAttribute("aria-invalid");
  if (error) {
    notify(error.message, "error");
    const input = $(`claim-${error.field}`);
    input.setAttribute("aria-invalid", "true");
    input.focus();
    return;
  }
  void run("正在保存报销记录…", () => prepareBatch({analysis_id: analysis.analysis_id, claim: value}));
}
function ownerLink(owner, closeDialog = null) {
  const link = node("button", "batch-link", `${owner.number || "报销记录"} · v${owner.version}`);
  link.addEventListener("click", () => run("正在加载报销记录…", async () => {
    if (closeDialog) $(closeDialog).close();
    if (closeDialog === "overlap-dialog") $("claim-dialog").close();
    page("batches"); await showBatch(owner.batch_id);
    $("batch-detail").scrollIntoView({block: "start"});
  }));
  return link;
}
function renderAvailability(result) {
  const availability = result.availability;
  const target = $("availability-groups"); target.replaceChildren();
  if (!availability) { $("availability-panel").hidden = true; return; }
  const available = availability.available_summary;
  const excluded = availability.excluded_summary;
  const pending = result.pending_count || 0;
  const readOnly = availability.mode === "all";
  const reasons = [
    excluded.record_count ? `${counts(excluded.record_count)} 条已占用` : "",
    pending ? `${counts(pending)} 项待核对` : "",
  ].filter(Boolean);
  $("availability-title").textContent = readOnly ? "全部用量，仅供查看" : reasons.join(" · ");
  const summary = $("availability-summary");
  summary.replaceChildren(node("span", "", readOnly ? "切换到可用用量后可生成报销材料。" : `可用 ${counts(available.record_count)} 条。`));
  if (pending && !readOnly) summary.append(reviewAction());
  for (const group of availability.excluded_groups || []) {
    const item = node("div", "availability-group");
    const reason = {reconciliation: "待核对", identity: "已占用"}[group.reason] || group.message || "已排除";
    item.append(node("p", "", [group.date, group.model, `${counts(group.record_count)} 条明细 ${reason}`].filter(Boolean).join(" · ")));
    const owners = node("div", "availability-owners");
    for (const owner of group.owners || []) {
      owners.append(ownerLink(owner), node("span", `status ${owner.status}`, labels[owner.status] || owner.status));
    }
    if (group.owners?.length) item.append(owners);
    target.append(item);
  }
  $("availability-panel").hidden = !readOnly && !reasons.length;
}
function usageCell(row) {
  const stateLabel = {available: "可用", claimed: "已占用", ambiguous: "待核对", pending: "待核对"};
  const content = node("span", "", "");
  content.append(node("span", `status ${row.usage_state || "available"}`, stateLabel[row.usage_state] || "可用"));
  for (const owner of row.usage_owners || []) {
    const line = node("span", "subline"); line.append(ownerLink(owner)); content.append(line);
  }
  return content;
}
async function prepareBatch(payload, batchId = null) {
  validateClaim(payload.claim);
  const signature = JSON.stringify({payload, batchId});
  const prior = state.pendingBatch;
  const key = prior?.signature === signature ? prior.request.idempotency_key : crypto.randomUUID();
  const request = {...payload, idempotency_key: key};
  const pending = {request, batchId, signature, previewed: prior?.signature === signature && prior.previewed};
  state.pendingBatch = pending;
  // A lost create response must retry the original request, not fail a newer preview.
  if (pending.previewed) return saveBatch();
  const previewRequest = {...request};
  if (batchId) previewRequest.batch_id = batchId;
  const active = () => state.pendingBatch === pending && !state.stopped;
  let result;
  try { result = await api("/api/batches/preview", previewRequest, active); }
  catch (error) { if (!active() && !error.invalidated) return; throw error; }
  if (!active()) return;
  if (result.blocking) {
    renderOverlaps(result.conflicts);
    if (!batchId) invalidate("用量已变化，请更新预览");
    if ($("revision-dialog").open) $("revision-dialog").close();
    $("overlap-dialog").showModal();
    return;
  }
  pending.previewed = true;
  await saveBatch();
}
function renderOverlaps(conflicts) {
  const target = $("overlap-list"); target.replaceChildren();
  for (const conflict of conflicts) {
    const item = node("article", "overlap-item");
    item.append(node("p", "", conflict.message));
    const owners = node("div", "availability-owners");
    for (const owner of conflict.owners || []) owners.append(ownerLink(owner, "overlap-dialog"));
    item.append(owners); target.append(item);
  }
}
async function saveBatch() {
  const pending = state.pendingBatch;
  if (!pending) throw new Error("请更新预览后重新保存。");
  const path = pending.batchId ? `/api/batches/${encodeURIComponent(pending.batchId)}/revisions` : "/api/batches";
  const saved = await api(path, pending.request, () => state.pendingBatch === pending && !state.stopped);
  state.pendingBatch = null;
  $("overlap-dialog").close(); $("revision-dialog").close();
  state.revision = null;
  if (!pending.batchId) {
    $("claim-dialog").close();
    for (const id of ["claim-purpose", "claim-amount", "claim-note"]) $(id).value = "";
  }
  invalidate("已保存，请更新预览");
  let refreshed = true;
  try { await refreshBatches(); if (state.ledger) await analyze(); }
  catch { refreshed = false; }
  try { await download(saved.batch_id || saved.id, saved.version); }
  catch { throw new Error("已保存，下载失败。到报销记录重新下载。"); }
  const message = saved.lifecycle === "voided" ? "已下载已作废记录的历史材料。"
    : !saved.is_effective ? "已下载该历史版本的材料。"
    : refreshed ? "已保存报销记录，材料已下载。" : "已保存报销记录，材料已下载。请更新预览后继续。";
  notify(message);
}
async function download(id, version) {
  const path = `/api/batches/${encodeURIComponent(id)}/revisions/${version}/download`;
  let response;
  try { response = await fetch(path, {method: "HEAD", credentials: "same-origin", cache: "no-store"}); }
  catch { throw new Error("下载失败，请确认程序仍在运行后重试。"); }
  if (!response.ok) throw new Error("材料无法下载，请在报销记录中核对后重试。");
  // Let the browser stream the authenticated response directly to its download manager.
  const anchor = node("a"); anchor.href = path; anchor.download = "";
  document.body.append(anchor); anchor.click(); anchor.remove();
}
async function refreshBatches() {
  const displayedBatchId = state.batch?.id || state.batch?.batch_id;
  state.batches = (await api("/api/batches")).batches;
  $("batch-nav-count").textContent = counts(state.batches.length);
  renderBatches();
  if (displayedBatchId) await showBatch(displayedBatchId);
}
function batchStatus(row) {
  return row.lifecycle === "voided" ? row.lifecycle : row.status;
}
function renderBatches() {
  if (!state.batches.length) {
    empty($("batch-list"), "暂无报销记录", "在“用量与费用”选择项目和日期后保存。"); return;
  }
  const list = table([
    {title: "记录", value: (row) => {
      const id = row.id || row.batch_id;
      const link = node("button", "batch-link", row.number);
      link.type = "button"; link.dataset.batchId = id;
      link.addEventListener("click", () => run("正在读取报销记录…", async () => {
        await showBatch(id);
        $("batch-detail-heading").focus({preventScroll: true});
        $("batch-detail").scrollIntoView({block: "start"});
      }));
      const record = node("span"); record.append(link);
      if (row.active_version) record.append(node("span", "subline", `v${row.active_version}`));
      return record;
    }},
    {title: "项目 / 期间", wrap: true, value: (row) => {
      const text = node("span", "", row.project_name);
      text.append(node("span", "subline", `${rangeDescription(row)}（北京时间）`)); return text;
    }},
    {title: "状态", value: (row) => node("span", `status ${batchStatus(row)}`, labels[batchStatus(row)])},
    {title: "参考成本 USD", numeric: true, value: (row) => money(row.total_cost_usd)},
    {title: "申请金额", numeric: true, value: (row) => row.claim.amount == null || row.claim.amount === "" ? "未填写" : `${money(row.claim.amount)} ${row.claim.currency}`},
    {title: "创建时间", value: (row) => dateTime(row.created_at)},
  ], state.batches);
  list.className = "compact-table";
  $("batch-list").replaceChildren(list);
}
async function showBatch(id) {
  state.batch = await api(`/api/batches/${encodeURIComponent(id)}`);
  renderBatchDetail();
}
function actionButton(label, action, className = "button small") {
  const button = node("button", className, label);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}
async function markStatus(batch, revision, status) {
  await api(`/api/batches/${encodeURIComponent(batch.id || batch.batch_id)}/revisions/${revision.version}/status`, {status, expected_generation: batch.generation});
  invalidate("记录已更新，请更新预览");
  await refreshBatches();
  if (state.ledger) {
    try { await analyze(); } catch { /* The saved status is retained; the next preview can retry. */ }
  }
  notify(`已标记为“${labels[status]}”。`);
}
function renderBatchDetail() {
  const batch = state.batch; const target = $("batch-detail"); target.replaceChildren();
  if (!batch) return;
  const panel = node("section", "panel"); const header = node("div", "batch-detail-header");
  const title = node("h2", "", `${batch.number} · 修改历史`);
  title.id = "batch-detail-heading"; title.tabIndex = -1;
  const heading = node("div"); heading.append(title);
  if (batch.lifecycle === "voided") heading.append(node("p", "", "此记录已作废，历史材料可继续下载。"));
  if (batch.current_difference_count) heading.append(node("p", "warning", `${counts(batch.current_difference_count)} 条用量的当前来源值与保存依据不同，历史材料保持原值。`));
  const headerActions = node("div", "revision-actions");
  headerActions.append(actionButton("收起", () => {
    const button = [...$("batch-list").querySelectorAll("[data-batch-id]")].find((item) => item.dataset.batchId === (batch.id || batch.batch_id));
    state.batch = null; target.replaceChildren();
    (button || $("refresh-batches")).focus();
  }));
  header.append(heading, headerActions); panel.append(header);
  for (const revision of [...batch.revisions].sort((a, b) => b.version - a.version)) {
    const result = revision.analysis; const value = revision.claim;
    const item = node("article", "revision-card"); item.dataset.version = String(revision.version); item.dataset.batchId = batch.id || batch.batch_id;
    const title = node("div", "revision-title");
    title.append(node("strong", "", `v${revision.version}`));
    title.append(node("span", `status ${revision.is_effective ? "effective" : "historical"}`, revision.is_effective ? "当前记录" : "历史版本"));
    title.append(node("span", `status ${batchStatus(revision)}`, labels[batchStatus(revision)] || revision.status), node("span", "muted", dateTime(revision.created_at)));
    const meta = node("div", "revision-meta");
    meta.append(node("span", "", result.project_name), node("span", "", `${rangeDescription(result)}（北京时间）`),
      node("span", "", `参考成本 ${money(result.summary.total_cost_usd)} USD`),
      node("span", "", value.amount === null || value.amount === "" ? "申请金额未填写" : `申请 ${money(value.amount)} ${value.currency}`));
    item.append(title, meta);
    if (result.summary_complete == null) item.append(node("p", "field-help frozen-note", "沿用旧记录的冻结用量与说明，未重新判断历史资料完整性。"));
    if (value.purpose) item.append(node("p", "revision-purpose", value.purpose));
    if (value.amount_note) item.append(node("p", "revision-purpose", `金额依据：${value.amount_note}`));
    const actions = node("div", "revision-actions");
    actions.append(actionButton("下载材料", () => run("正在下载材料…", () => download(batch.id || batch.batch_id, revision.version)), "button small primary"));
    if (revision.can_edit) actions.append(actionButton("修改报销记录", () => openRevision(batch, revision)));
    if (revision.can_submit) actions.append(actionButton("标记已提交", () => run("正在更新状态…", () => markStatus(batch, revision, "submitted"))));
    if (revision.can_reimburse) actions.append(actionButton("标记已报销", () => run("正在更新状态…", () => markStatus(batch, revision, "reimbursed"))));
    if (revision.can_withdraw) actions.append(actionButton("撤回为草稿", () => openLifecycle("withdraw", batch, revision)));
    if (revision.can_void) actions.append(actionButton("作废记录", () => openLifecycle("void", batch, revision), "button small danger"));
    item.append(actions);
    if (revision.filename) item.append(node("div", "revision-file", revision.filename));
    panel.append(item);
  }
  if (batch.events?.length) {
    const details = node("details", "scope-details history-details"); details.append(node("summary", "", "操作记录"));
    const list = node("ol", "audit-list");
    const actionLabels = {create: "创建记录", revise: "修改记录", withdraw: "撤回为草稿", void: "作废记录", status: "更新状态"};
    for (const event of [...batch.events].reverse()) {
      const entry = node("li", "audit-item");
      const action = event.action === "status" ? `标记为“${labels[event.new_status] || event.new_status}”` : actionLabels[event.action] || "更新记录";
      entry.append(node("strong", "", action), node("p", "", dateTime(event.created_at)));
      if (event.reason) entry.append(node("p", "", event.reason));
      list.append(entry);
    }
    details.append(list); panel.append(details);
  }
  target.append(panel);
}
function openRevision(batch, revision) {
  if (state.busy) return;
  clearFeedback();
  state.revision = {batchId: batch.id || batch.batch_id, version: revision.version, generation: batch.generation,
    analysis: null, frozen: revision.analysis, filterGeneration: 0, request: 0};
  $("revision-caption").textContent = `${batch.number} · 修改当前记录`;
  $("revision-basis").value = "frozen";
  $("revision-basis").options[1].disabled = !state.ledger;
  $("revision-filters").hidden = true;
  for (const [target, source] of [["revision-project", "project-select"]]) {
    $(target).replaceChildren(...[...$(source).options].map((option) => option.cloneNode(true)));
    $(target).value = revision.analysis.project_id || $(source).value;
    if ($(target).selectedIndex < 0) $(target).value = "all";
  }
  revisionTimeRange.setIntent(AhaTimeRange.editableIntent(revision.analysis), AhaTimeRange.fromAnalysis(revision.analysis));
  $("revision-purpose").value = revision.claim.purpose || "";
  $("revision-amount").value = revision.claim.amount ?? "";
  $("revision-currency").value = revision.claim.currency;
  $("revision-note").value = revision.claim.amount_note || "";
  AhaForms.sync($("revision-dialog"));
  renderRevisionPreview(revision.analysis, true);
  $("revision-dialog").showModal(); syncActions();
}
function renderRevisionPreview(result, frozen = false) {
  const summary = result.summary;
  $("revision-preview").replaceChildren(
    node("strong", "", !frozen && !hasUsage(summary) ? "当前范围没有可用记录。" : `${counts(summary.record_count)} 条用量 · 参考成本 ${money(summary.total_cost_usd)} USD`),
    node("p", "field-help", `${result.project_name || "当前项目"} · ${rangeDescription(result)}（北京时间）`),
  );
  if (frozen) $("revision-preview").append(node("p", "field-help", result.summary_complete == null
    ? "沿用旧记录的冻结用量与说明，未重新判断历史资料完整性。" : "保留原记录的时间范围与冻结用量；保存时不会延长范围。"));
  if (result.pending_count) $("revision-preview").append(node("p", "field-help", `有 ${counts(result.pending_count)} 项用量待核对，合计仅含已核实部分。`));
  const excluded = result.availability?.excluded_summary?.record_count;
  if (excluded) $("revision-preview").append(node("p", "field-help", `已排除其他记录占用或待核对的 ${counts(excluded)} 条用量。`));
}
async function prepareRevisionPreview() {
  if (!state.revision) return;
  const revision = state.revision;
  state.pendingBatch = null;
  revision.analysis = null; revision.filterGeneration += 1;
  $("revision-filters").hidden = $("revision-basis").value === "frozen";
  if ($("revision-basis").value === "frozen") {
    renderRevisionPreview(revision.frozen, true); syncActions(); return;
  }
  revisionTimeRange.markPending();
  $("revision-preview").replaceChildren(node("p", "", "正在更新用量…"));
  const generation = revision.filterGeneration; const request = ++revision.request;
  const isCurrent = () => state.revision === revision && $("revision-dialog").open && $("revision-basis").value === "current"
    && generation === revision.filterGeneration && request === revision.request && !state.stopped;
  let result;
  try {
    result = await api(`/api/batches/${encodeURIComponent(revision.batchId)}/analysis`, {
      classification_revision: state.config.revision, time_range: revisionTimeRange.getIntent(),
      project_id: $("revision-project").value, base_version: revision.version, expected_generation: revision.generation,
    }, isCurrent);
  } catch (error) {
    if (!isCurrent() && !error.invalidated) return;
    if (isCurrent()) $("revision-preview").replaceChildren(node("p", "", "预览未完成，请调整条件后更新用量。"));
    throw error;
  }
  if (!isCurrent()) return;
  revision.analysis = result;
  if (result.time_range?.resolved_at) state.now = result.time_range.resolved_at;
  revisionTimeRange.setResolved(AhaTimeRange.fromAnalysis(result));
  renderRevisionPreview(result); syncActions();
}
function openLifecycle(action, batch, revision = null) {
  if (state.busy) return;
  clearFeedback();
  const settings = {
    withdraw: {title: "撤回为草稿", reason: "撤回原因", confirm: "确认撤回", description: "撤回后成为草稿，用量仍由此记录占用。"},
    void: {title: "作废记录", reason: "作废原因", confirm: "确认作废", description: "作废后用量可供其他报销记录使用，历史记录和材料仍保留。"},
  }[action];
  state.lifecycle = {action, batchId: batch.id || batch.batch_id, generation: batch.generation, signature: null, key: null};
  $("lifecycle-title").textContent = settings.title;
  $("lifecycle-description").textContent = settings.description;
  $("lifecycle-reason-label").textContent = settings.reason;
  $("lifecycle-submit").textContent = settings.confirm;
  $("lifecycle-submit").classList.toggle("danger", action === "void");
  initializeConfirmationReason($("lifecycle-reason"));
  $("lifecycle-summary").replaceChildren(node("strong", "", batch.number), node("span", "", `${batch.project_name} · ${labels[batchStatus(batch)] || "待核对"}`));
  $("lifecycle-dialog").showModal();
}
async function saveLifecycle() {
  const operation = state.lifecycle;
  if (!operation) throw new Error("请重新选择记录后操作。");
  const reason = $("lifecycle-reason").value.trim();
  if (!reason) throw new Error("请填写操作原因。");
  const body = {reason, expected_generation: operation.generation};
  const signature = JSON.stringify(body);
  if (signature !== operation.signature) { operation.key = crypto.randomUUID(); operation.signature = signature; }
  body.idempotency_key = operation.key;
  await api(`/api/batches/${encodeURIComponent(operation.batchId)}/${operation.action}`, body);
  $("lifecycle-dialog").close(); state.lifecycle = null;
  invalidate("记录已更新，请更新预览");
  await refreshBatches();
  if (state.ledger) await analyze();
  notify({withdraw: "已撤回为草稿。", void: "已作废，用量已释放。"}[operation.action]);
}
function renderEmptyRange(result) {
  const coverage = state.ledger?.coverage;
  const show = !hasUsage(result.summary) && coverage?.start_date;
  $("empty-range-note").hidden = !show;
  if (show) $("empty-range-description").textContent = `当前筛选没有可计入的用量。本地明细覆盖 ${coverage.start_date} 至 ${coverage.end_date}。`;
}
async function viewAllHistory() {
  $("project-select").value = "all";
  $("availability-mode").value = "all";
  AhaForms.sync();
  timeRange.setIntent({kind: "preset", preset: "all", follow_now: false});
  await analyze();
  notify("已显示全部历史。需要申请报销时，请切换到“可用用量”。", "info");
}
function currentSource(kind) { return state.sources.find((source) => source.kind === kind && source.configured); }
function sourceSettingsActive(settings) {
  return settings && state.sourceSettings === settings && $("source-dialog").open && !state.stopped;
}
function syncSourceSettings() {
  const settings = state.sourceSettings;
  const blocked = !sourceSettingsActive(settings) || settings.loading || state.busy || state.syncBusy || Boolean(state.sourceSave);
  const distribution = $("wsl-distribution");
  $("windows-source-root").disabled = blocked;
  $("windows-source-since").disabled = blocked;
  $("windows-source-all-history").disabled = blocked;
  $("save-windows-source").disabled = blocked;
  distribution.disabled = blocked || distribution.options.length < 2;
  $("wsl-source-root").disabled = blocked || !distribution.value;
  $("wsl-source-since").disabled = blocked || !distribution.value;
  $("wsl-source-all-history").disabled = blocked || !distribution.value;
  $("save-wsl-source").disabled = blocked || !distribution.value;
}
function sourceSettingsFeedback(message = "", error = "") {
  $("source-settings-status").textContent = message;
  $("source-settings-status").hidden = !message;
  $("source-settings-error").textContent = error;
  $("source-settings-error").hidden = !error;
}
function populateSourceSettings(settings) {
  const local = currentSource("windows");
  const wsl = currentSource("wsl");
  const localRoot = $("windows-source-root");
  localRoot.value = local?.root || "";
  localRoot.placeholder = settings.windowsDefault || "留空自动查找 Windows 的 Codex 数据目录";
  $("windows-source-since").value = local ? local.since || "" : settings.historyDefaultSince;
  const select = $("wsl-distribution");
  const available = new Set(settings.distributions);
  if (wsl?.distribution) available.add(wsl.distribution);
  const placeholder = node("option", "", "请选择发行版");
  placeholder.value = "";
  select.replaceChildren(placeholder, ...Array.from(available, (name) => {
    const option = node("option", "", name); option.value = name; return option;
  }));
  select.value = wsl?.distribution || "";
  $("wsl-source-root").value = wsl?.root || "";
  $("wsl-source-since").value = wsl ? wsl.since || "" : settings.historyDefaultSince;
  $("wsl-discovery-note").hidden = settings.loading || available.size > 0;
  $("wsl-discovery-note").textContent = "未发现 WSL 发行版。可使用 Windows 来源，或启动所用发行版后重新打开此设置。";
  syncActions();
}
async function openSourceSettings(trigger) {
  const dialog = $("source-dialog");
  if (dialog.open || state.stopped) return;
  clearFeedback();
  const settings = state.sourceSettings = {trigger, loading: true, windowsDefault: "", distributions: [], historyDefaultSince: ""};
  const isCurrent = () => sourceSettingsActive(settings);
  const sourcesAtRequest = state.sources;
  $("source-data-directory").textContent = state.dataDirectory;
  sourceSettingsFeedback("正在查找 Codex 数据目录和 WSL 发行版…");
  dialog.showModal();
  populateSourceSettings(settings);
  try {
    const result = await api("/api/codex-sources", undefined, isCurrent);
    if (!isCurrent()) return;
    if (state.sources === sourcesAtRequest) updateSources(result.sources);
    settings.windowsDefault = result.windows_default || "";
    settings.distributions = result.distributions || [];
    settings.historyDefaultSince = result.history_default_since || "";
    sourceSettingsFeedback();
  } catch (error) {
    if (isCurrent()) sourceSettingsFeedback("", error.message);
  } finally {
    if (isCurrent()) {
      settings.loading = false;
      populateSourceSettings(settings);
      renderSource();
    }
  }
}
async function saveSourceSettings(kind) {
  const settings = state.sourceSettings;
  if (!sourceSettingsActive(settings) || $(`save-${kind}-source`).disabled) return;
  const body = {kind, root: $(`${kind}-source-root`).value.trim(), since: $(`${kind}-source-since`).value};
  if (kind === "wsl") body.distribution = $("wsl-distribution").value;
  const operation = state.sourceSave = {focus: document.activeElement};
  const isCurrent = () => state.sourceSave === operation && sourceSettingsActive(settings);
  const name = sourceNames[kind];
  sourceSettingsFeedback(`正在确认 ${name} 来源…`);
  syncActions();
  try {
    const result = await api("/api/codex-sources", body, isCurrent);
    if (state.sourceSave !== operation || state.stopped) return;
    const before = currentSource(kind);
    updateSources(result.sources);
    const saved = currentSource(kind);
    if (saved?.root !== before?.root || saved?.distribution !== before?.distribution || saved?.since !== before?.since) state.sync = null;
    renderSource();
    quotaCycles.sourcesChanged();
    if (!isCurrent()) return;
    $(`${kind}-source-root`).value = saved?.root || body.root;
    $(`${kind}-source-since`).value = saved?.since || "";
    sourceSettingsFeedback(`已确认 ${name} 来源。关闭设置后可立即同步。`);
  } catch (error) {
    if (isCurrent()) sourceSettingsFeedback("", error.message);
  } finally {
    if (state.sourceSave === operation) {
      state.sourceSave = null;
      syncActions();
      const focus = operation.focus;
      if (sourceSettingsActive(settings) && document.activeElement === document.body
        && focus?.isConnected && !focus.disabled && focus.getClientRects().length) focus.focus({preventScroll: true});
    }
  }
}
function backupActive(generation) { return generation === state.backupGeneration && !state.stopped; }
function backupProgress(message, percentage = null) {
  $("backup-progress").hidden = false;
  $("backup-progress-text").textContent = message;
  if (percentage === null) $("backup-progress-bar").removeAttribute("value");
  else $("backup-progress-bar").value = percentage;
}
function renderBackupResult(job) {
  const target = $("backup-result"); target.replaceChildren(); target.hidden = false;
  if (job.status === "cancelled") {
    target.append(node("p", "", "此次操作已取消，当前台账保持不变。")); return;
  }
  if (job.kind === "backup") {
    target.append(node("strong", "", "完整备份已生成，请下载保存"),
      node("p", "", "下载后请保存到你的备份位置。退出程序前完成下载。"),
      actionButton("下载完整备份", () => { void downloadBackup(job.id).catch((error) => notify(error.message, "error")); }, "button primary"));
  } else {
    target.append(node("strong", "", "已还原到新目录，当前台账未被替换"),
      node("p", "path-output", job.result.destination),
      actionButton("打开还原台账", () => run("正在打开还原台账…", async () => {
        const result = await api(`/api/backups/${encodeURIComponent(job.id)}/open`, {});
        notify(result.message, "info");
      }), "button primary"),
      node("p", "field-help", "请在新打开的页面确认本机来源，再接续当前电脑的用量。默认双击程序仍打开原资料目录；下次继续使用还原台账，可运行以下打开命令。"));
    if (job.result.open_command) target.append(node("code", "path-output", job.result.open_command),
      actionButton("复制打开命令", () => {
        if (!navigator.clipboard?.writeText) { notify("请选择上方打开命令，手动复制后使用。", "info"); return; }
        void navigator.clipboard.writeText(job.result.open_command).then(() => notify("打开命令已复制。"))
          .catch(() => notify("请选中打开命令，手动复制后使用。", "info"));
      }));
  }
}
async function downloadBackup(id) {
  const path = `/api/backups/${encodeURIComponent(id)}/download`;
  let response;
  try { response = await fetch(path, {method: "HEAD", credentials: "same-origin", cache: "no-store"}); }
  catch { throw new Error("连接中断，完整备份尚未下载，请重试。"); }
  if (!response.ok) throw new Error("此完整备份暂时无法下载，请重新生成或重试。");
  const anchor = node("a"); anchor.href = path; anchor.download = "";
  document.body.append(anchor); anchor.click(); anchor.remove();
}
async function watchBackup(job, generation) {
  if (!backupActive(generation)) return;
  state.backupJob = job;
  while (backupActive(generation) && job.status === "running") {
    backupProgress(job.kind === "backup" ? "正在生成并校验完整备份…" : "正在校验备份并还原到新目录…");
    await new Promise((resolve) => setTimeout(resolve, 450));
    if (!backupActive(generation)) return;
    job = await api(`/api/backups/${encodeURIComponent(job.id)}`, undefined, () => backupActive(generation));
    if (!backupActive(generation)) return;
    state.backupJob = job;
  }
  if (!backupActive(generation)) return;
  if (job.status === "failed") throw new Error(job.message || "备份或还原未完成，当前台账保持不变。");
  renderBackupResult(job);
  notify(job.status === "cancelled" ? "此次备份或还原已取消。" : job.kind === "backup" ? "完整备份已生成，请下载保存。" : "已还原到独立新目录。", "info");
}
function finishBackupOperation(generation) {
  if (!backupActive(generation)) return;
  state.backupBusy = false; state.backupController = null;
  $("backup-progress").hidden = true; syncActions();
}
async function createFullBackup() {
  if (state.backupBusy || state.stopped) return;
  const generation = ++state.backupGeneration;
  state.backupBusy = true; state.backupJob = null; state.backupUpload = null;
  clearFeedback(); $("backup-result").hidden = true;
  backupProgress("正在准备完整备份…"); syncActions();
  try {
    const job = await api("/api/backups", {});
    if (!backupActive(generation)) { void api(`/api/backups/${encodeURIComponent(job.id)}/cancel`, {}).catch(() => {}); return; }
    await watchBackup(job, generation);
  } catch (error) { if (backupActive(generation)) notify(error.message, "error"); }
  finally { finishBackupOperation(generation); }
}
async function uploadBackupChunk(id, offset, chunk, signal) {
  let response;
  try {
    response = await fetch(`/api/restore-uploads/${encodeURIComponent(id)}/chunks`, {
      method: "POST", credentials: "same-origin", cache: "no-store", signal,
      headers: {"Content-Type": "application/octet-stream", "X-AHA-CSRF": state.csrf, "X-AHA-Upload-Offset": String(offset)},
      body: chunk,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("备份上传中断，当前台账未被修改，请重试。");
  }
  let result;
  try { result = await response.json(); }
  catch { throw new Error("无法读取备份上传结果，请重新上传。"); }
  if (!response.ok) throw new Error(result.message || "备份上传未完成，请重试。");
  return result;
}
async function restoreFullBackup() {
  if (state.backupBusy || state.stopped) return;
  const file = $("restore-file").files?.[0];
  if (!file) { notify("请选择完整 aha 备份文件。", "error"); return; }
  if (!file.size || file.size > state.backupLimits.archive_bytes) { notify("完整备份包大小无效或超过 4 GiB。", "error"); return; }
  const destination = $("restore-destination").value.trim();
  const generation = ++state.backupGeneration;
  state.backupBusy = true; state.backupJob = null; state.backupUpload = null;
  const controller = new AbortController(); state.backupController = controller;
  clearFeedback(); $("backup-result").hidden = true;
  backupProgress("正在准备上传完整备份…", 0); syncActions();
  let upload;
  try {
    upload = await api("/api/restore-uploads", {size: file.size});
    if (!backupActive(generation)) { void api(`/api/restore-uploads/${encodeURIComponent(upload.id)}/cancel`, {}).catch(() => {}); return; }
    state.backupUpload = upload.id;
    const chunkBytes = Math.min(upload.chunk_bytes, state.backupLimits.chunk_bytes);
    for (let offset = 0; offset < file.size;) {
      const chunk = file.slice(offset, Math.min(file.size, offset + chunkBytes));
      const result = await uploadBackupChunk(upload.id, offset, chunk, controller.signal);
      if (!backupActive(generation)) return;
      const expected = offset + chunk.size;
      if (result.received !== expected) throw new Error("备份上传进度不一致，请重新上传。");
      offset = result.received;
      backupProgress(`正在上传完整备份：${Math.floor(offset / file.size * 100)}%`, offset / file.size * 100);
    }
    const job = await api(`/api/restore-uploads/${encodeURIComponent(upload.id)}/restore`, {destination});
    if (!backupActive(generation)) { void api(`/api/backups/${encodeURIComponent(job.id)}/cancel`, {}).catch(() => {}); return; }
    state.backupUpload = null;
    await watchBackup(job, generation);
  } catch (error) {
    if (upload && !state.backupJob) void api(`/api/restore-uploads/${encodeURIComponent(upload.id)}/cancel`, {}).catch(() => {});
    if (backupActive(generation) && error.name !== "AbortError") notify(error.message, "error");
  } finally { finishBackupOperation(generation); }
}
async function cancelBackupOperation() {
  if (!state.backupBusy || state.stopped) return;
  const job = state.backupJob, upload = state.backupUpload;
  const generation = ++state.backupGeneration;
  state.backupController?.abort(); state.backupUpload = null;
  backupProgress("正在取消此次操作…");
  try {
    const result = job ? await api(`/api/backups/${encodeURIComponent(job.id)}/cancel`, {})
      : upload ? await api(`/api/restore-uploads/${encodeURIComponent(upload)}/cancel`, {}) : {status: "cancelled"};
    if (!backupActive(generation)) return;
    if (result.kind) await watchBackup(result, generation);
    else renderBackupResult({status: "cancelled"});
  } catch (error) { if (backupActive(generation)) notify(error.message, "error"); }
  finally { finishBackupOperation(generation); }
}
function renderUnfinishedUploads() {
  $("unfinished-uploads").hidden = !state.pendingBackupUploads.length;
}
async function clearUnfinishedUploads() {
  for (const upload of state.pendingBackupUploads) await api(`/api/restore-uploads/${encodeURIComponent(upload.id)}/cancel`, {});
  state.pendingBackupUploads = []; renderUnfinishedUploads();
  notify("未完成的上传已清理，当前台账保持不变。");
}
async function openBackupDialog() {
  clearFeedback(); $("backup-dialog").showModal();
  $("backup-data-directory").textContent = state.dataDirectory;
  if (state.backupJob?.status === "completed") renderBackupResult(state.backupJob);
  syncActions();
  const generation = state.backupGeneration;
  const isCurrent = () => generation === state.backupGeneration && $("backup-dialog").open && !state.stopped;
  try {
    const status = await api("/api/status", undefined, isCurrent);
    if (!isCurrent()) return;
    state.pendingBackupUploads = (status.restore_uploads || []).filter((item) => item.id !== state.backupUpload);
    renderUnfinishedUploads();
    if (!state.backupBusy && status.backup) {
      state.backupJob = status.backup;
      if (status.backup.status === "running") {
        state.backupBusy = true; const resumed = ++state.backupGeneration;
        void watchBackup(status.backup, resumed).catch((error) => {
          if (backupActive(resumed)) notify(error.message, "error");
        }).finally(() => finishBackupOperation(resumed));
      } else if (status.backup.status === "completed") renderBackupResult(status.backup);
    }
    syncActions();
  } catch (error) { if (isCurrent()) notify(error.message, "error"); }
}
async function initialize() {
  const status = await api("/api/status");
  state.csrf = status.csrf_token; state.today = status.today; state.now = status.now; state.ledger = status.ledger;
  updateSources(status.sources);
  state.dataDirectory = status.data_directory || "";
  state.backupLimits = status.backup_limits || state.backupLimits;
  $("source-data-directory").textContent = state.dataDirectory;
  $("backup-data-directory").textContent = state.dataDirectory;
  state.backupJob = status.backup || null;
  state.pendingBackupUploads = status.restore_uploads || []; renderUnfinishedUploads();
  if (state.backupJob?.status === "running") {
    state.backupBusy = true;
    const generation = ++state.backupGeneration;
    void watchBackup(state.backupJob, generation).catch((error) => {
      if (backupActive(generation)) notify(error.message, "error");
    }).finally(() => finishBackupOperation(generation));
  }
  const latestSync = status.sync || status.startup_sync;
  const currentSync = syncMatchesSources(latestSync) ? latestSync : null;
  state.sync = currentSync; state.syncBusy = syncStatus(currentSync) === "running";
  $("app-version").textContent = `v${status.version}`;
  renderSource();
  if (currentSync?.status === "running") {
    const generation = ++state.syncGeneration;
    void watchSync(currentSync, generation).catch((error) => {
      if (generation !== state.syncGeneration || state.stopped) return;
      state.syncBusy = false; handleSyncError(error); renderSource(); refreshPendingSyncPreview();
    });
  }
  const generation = state.syncGeneration;
  const isCurrent = () => state.syncGeneration === generation && !state.stopped;
  await Promise.all([refreshProjects(isCurrent), refreshReconciliations(isCurrent), refreshBatches()]);
  if (isCurrent()) await analyze();
}
const reconciliationFilters = {
  type: "reconciliation-type", source_id: "reconciliation-source", start_date: "reconciliation-start",
  end_date: "reconciliation-end", eligibility: "reconciliation-eligibility",
};
const reconciliationStale = new Set(["invalid_cursor", "stale_reconciliation_batch", "empty_reconciliation_batch", "stale_case", "case_not_found"]);
function currentReconciliation(view) {
  return view && state.reconciliationView === view && $("reconciliation-dialog").open && !state.stopped;
}
function reconciliationFeedback(kind, message = "") {
  const target = $(`reconciliation-${kind}`);
  target.textContent = message;
  target.hidden = !message;
}
function readReconciliationFilters() {
  return Object.fromEntries(Object.entries(reconciliationFilters).map(([field, id]) => [field, $(id).value]).filter(([, value]) => value));
}
function clearReconciliationPreview(view) {
  view.previewRequest += 1;
  view.previewing = false;
  view.preview = null;
  $("reconciliation-batch-reason").value = "";
  $("reconciliation-batch-form").hidden = true;
}
function clearReconciliationSelection(view) {
  view.selected.clear();
  view.allFiltered = false;
  clearReconciliationPreview(view);
}
function syncReconciliationActions() {
  const view = state.reconciliationView;
  if (!currentReconciliation(view)) return;
  const saving = state.busy || view.saving;
  const locked = saving || view.loading || !view.page;
  const eligible = view.page?.eligible_count || 0;
  const selected = view.allFiltered ? eligible : view.selected.size;
  const pageChecks = view.controls.filter(({check}) => check);
  const pageSelected = pageChecks.filter(({row}) => view.allFiltered || view.selected.has(row.id)).length;
  $("reconciliation-close").disabled = saving;
  Object.values(reconciliationFilters).forEach((id) => { $(id).disabled = saving; });
  $("reconciliation-search").disabled = saving;
  $("reconciliation-toolbar").hidden = !eligible;
  const selectPage = $("reconciliation-select-page");
  selectPage.checked = !!pageChecks.length && pageSelected === pageChecks.length;
  selectPage.indeterminate = pageSelected > 0 && pageSelected < pageChecks.length;
  selectPage.disabled = locked || view.allFiltered || !pageChecks.length;
  $("reconciliation-select-all").disabled = locked || view.allFiltered || !eligible;
  $("reconciliation-select-all").textContent = `全选符合条件的 ${counts(eligible)} 项`;
  $("reconciliation-clear-selection").disabled = locked || !selected;
  $("reconciliation-selection").textContent = view.allFiltered ? `已选 ${counts(selected)} 项（含其他页）` : `已选 ${counts(selected)} 项`;
  $("reconciliation-preview").disabled = locked || !selected || view.previewing || !!view.preview;
  $("reconciliation-preview").textContent = view.previewing ? "正在预览…" : "预览批量确认";
  $("reconciliation-batch-reason").disabled = locked;
  $("reconciliation-batch-cancel").disabled = locked;
  $("reconciliation-batch-submit").disabled = locked || !view.preview;
  $("reconciliation-pagination").hidden = !view.page || (view.pageIndex === 0 && !view.page.next_cursor);
  $("reconciliation-prev").disabled = locked || view.pageIndex === 0;
  $("reconciliation-next").disabled = locked || !view.page?.next_cursor;
  for (const {row, check, detail, form} of view.controls) {
    if (check) {
      check.checked = view.allFiltered || view.selected.has(row.id);
      check.disabled = locked || view.allFiltered;
    }
    detail.disabled = locked;
    if (form) {
      form.select.disabled = locked;
      form.reason.disabled = locked;
      form.submit.disabled = locked || !form.select.options.length;
    }
  }
  AhaForms.sync($("reconciliation-dialog"));
}
function reconciliationPageStatus(view) {
  const page = view.page;
  const status = $("reconciliation-page-status");
  if (view.loading) status.textContent = "正在读取核对事项…";
  else if (page) status.textContent = `筛选结果 ${counts(page.total)} 项 · ${counts(page.eligible_count)} 项可批量确认${page.total ? ` · 第 ${counts(view.pageIndex + 1)} 页` : ""}`;
  else status.textContent = view.dirty ? "筛选条件已修改，请点击筛选。" : "";
}
function resetReconciliationPage(view) {
  clearReconciliationSelection(view);
  view.pageRequest += 1;
  view.loading = false;
  view.page = null;
  view.pageIndex = 0;
  view.cursors = [null];
  renderReconciliationPage(view);
  reconciliationPageStatus(view);
  syncReconciliationActions();
}
function renderReconciliationSources(sources, selected) {
  const select = $("reconciliation-source");
  const available = [{id: "", name: "全部来源"}, ...sources];
  if (selected && !available.some((source) => source.id === selected)) {
    const previous = [...select.options].find((option) => option.value === selected);
    available.push({id: selected, name: previous?.textContent || "所选来源"});
  }
  select.replaceChildren(...available.map((source) => {
    const option = node("option", "", source.name);
    option.value = source.id;
    return option;
  }));
  select.value = selected;
}
async function loadReconciliationPage(view, pageIndex = 0) {
  if (!currentReconciliation(view)) return false;
  const request = ++view.pageRequest;
  const active = () => currentReconciliation(view) && view.pageRequest === request;
  const query = new URLSearchParams({...view.filters, size: "50"});
  const cursor = view.cursors[pageIndex];
  if (cursor) query.set("cursor", cursor);
  view.loading = true;
  reconciliationFeedback("error");
  reconciliationPageStatus(view);
  syncReconciliationActions();
  try {
    const page = await api(`/api/reconciliations/page?${query}`, undefined, active);
    if (!active()) return false;
    if (view.page && view.page.version !== page.version) {
      clearReconciliationSelection(view);
      view.cursors = [null];
      reconciliationFeedback("error", "待核对事项已更新，请重新选择。");
    }
    view.page = page;
    view.pageIndex = pageIndex;
    view.cursors[pageIndex + 1] = page.next_cursor;
    renderReconciliationSources(page.sources, view.filters.source_id || "");
    renderReconciliationPage(view);
    return true;
  } catch (error) {
    if (!active()) return false;
    if (cursor && error.code === "invalid_cursor") return reloadReconciliations(view, "待核对事项已更新，请重新选择。");
    reconciliationFeedback("error", error.message);
    return false;
  } finally {
    if (active()) {
      view.loading = false;
      reconciliationPageStatus(view);
      syncReconciliationActions();
    }
  }
}
async function reloadReconciliations(view, message) {
  resetReconciliationPage(view);
  const request = view.pageRequest + 1;
  const loaded = await loadReconciliationPage(view);
  if (loaded && currentReconciliation(view) && request === view.pageRequest) reconciliationFeedback("error", message);
  return loaded;
}
async function openReconciliations(trigger = $("review-data")) {
  const dialog = $("reconciliation-dialog");
  if (dialog.open || state.stopped) return;
  Object.entries(reconciliationFilters).forEach(([field, id]) => { $(id).value = field === "eligibility" ? "all" : ""; });
  const view = {
    trigger, filters: readReconciliationFilters(), page: null, pageIndex: 0, cursors: [null], controls: [], pageRequest: 0,
    loading: false, dirty: false, selected: new Set(), allFiltered: false, preview: null, previewRequest: 0, previewing: false, saving: false,
  };
  state.reconciliationView = view;
  reconciliationFeedback("saved");
  dialog.showModal();
  return loadReconciliationPage(view);
}
function renderReconciliationPage(view) {
  const target = $("reconciliation-list");
  AhaForms.destroy(target);
  target.replaceChildren();
  view.controls = [];
  const page = view.page;
  if (!page) return;
  if (!page.cases.length) {
    target.append(node("p", "field-help", "当前筛选范围内没有待核对事项。"));
    return;
  }
  for (const row of page.cases) {
    const card = node("article", "reconciliation-card");
    const line = node("div", "reconciliation-row");
    const facts = node("div");
    const context = [row.date, row.model, row.source_name].filter(Boolean).join(" · ");
    facts.append(node("h3", "", row.message || "来源用量需要核对"),
      node("p", row.batch_eligible ? "reconciliation-meta reconciliation-eligible" : "reconciliation-meta",
        [context, row.batch_eligible ? "可批量确认" : "需单独核对"].filter(Boolean).join(" · ")));
    const detail = node("button", "button", "查看依据");
    detail.type = "button";
    detail.setAttribute("data-reconciliation-detail", row.id);
    detail.setAttribute("aria-expanded", "false");
    detail.setAttribute("aria-controls", `reconciliation-detail-${row.id}`);
    const details = node("div", "reconciliation-details");
    details.id = `reconciliation-detail-${row.id}`;
    details.hidden = true;
    const controls = {row, detail, check: null, form: null};
    if (row.batch_eligible) {
      const check = node("input");
      check.type = "checkbox";
      check.setAttribute("data-reconciliation-select", row.id);
      check.setAttribute("aria-label", context ? `选择 ${context} 的核对事项` : "选择核对事项");
      check.addEventListener("change", () => {
        if (check.disabled || !currentReconciliation(view) || view.page !== page) return;
        setReconciliationSelection(view, [row.id], check.checked);
      });
      controls.check = check;
    }
    let detailRequest = 0;
    detail.addEventListener("click", async () => {
      if (detail.disabled || !currentReconciliation(view) || view.page !== page) return;
      const show = details.hidden;
      details.hidden = !show;
      detail.textContent = show ? "收起依据" : "查看依据";
      detail.setAttribute("aria-expanded", String(show));
      const request = ++detailRequest;
      if (!show || controls.form) return;
      const active = () => currentReconciliation(view) && view.page === page && detailRequest === request;
      details.replaceChildren(node("p", "field-help", "正在读取核对依据…"));
      try {
        const {case: entry} = await api(`/api/reconciliations/${encodeURIComponent(row.id)}`, undefined, active);
        if (!active()) return;
        if (entry.generation !== row.generation) {
          await reloadReconciliations(view, "核对依据已更新，请重新查看。");
          return;
        }
        controls.form = renderReconciliationDetail(view, details, entry);
        syncReconciliationActions();
      } catch (error) {
        if (!active()) return;
        if (reconciliationStale.has(error.code)) {
          await reloadReconciliations(view, error.message);
          return;
        }
        const message = node("p", "field-help", error.message);
        message.setAttribute("role", "alert");
        details.replaceChildren(message);
      }
    });
    view.controls.push(controls);
    line.append(controls.check || node("span"), facts, detail);
    card.append(line, details);
    target.append(card);
  }
}
function renderReconciliationDetail(view, target, entry) {
  target.replaceChildren();
  const choiceLabels = {current: "保留当前值", candidate: "采用候选修订", same: "确认为同一消费", independent: "确认为独立消费"};
  const facts = node("div", "reconciliation-facts");
  if (entry.type === "directory") {
    facts.append(node("p", "", `已保存目录：${entry.current_cwd || "未提供"}`),
      node("p", "", `本次目录：${entry.candidate_cwd || (entry.candidate_status === "conflict" ? "存在多个不同目录，尚无法确定" : "当前电脑未找到唯一目录")}`));
  }
  if (entry.current_cost_usd != null) facts.append(node("p", "", `当前参考成本：${money(entry.current_cost_usd)} USD`));
  if (entry.candidate_cost_usd != null) facts.append(node("p", "", `候选参考成本：${money(entry.candidate_cost_usd)} USD`));
  if (entry.type === "native_uncertain" && entry.pending_reason) {
    facts.append(node("p", "", sourceIssueLabels[entry.pending_reason] || "该条用量的依据还无法核实。"));
  }
  for (const [key, label] of [["previous", "此前来源"], ["observed", "本次来源"]]) {
    if (entry[key]) facts.append(node("p", "", `${label} ${counts(entry[key].detail ?? entry[key].detail_count)} 条明细`));
  }
  for (const [key, label] of [["current", "当前依据"], ["candidate", "候选依据"]]) {
    const value = entry[key] || entry[`${key}_summary`];
    if (value && typeof value === "object") {
      const summary = value.summary || value;
      const parts = [value.source_name || value.source?.name];
      if (summary.total_cost_usd != null) parts.push(`参考成本 ${money(summary.total_cost_usd)} USD`);
      if (summary.request_count != null || summary.record_count != null) parts.push(`${counts(summary.request_count ?? summary.record_count)} 条记录`);
      if (summary.created_at != null) parts.push(dateTime(Number(summary.created_at) * 1000, true));
      if (summary.session_id) parts.push(`会话 ${summary.session_id}`);
      for (const [field, title] of [["input_tokens", "输入"], ["output_tokens", "输出"], ["cache_read_tokens", "缓存读取"], ["cache_creation_tokens", "缓存写入"]]) {
        if (summary[field] != null) parts.push(`${title} ${counts(summary[field])}`);
      }
      facts.append(node("p", "", `${label}：${parts.filter(Boolean).join(" · ") || "保留原始来源依据"}`));
    }
  }
  const form = node("form"); const selectLabel = node("label", "field", "采用依据"); const select = node("select");
  for (const choice of entry.choices || []) {
    const value = typeof choice === "string" ? choice : choice.value;
    const label = entry.type === "source" && value === "current" ? "确认此来源，保留本地历史"
      : entry.type === "directory" ? (value === "candidate" ? "采用当前电脑目录" : "保留已保存目录")
      : entry.type === "native_overlap" ? (value === "independent" ? "确认为新用量" : "沿用已入账历史")
      : entry.type === "native_uncertain" ? "确认排除候选"
      : choiceLabels[value] || choice.label || "确认来源关系";
    const option = node("option", "", label); option.value = value; select.append(option);
  }
  selectLabel.append(select);
  const reasonLabel = node("label", "field", "核对说明"); const reason = node("textarea"); reason.rows = 2; reason.maxLength = 4000; reason.required = true; reasonLabel.append(reason);
  initializeConfirmationReason(reason);
  const submit = node("button", "button primary", "确认依据"); submit.type = "submit"; submit.disabled = !select.options.length;
  submit.setAttribute("data-reconciliation-submit", entry.id);
  form.append(selectLabel, reasonLabel, submit);
  const attempt = {};
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!submit.disabled) void commitReconciliation(view, `/api/reconciliations/${encodeURIComponent(entry.id)}`,
      {choice: select.value, reason: reason.value.trim(), expected_generation: entry.generation}, attempt);
  });
  target.append(facts, form);
  AhaForms.mount(form);
  return {select, reason, submit};
}
function setReconciliationSelection(view, ids, checked) {
  for (const id of ids) {
    if (checked) view.selected.add(id);
    else view.selected.delete(id);
  }
  clearReconciliationPreview(view);
  reconciliationFeedback("error");
  syncReconciliationActions();
}
function reconciliationBatchSummary(preview) {
  const {count, candidate_count: candidateCount, current_cost_usd: currentCost, candidate_cost_usd: candidateCost} = preview;
  if (!Number.isInteger(candidateCount) || candidateCount < 0 || candidateCount > count
      || (candidateCount > 0 && [currentCost, candidateCost].some((value) => typeof value !== "string" || !value.trim()))) {
    throw new Error("无法显示本批核对的参考成本影响，请重新预览。");
  }
  const total = `将确认 ${counts(count)} 项`;
  if (!candidateCount) return `${total}，均沿用已入账的历史用量和参考成本。`;
  const effect = `${counts(candidateCount)} 项采用 Codex 原生候选的发生时间、用量和参考成本，参考成本合计由 ${money(currentCost)} USD 调整为 ${money(candidateCost)} USD。`;
  const historicalCount = count - candidateCount;
  const retained = historicalCount ? `${counts(historicalCount)} 项沿用已入账的历史用量和参考成本。` : "";
  return `${total}。${effect}${retained}`;
}
async function previewReconciliationBatch(view) {
  if (!currentReconciliation(view) || view.loading || state.busy || view.previewing || view.preview || !view.page) return;
  const selected = view.allFiltered ? view.page.eligible_count : view.selected.size;
  if (!selected) return;
  const selection = {filters: view.filters};
  if (!view.allFiltered) selection.ids = [...view.selected].sort();
  const page = view.page;
  const request = ++view.previewRequest;
  const active = () => currentReconciliation(view) && view.previewRequest === request;
  view.previewing = true;
  reconciliationFeedback("error");
  syncReconciliationActions();
  try {
    const preview = await api("/api/reconciliations/batch-preview", {...selection, version: page.version}, active);
    if (!active()) return;
    if (preview.count !== selected) {
      await reloadReconciliations(view, "可批量确认的事项已更新，请重新选择。");
      return;
    }
    $("reconciliation-batch-summary").textContent = reconciliationBatchSummary(preview);
    view.preview = {selection, hash: preview.preview_hash, attempt: {}};
    initializeConfirmationReason($("reconciliation-batch-reason"));
    $("reconciliation-batch-form").hidden = false;
    if (page === view.page && [document.body, $("reconciliation-preview")].includes(document.activeElement)) {
      $("reconciliation-batch-reason").focus();
    }
  } catch (error) {
    if (!active()) return;
    if (reconciliationStale.has(error.code)) await reloadReconciliations(view, error.message);
    else reconciliationFeedback("error", error.message);
  } finally {
    if (active()) {
      view.previewing = false;
      syncReconciliationActions();
    }
  }
}
async function refreshReconciledUsage(generation, refreshProjectConfig) {
  const active = () => generation === state.filterGeneration && !state.stopped;
  try {
    await Promise.all([refreshLedger(active), refreshProjectConfig ? refreshProjects(active) : null]);
    if (!active() || !state.ledger) return;
    const preview = analyze();
    generation = state.filterGeneration;
    await preview;
  } catch (error) {
    if (active()) $("filter-status").textContent = `核对结果已保存。请点击“更新预览”重试。${error.message}`;
  }
}
async function commitReconciliation(view, path, payload, attempt) {
  if (!currentReconciliation(view) || state.busy || view.loading || view.saving || !view.page) return;
  if (!payload.reason) {
    reconciliationFeedback("error", "请填写核对说明。");
    return;
  }
  const signature = JSON.stringify(payload);
  if (attempt.signature !== signature) {
    attempt.signature = signature;
    attempt.key = crypto.randomUUID();
  }
  const active = () => currentReconciliation(view) && view.saving;
  const summaryRequest = state.reconciliationsRequest;
  const batch = path === "/api/reconciliations/batch";
  let result, failure, analysisGeneration;
  view.saving = true;
  reconciliationFeedback("error");
  reconciliationFeedback("saved");
  await run("正在保存核对结果…", async () => {
    invalidate("正在保存核对依据，完成后重新预览");
    analysisGeneration = state.filterGeneration;
    try {
      result = await api(path, {...payload, idempotency_key: attempt.key}, active);
    } catch (error) { failure = error; }
    if (result && active()) {
      invalidateAssociations("核对结果已保存，请重新检查记录归属。");
      if (analysisGeneration === state.filterGeneration) state.syncPreviewPending = false;
    }
  });
  view.saving = false;
  if (!currentReconciliation(view)) return;
  syncReconciliationActions();
  if (failure) {
    if (reconciliationStale.has(failure.code)) await reloadReconciliations(view, failure.message);
    else reconciliationFeedback("error", failure.code ? failure.message : `${failure.message} 可用相同说明重试。`);
    return;
  }
  if (!result) return;
  reconciliationFeedback("saved", batch ? `已批量确认 ${counts(result.resolved_count)} 项。` : "核对结果已保存。");
  if (result.open_count != null && summaryRequest === state.reconciliationsRequest) {
    $("reconciliation-count").textContent = counts(result.open_count);
  }
  const request = state.reconciliationsRequest + 1;
  void refreshReconciliations().catch(() => {
    if (!state.stopped && request === state.reconciliationsRequest) $("reconciliation-count").textContent = "—";
  });
  if (analysisGeneration === state.filterGeneration) {
    $("filter-status").textContent = "核对结果已保存，正在更新预览…";
    void refreshReconciledUsage(analysisGeneration, result.classification_revision !== state.config.revision);
  }
  resetReconciliationPage(view);
  if (document.activeElement === document.body) $("reconciliation-search").focus({preventScroll: true});
  await loadReconciliationPage(view);
}
const quotaCycles = AhaQuotaCycles.create({
  api, node, table, counts, dateTime, openSourceSettings, syncProgressSize,
  startSync: loadSource, cancelSync,
  appStatus: () => ({
    job: state.sync, syncBusy: state.syncBusy, cancelling: state.syncCancelling,
    stopped: state.stopped, busy: state.busy, revision: state.ledger?.data_revision,
    startAllowed: Boolean(state.ledger) && !state.sourceSave && !state.syncBusy,
  }),
});
document.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => {
  page(button.dataset.page);
  if (button.dataset.page === "projects") void run("正在读取项目费用与归属…", refreshAssociations);
}));
document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => $(button.dataset.close).close()));
for (const id of ["project-select", "availability-mode"]) $(id).addEventListener("change", async () => {
  // Let the segmented control finish moving focus before run locks inputs.
  await Promise.resolve();
  if (state.stopped) return;
  if (!state.ledger || state.busy) invalidate();
  else await run("正在更新预览…", analyze);
});
function bindPopoverDismissal(details) {
  const close = (restoreFocus = false) => {
    details.open = false;
    if (!restoreFocus) return;
    const trigger = details.querySelector("summary");
    trigger?.focus({preventScroll: true});
    return trigger;
  };
  details.addEventListener("focusout", (event) => {
    if (details.open && !details.contains(event.relatedTarget)) close();
  });
  details.addEventListener("keydown", (event) => {
    if (!details.open || event.key !== "Escape") return;
    event.preventDefault();
    close(true);
  });
  document.body.addEventListener("click", (event) => {
    if (details.open && !details.contains(event.target)) close();
  });
  return close;
}
const ledgerSettings = $("ledger-settings");
const closeLedgerSettings = bindPopoverDismissal(ledgerSettings);
bindPopoverDismissal($("sync-details"));
$("source-options").addEventListener("click", () => { void openSourceSettings(closeLedgerSettings(true)); });
$("backup-options").addEventListener("click", () => {
  closeLedgerSettings(true);
  void openBackupDialog();
});
$("create-full-backup").addEventListener("click", () => { void createFullBackup(); });
$("restore-form").addEventListener("submit", (event) => { event.preventDefault(); void restoreFullBackup(); });
$("cancel-backup").addEventListener("click", () => { void cancelBackupOperation(); });
$("clear-unfinished-uploads").addEventListener("click", () => run("正在清理未完成上传…", clearUnfinishedUploads));
$("source-dialog").addEventListener("close", () => {
  if ($("source-dialog").open) return;
  AhaForms.closeAll();
  const trigger = state.sourceSettings?.trigger;
  state.sourceSettings = null;
  syncSourceSettings();
  if (state.stopped) return;
  if (trigger?.isConnected && !trigger.disabled) trigger.focus({preventScroll: true});
  else ledgerSettings.querySelector("summary")?.focus({preventScroll: true});
});
for (const kind of Object.keys(sourceNames)) {
  $(`${kind}-source-all-history`).addEventListener("click", () => {
    $(`${kind}-source-since`).value = "";
    sourceSettingsFeedback();
  });
  $(`${kind}-source-form`).addEventListener("submit", (event) => {
    event.preventDefault(); void saveSourceSettings(kind);
  });
}
$("wsl-distribution").addEventListener("change", () => {
  const wsl = currentSource("wsl");
  const bound = wsl?.distribution === $("wsl-distribution").value ? wsl : null;
  $("wsl-source-root").value = bound?.root || "";
  $("wsl-source-since").value = bound ? bound.since || "" : state.sourceSettings?.historyDefaultSince || "";
  sourceSettingsFeedback();
  syncSourceSettings();
});
$("view-all-history").addEventListener("click", () => run("正在查询全部历史…", viewAllHistory));
$("load-default").addEventListener("click", () => { void loadSource(); });
$("cancel-sync").addEventListener("click", () => { void cancelSync(); });
$("review-data").addEventListener("click", () => { void openReconciliations(closeLedgerSettings(true)); });
$("reconciliation-dialog").addEventListener("cancel", (event) => {
  const view = state.reconciliationView;
  if (!currentReconciliation(view)) return;
  if (view.saving) event.preventDefault();
  else if (view.preview) {
    event.preventDefault();
    clearReconciliationPreview(view);
    syncReconciliationActions();
    $("reconciliation-preview").focus({preventScroll: true});
  }
});
$("reconciliation-dialog").addEventListener("close", () => {
  if ($("reconciliation-dialog").open) return;
  const trigger = state.reconciliationView?.trigger;
  state.reconciliationView = null;
  const list = $("reconciliation-list");
  AhaForms.destroy(list);
  list.replaceChildren();
  $("reconciliation-batch-form").hidden = true;
  $("reconciliation-batch-reason").value = "";
  if (!state.stopped) {
    const focus = trigger?.isConnected && !trigger.disabled && trigger.getClientRects().length
      ? trigger : $("main");
    focus.focus({preventScroll: true});
  }
});
for (const id of Object.values(reconciliationFilters)) {
  $(id).addEventListener("change", () => {
    const view = state.reconciliationView;
    if (!currentReconciliation(view) || view.saving) return;
    view.dirty = true;
    reconciliationFeedback("error");
    resetReconciliationPage(view);
  });
}
$("reconciliation-filter-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const view = state.reconciliationView;
  if (!currentReconciliation(view) || view.saving || state.busy) return;
  const filters = readReconciliationFilters();
  if (filters.start_date && filters.end_date && filters.start_date > filters.end_date) {
    reconciliationFeedback("error", "结束日期应在起始日期当天或之后。");
    $("reconciliation-end").focus();
    return;
  }
  view.filters = filters;
  view.dirty = false;
  resetReconciliationPage(view);
  void loadReconciliationPage(view);
});
for (const [id, other, offset] of [["reconciliation-prev", "reconciliation-next", -1], ["reconciliation-next", "reconciliation-prev", 1]]) {
  const control = $(id);
  control.addEventListener("click", async () => {
    const view = state.reconciliationView;
    if (!currentReconciliation(view) || control.disabled) return;
    const restore = document.activeElement === control;
    const request = view.pageRequest + 1;
    await loadReconciliationPage(view, view.pageIndex + offset);
    if (restore && currentReconciliation(view) && request === view.pageRequest && document.activeElement === document.body) {
      const fallback = $(other).disabled ? $("reconciliation-search") : $(other);
      (control.disabled ? fallback : control).focus({preventScroll: true});
    }
  });
}
$("reconciliation-select-page").addEventListener("change", () => {
  const view = state.reconciliationView;
  const control = $("reconciliation-select-page");
  if (currentReconciliation(view) && !control.disabled) {
    setReconciliationSelection(view, view.controls.filter(({check}) => check).map(({row}) => row.id), control.checked);
  }
});
$("reconciliation-select-all").addEventListener("click", () => {
  const view = state.reconciliationView;
  if (!currentReconciliation(view) || $("reconciliation-select-all").disabled) return;
  clearReconciliationSelection(view);
  view.allFiltered = true;
  reconciliationFeedback("error");
  syncReconciliationActions();
  $("reconciliation-preview").focus({preventScroll: true});
});
$("reconciliation-clear-selection").addEventListener("click", () => {
  const view = state.reconciliationView;
  if (!currentReconciliation(view) || $("reconciliation-clear-selection").disabled) return;
  clearReconciliationSelection(view);
  reconciliationFeedback("error");
  syncReconciliationActions();
  $("reconciliation-select-all").focus({preventScroll: true});
});
$("reconciliation-preview").addEventListener("click", () => { void previewReconciliationBatch(state.reconciliationView); });
$("reconciliation-batch-cancel").addEventListener("click", () => {
  const view = state.reconciliationView;
  if (!currentReconciliation(view) || view.saving) return;
  clearReconciliationPreview(view);
  reconciliationFeedback("error");
  syncReconciliationActions();
  $("reconciliation-preview").focus({preventScroll: true});
});
$("reconciliation-batch-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const view = state.reconciliationView;
  const preview = view?.preview;
  if (preview) void commitReconciliation(view, "/api/reconciliations/batch",
    {...preview.selection, preview_hash: preview.hash, reason: $("reconciliation-batch-reason").value.trim()}, preview.attempt);
});
for (const id of ["analyze", "refresh-availability"]) $(id).addEventListener("click", () => run("正在更新预览…", analyze));
$("new-project").addEventListener("click", () => openProject());
$("refresh-directories").addEventListener("click", () => { void refreshProjectDirectories(); });
for (const [action, label, fallback] of [
  ["hide", "正在隐藏目录…", "directory-panel-toggle"],
  ["restore", "正在恢复目录…", "hidden-directory-toggle"],
]) {
  const trigger = $(`${action}-directories`);
  trigger.addEventListener("click", () => {
    void run(label, () => changeDirectoryVisibility(action)).then(() => {
      if (state.activePage === "projects" && !state.stopped && document.activeElement === document.body
          && trigger.getClientRects().length) {
        (trigger.disabled ? $(fallback) : trigger).focus({preventScroll: true});
      }
    });
  });
}
$("project-form").addEventListener("submit", (event) => { event.preventDefault(); if (!$("project-editor").hidden) void run("正在检查目录关联影响…", saveProject); });
for (const id of ["edit-project-name", "edit-project-description", "edit-project-directories", "project-candidates"]) $(id).addEventListener("input", () => expireProjectBinding());
$("project-candidates").addEventListener("change", () => expireProjectBinding());
$("back-project-editor").addEventListener("click", () => { expireProjectBinding(); $("preview-project-binding").focus({preventScroll: true}); });
$("apply-project-binding").addEventListener("click", () => { void run("正在保存目录关联…", applyProjectBinding); });
$("project-dialog").addEventListener("close", () => {
  const trigger = state.projectEditor?.trigger;
  state.projectEditor = null; state.projectGeneration += 1; syncProjectActions();
  if (trigger?.isConnected && !trigger.disabled) trigger.focus({preventScroll: true});
});
$("usage-legacy-tools").addEventListener("toggle", () => {
  state.selected.clear();
  if (state.tab === "details" && state.rows.length) renderRowTable();
  renderSelection();
});
$("refresh-associations").addEventListener("click", () => run("正在读取项目费用与归属…", refreshAssociations));
$("association-filter-form").addEventListener("submit", (event) => { event.preventDefault(); void run("正在查询消费记录…", refreshAssociations); });
for (const id of ["project", "reason", "directory", "session", "start", "end"]) $("association-filter-" + id).addEventListener("change", () => {
  clearAssociationSelection();
  state.associationRows = []; state.associationPage = 1; state.associationCursor = null; state.associationNextCursor = null;
  renderAssociationRecords();
  $("association-status").textContent = "筛选已更改，请查询记录。全选和预览将使用新的筛选条件。";
});
for (const id of ["association-target-project", "association-bind-sessions"]) $(id).addEventListener("change", () => clearAssociationPreview());
$("association-all-filtered").addEventListener("change", () => {
  state.associationAllFiltered = $("association-all-filtered").checked;
  state.associationSelected.clear(); clearAssociationPreview(); renderAssociationRecords();
});
$("clear-association-selection").addEventListener("click", () => { clearAssociationSelection(); renderAssociationRecords(); });
$("preview-assignment").addEventListener("click", () => run("正在预览项目分配…", () => previewAssociations("assign")));
$("preview-reclassification").addEventListener("click", () => run("正在核对历史归属影响…", () => previewAssociations("reclassify")));
$("recover-associations").addEventListener("click", () => run("正在检查历史依据…", () => previewAssociations("recover")));
$("association-dialog").addEventListener("close", () => clearAssociationPreview(false));
$("association-apply-form").addEventListener("submit", (event) => { event.preventDefault(); void run("正在保存项目归属…", applyAssociations); });
$("association-prev-page").addEventListener("click", () => run("正在读取上一页…", async () => {
  if (state.associationPage <= 1) return;
  state.associationPage -= 1; state.associationCursor = state.associationCursors[state.associationPage - 1] || null;
  await refreshAssociationRecords();
}));
$("association-next-page").addEventListener("click", () => run("正在读取下一页…", async () => {
  if (!state.associationNextCursor) return;
  state.associationCursor = state.associationNextCursor;
  state.associationCursors[state.associationPage] = state.associationCursor; state.associationPage += 1;
  await refreshAssociationRecords();
}));
$("manage-unassigned").addEventListener("click", () => run("正在查询待归属记录…", async () => {
  $("association-filter-project").value = "unassigned"; $("association-filter-reason").value = "all";
  $("association-filter-directory").value = ""; $("association-filter-session").value = "";
  $("association-filter-start").value = state.analysis?.start_date || "";
  $("association-filter-end").value = state.analysis?.end_date || "";
  AhaForms.sync(); page("projects"); $("association-advanced").open = true; await refreshAssociations();
  $("association-heading").focus?.({preventScroll: true});
  $("association-panel").scrollIntoView?.({behavior: "smooth", block: "start"});
}));

async function selectPreviewTab(name, day = "") {
  state.tab = name; state.page = 1; state.cursor = null; state.nextCursor = null; state.cursors = [null]; state.selected.clear();
  state.dailyDate = name === "daily" ? day : "";
  renderDailySelection();
  document.querySelectorAll("[data-tab]").forEach((tab) => {
    const selected = tab.dataset.tab === name;
    tab.classList.toggle("active", selected); tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
  });
  await renderPreview();
}
const previewTabs = [...document.querySelectorAll("[data-tab]")];
previewTabs.forEach((button, index) => {
  button.tabIndex = button.dataset.tab === state.tab ? 0 : -1;
  button.addEventListener("click", () => run("正在切换预览…", () => selectPreviewTab(button.dataset.tab)));
  button.addEventListener("keydown", async (event) => {
    const move = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: previewTabs.length - 1}[event.key];
    if (move === undefined || state.busy || state.stopped) return;
    event.preventDefault();
    const next = previewTabs[(move + previewTabs.length) % previewTabs.length];
    await run("正在切换预览…", () => selectPreviewTab(next.dataset.tab));
    next.focus();
  });
});
$("trend-retry").addEventListener("click", () => { void loadTrend(); });
$("clear-daily-selection").addEventListener("click", async () => {
  if (state.busy || !state.dailyDate) return;
  await run("正在读取整段用量…", () => selectPreviewTab("daily"));
  document.querySelector('[data-tab="daily"]')?.focus({preventScroll: true});
});
$("view-details").addEventListener("click", () => run("正在加载明细…", async () => {
  if (!state.analysis) throw new Error("请先更新预览。");
  await selectPreviewTab("details");
  $("usage-preview").scrollIntoView({behavior: "smooth", block: "start"});
}));
$("prev-page").addEventListener("click", () => run("正在翻页…", async () => { state.page -= 1; state.cursor = state.cursors[state.page - 1] || null; await renderPreview(); }));
$("next-page").addEventListener("click", () => run("正在翻页…", async () => { if (!state.nextCursor) return; state.cursor = state.nextCursor; state.cursors[state.page] = state.cursor; state.page += 1; await renderPreview(); }));
$("clear-selection").addEventListener("click", () => { state.selected.clear(); renderRowTable(); renderSelection(); });
$("session-scope").addEventListener("change", renderAssignmentMode);
$("assignment-project").addEventListener("change", renderAssignmentMode);
$("assign").addEventListener("click", () => run("正在分配项目…", applyAssignment));
$("open-claim").addEventListener("click", openClaimDialog);
$("claim-refresh-preview").addEventListener("click", () => { void refreshClaimPreview(); });
$("claim-dialog").addEventListener("cancel", (event) => {
  if (state.busy) event.preventDefault();
});
$("claim-dialog").addEventListener("close", () => {
  if ($("claim-dialog").open) return;
  state.claimAnalysis = null;
  syncClaimActions();
  if (state.stopped || state.activePage !== "usage") return;
  const focused = document.activeElement;
  const trigger = $("open-claim");
  if (focused === document.body || focused === $("claim-dialog") || (focused === trigger && trigger.disabled)) {
    (trigger.disabled ? $("main") : trigger).focus({preventScroll: true});
  }
});
$("claim-form").addEventListener("submit", (event) => { event.preventDefault(); submitClaim(); });
for (const id of ["claim-amount", "claim-note"]) $(id).addEventListener("input", () => {
  $(id).removeAttribute("aria-invalid");
});
$("confirm-batch").addEventListener("click", () => run("正在更新预览…", async () => {
  const batchId = state.pendingBatch?.batchId;
  $("overlap-dialog").close(); state.pendingBatch = null;
  if (batchId) { await showBatch(batchId); notify("请重新打开当前报销记录进行修改。", "info"); }
  else await analyze();
}));
$("refresh-batches").addEventListener("click", () => run("正在刷新报销记录…", refreshBatches));
$("revision-basis").addEventListener("change", () => run("正在重新选择用量…", prepareRevisionPreview));
$("revision-analyze").addEventListener("click", () => run("正在更新用量…", prepareRevisionPreview));
$("revision-project").addEventListener("change", () => {
  invalidateRevision("条件已更改，请点击“更新用量”。");
  syncActions();
});
$("revision-dialog").addEventListener("close", () => { state.revision = null; syncActions(); });
$("revision-form").addEventListener("submit", (event) => {
  event.preventDefault(); run("正在保存修改…", () => {
    if (!state.revision) throw new Error("请重新打开报销记录。");
    const payload = {base_version: state.revision.version, expected_generation: state.revision.generation, claim: claim("revision")};
    if ($("revision-basis").value === "current") {
      if (!state.revision.analysis) throw new Error("请重新选择用量并确认预览。");
      payload.analysis_id = state.revision.analysis.analysis_id;
    }
    return prepareBatch(payload, state.revision.batchId);
  });
});
$("lifecycle-form").addEventListener("submit", (event) => { event.preventDefault(); run("正在更新报销记录…", saveLifecycle); });
const shutdown = () => run("正在退出…", async () => {
  await api("/api/shutdown", {});
  state.stopped = true;
  document.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
  state.ledger = null; invalidate("程序正在退出");
  notify("正在退出程序，已保存资料会保留，可以关闭此页面。", "info");
});
$("shutdown").addEventListener("click", () => { closeLedgerSettings(true); void shutdown(); });
$("shutdown-compact").addEventListener("click", shutdown);
AhaForms.mount();
run("正在加载…", initialize);
