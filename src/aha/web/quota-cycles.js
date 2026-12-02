"use strict";

window.AhaQuotaCycles = (() => {
  const kinds = {all: "全部类型", natural: "自然到期", card: "重置卡", direct: "OpenAI 直接重置", unknown: "原因待确认"};
  const stages = {active: "进行中", ended: "已结束", early: "提前结束", awaiting: "等待新快照"};
  const basisLabels = {snapshot: "快照配对", time: "时间范围", pending: "待核对"};
  const sourceNames = {windows: "Windows", wsl: "WSL"};
  const quotaStates = {
    ready: "尚未读取", running: "读取中", completed: "读取完成", partial: "部分覆盖",
    failed: "读取失败", unavailable: "来源不可用", cancelled: "已停止",
  };
  const percentFormat = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2});
  const axisFormat = new Intl.NumberFormat("zh-CN", {notation: "compact", maximumFractionDigits: 1});
  const axisDateFormat = new Intl.DateTimeFormat("zh-CN", {timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit"});
  const hourMs = 60 * 60 * 1000;
  const quotaGapMs = 4 * hourMs;
  const dayMs = 24 * hourMs;
  const beijingOffsetMs = 8 * hourMs;
  const catalogSize = 12;
  const comparisonSize = 24;
  const pageSize = 50;

  function percent(value) {
    return typeof value === "number" && Number.isFinite(value) ? percentFormat.format(value) + "%" : "—";
  }
  function instant(value) {
    return value ? Date.parse(value) : NaN;
  }
  function hasQuotaGap(earlier, later) {
    const elapsed = later.time - earlier.time;
    if (elapsed !== quotaGapMs) return elapsed > quotaGapMs;
    // Date.parse truncates the sub-millisecond part carried by the quota API.
    const microseconds = (point) => point.stamp.match(/\.\d{3}(\d{3})/)?.[1] || "000";
    return microseconds(later) > microseconds(earlier);
  }
  function elapsed(seconds) {
    if (seconds == null) return "—";
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (days) return days + " 天 " + hours + " 小时";
    if (hours) return hours + " 小时 " + minutes + " 分钟";
    return minutes ? minutes + " 分钟" : seconds + " 秒";
  }

  function create({api, node, table, counts, dateTime, appStatus, startSync, cancelSync, openSourceSettings, syncProgressSize}) {
    const $ = (id) => document.getElementById("quota-" + id);
    const selectValue = (id) => $(id).value || "all";
    const formattedCount = (value) => value == null ? "—" : counts(BigInt(value));
    const pathFor = (id) => "/api/quota-cycles/" + encodeURIComponent(id);
    const getPath = (path, fields) => {
      const params = new URLSearchParams(Object.entries(fields).filter(([, value]) => value != null));
      return params.size ? path + "?" + params : path;
    };
    const catalogPath = (kind, size, cursor) => getPath("/api/quota-cycles", {kind, cursor, size, summary: 0});
    const state = {
      active: false, catalogRequest: 0, overviewRequest: 0, rowsRequest: 0,
      catalogPending: false, overviewPending: false, rowsPending: false, morePending: false,
      cycles: [], pinnedCycle: null, nextCycle: null, currentCycle: null, scope: null,
      catalogSnapshot: null, comparison: null, overview: null, page: null, ranking: null,
      detailView: "matched", metric: "quota", retryRead: null, retryRows: null,
      evidence: null, sourceDraft: null, syncPublication: "",
    };
    const openers = new Map();
    const active = () => state.active && !appStatus().stopped;
    const chosen = () => $("cycle").value;
    const localFilters = () => ({project_id: selectValue("project"), model: selectValue("model")});
    const availableCycles = () => state.pinnedCycle ? [...state.cycles, state.pinnedCycle] : state.cycles;
    const selectedCycle = () => state.overview?.cycle || availableCycles().find(({id}) => id === chosen());
    const text = (id, value) => { $(id).textContent = value; };
    const comparisonFailure = () => state.comparison?.failure || state.comparison?.pageFailure;

    function message(id, value = "") {
      text(id, value);
      $(id).hidden = !value;
    }
    function button(label, className, onClick) {
      const result = node("button", className, label);
      result.type = "button";
      result.addEventListener("click", onClick);
      return result;
    }
    function options(id, items, value) {
      const select = $(id);
      select.replaceChildren(...items.map(([key, label]) => {
        const option = node("option", "", label);
        option.value = key;
        return option;
      }));
      select.value = items.some(([key]) => key === value) ? value : items[0]?.[0] || "";
      AhaForms.sync(select);
    }
    function focus(element, fallback = $("heading")) {
      const target = element?.isConnected && !element.disabled && element.getClientRects().length ? element : fallback;
      target.focus({preventScroll: true});
    }
    function focusSelect(id) {
      const select = $(id);
      focus(select.parentElement?.querySelector(".form-select-trigger") || select);
    }
    const compactTime = (value, seconds = false) => dateTime(value, seconds, true);

    function boundary(range, compact = false) {
      if (!range?.latest && !range?.earliest) return "时间未确定";
      const format = compact ? compactTime : dateTime;
      if (range.earliest && range.earliest === range.latest) return format(range.earliest, !compact);
      if (compact) return format(range.latest || range.earliest) + " 附近";
      if (!range.earliest) return format(range.latest, true) + " 前已开始";
      if (!range.latest) return format(range.earliest, true) + " 后结束";
      const first = format(range.earliest, true);
      const last = format(range.latest, true);
      if (first === last) return first + "（同秒内）";
      const sameDay = range.earliest.slice(0, 10) === range.latest.slice(0, 10);
      return first + " 至 " + (sameDay ? last.slice(last.lastIndexOf(" ") + 1) : last);
    }
    function cycleLabel(cycle) {
      const startYear = (cycle.start?.earliest || cycle.start?.latest || "").slice(0, 4);
      const endYear = (cycle.end?.latest || cycle.end?.earliest || "").slice(0, 4);
      const beginning = (startYear ? startYear + " 年 " : "") + boundary(cycle.start, true);
      const end = cycle.end ? (endYear && endYear !== startYear ? endYear + " 年 " : "") + boundary(cycle.end, true)
        : cycle.status === "awaiting" ? "待确认结束" : "至今";
      return beginning + " — " + end;
    }
    function readFailure(error, retry) {
      state.retryRead = retry;
      text("error-message", error?.message || "");
      $("read-error").hidden = !error;
    }
    function setLoading() {
      $("loading").hidden = !state.catalogPending || state.scope !== null;
      $("catalog").setAttribute("aria-busy", String(state.catalogPending));
      $("view").setAttribute("aria-busy", String(state.overviewPending));
    }
    function updateControls() {
      if (!state.active) return;
      const app = appStatus();
      const busy = app.stopped || app.busy;
      const selected = state.cycles.findIndex(({id}) => id === chosen());
      const hasScope = state.scope !== null;
      const canPage = !busy && !state.catalogPending && !state.morePending;
      $("open-scope").disabled = busy || !hasScope || app.syncBusy;
      $("open-scope").textContent = state.scope?.required ? "确认额度来源" : "额度来源";
      $("open-compare").disabled = !canPage || !state.cycles.length;
      const focused = document.activeElement;
      $("sync").hidden = app.syncBusy && Boolean(app.job?.id);
      $("sync").disabled = busy || !app.startAllowed || !hasScope || state.scope.required;
      $("sync").textContent = app.syncBusy ? "正在同步…" : "同步资料";
      const canCancel = app.syncBusy && app.job?.status === "running" && Boolean(app.job?.id);
      $("cancel-sync").hidden = !canCancel;
      $("cancel-sync").disabled = !canCancel || app.cancelling;
      $("cancel-sync").textContent = app.cancelling ? "正在停止…" : "停止同步";
      if ((focused === $("sync") || focused === $("cancel-sync")) && focused.hidden) {
        focus(canCancel ? $("cancel-sync") : $("sync"));
      }
      $("kind").disabled = busy || !hasScope;
      $("cycle").disabled = !canPage || !state.cycles.length;
      $("older").disabled = !canPage || selected < 0 || (selected === state.cycles.length - 1 && !state.nextCycle);
      $("newer").disabled = !canPage || selected <= 0;
      $("current").disabled = !canPage || !state.currentCycle
        || (chosen() === state.currentCycle && selectValue("kind") === "all");
      $("open-evidence").disabled = busy || !state.overview;
      $("prev-page").disabled = busy || state.rowsPending || !state.page?.prev_cursor;
      $("next-page").disabled = busy || state.rowsPending || !state.page?.next_cursor;
      $("compare-more").disabled = !canPage;
      AhaForms.sync($("catalog"));
      updateComparisonStatus();
      updateScopeControls();
      updateEvidenceControls();
    }

    function renderSourceStatus() {
      const app = appStatus();
      const scope = state.scope;
      $("binding-note").hidden = !scope?.required;
      text("binding-text", scope?.sources?.length
        ? "确认同一 Codex 账号的来源后，可以读取周额度快照。"
        : "请先在数据来源中配置至少一个 Codex 来源。");
      const configured = (scope?.sources || []).filter((source) => source.selected);
      $("source-status").hidden = !configured.length;
      if (!configured.length) return;
      const entries = configured.map((source) => {
        const live = app.job?.sources?.find(({quota}) => quota?.source_id === source.id
          && (quota.since ?? null) === (source.since ?? null))?.quota;
        const quota = live || source.quota;
        return {source, quota};
      });
      const issue = entries.some(({quota}) => ["partial", "unavailable", "failed"].includes(quota?.status));
      text("source-title", app.syncBusy ? "正在同步资料与额度"
        : issue ? "周额度部分覆盖 · 查看来源" : "周额度采集状态");
      $("source-cards").replaceChildren(...entries.map(({source, quota}) => {
        const card = node("article", "source-endpoint");
        const header = node("div", "source-title");
        const phase = quota?.progress?.phase;
        const phaseCopy = quota?.status === "running" && phase === "inventory" ? "清点中" : quotaStates[quota?.status];
        const status = app.syncBusy && (!quota || quota.status === "ready") ? "等待读取" : phaseCopy || "尚未读取";
        header.append(node("strong", "", source.label || sourceNames[source.kind]), node("span", "tag", status));
        card.append(header);
        if (quota?.status === "running" && quota.progress) {
          const {total_bytes: total, read_bytes: read, batch} = quota.progress;
          const progress = node("progress");
          progress.setAttribute("aria-label", (source.label || sourceNames[source.kind]) + " 额度读取进度");
          if (Number.isSafeInteger(total) && total > 0 && Number.isSafeInteger(read)) {
            progress.max = total;
            progress.value = Math.min(read, total);
            card.append(progress, node("p", "", "第 " + formattedCount(batch) + " 批 · " + syncProgressSize(read, total)));
          } else {
            card.append(progress);
          }
        }
        const from = quota?.coverage_from ?? source.quota?.coverage_from;
        const through = quota?.coverage_through ?? source.quota?.coverage_through;
        if (from && through) card.append(node("p", "", "已观察 " + compactTime(from) + " 至 " + compactTime(through)));
        if (quota?.message) card.append(node("p", ["failed", "unavailable"].includes(quota.status)
          ? "source-endpoint-error" : "", quota.message));
        return card;
      }));
    }
    function syncChanged() {
      if (!active()) return;
      renderSourceStatus();
      const {job, revision} = appStatus();
      const sources = job?.sources || [];
      const quotaRevision = Math.max(-1, ...sources.map(({quota}) => quota?.quota_revision ?? -1));
      const ledgerRevision = Math.max(revision ?? -1, ...sources.map(({result}) => result?.data_revision ?? -1));
      const terminal = job && job.status !== "running" ? job.status : "";
      const publication = JSON.stringify([job?.id ?? "", terminal, ledgerRevision, quotaRevision]);
      const changed = state.syncPublication !== publication;
      state.syncPublication = publication;
      if (changed && job && (terminal || quotaRevision >= 0 || sources.some(({result}) => Number.isSafeInteger(result?.data_revision)))) {
        void loadCatalog();
      }
    }

    function renderEmpty() {
      $("empty").hidden = state.catalogPending || Boolean(state.cycles.length);
      if ($("empty").hidden) return;
      if (state.scope?.required) {
        text("empty-title", "等待确认额度来源");
        text("empty-copy", "选择账号来源后，同步读取现有日志中的周额度快照。");
      } else if (selectValue("kind") !== "all") {
        text("empty-title", "没有符合筛选的周期");
        text("empty-copy", "可切换开启方式，或回到当前周期。");
      } else {
        text("empty-title", "暂无可核实的周额度周期");
        text("empty-copy", "同步后仍无结果时，可查看额度来源的覆盖范围。");
      }
    }
    function renderCatalog(wanted = chosen()) {
      $("catalog").hidden = state.scope === null;
      const cycles = availableCycles();
      options("cycle", cycles.length
        ? cycles.map((cycle) => [cycle.id, cycleLabel(cycle) + " · " + kinds[cycle.kind]])
        : [["", state.catalogPending ? "正在读取周期…" : "无可选周期"]], wanted);
      $("view").hidden = !chosen();
      renderEmpty();
      renderSourceStatus();
      if ($("compare-dialog").open) renderComparison();
      setLoading();
      updateControls();
    }

    function resetDetails() {
      state.rowsRequest += 1;
      state.rowsPending = false;
      state.page = null;
      state.retryRows = null;
      $("rows").replaceChildren();
      $("rows").setAttribute("aria-busy", "false");
      $("details-error").hidden = true;
      $("pagination").hidden = true;
      text("details-feedback", "");
    }
    function resetOverview(resetFilters) {
      state.overviewRequest += 1;
      state.overviewPending = false;
      state.overview = null;
      resetDetails();
      if (resetFilters) {
        state.ranking = null;
        options("project", [["all", "全部项目"]], "all");
        options("model", [["all", "全部模型"]], "all");
        state.detailView = "matched";
      }
    }
    async function loadCatalog(reset = false) {
      if (!active()) return;
      const kind = selectValue("kind");
      const request = ++state.catalogRequest;
      const isCurrent = () => active() && request === state.catalogRequest && kind === selectValue("kind");
      state.catalogPending = true;
      state.morePending = false;
      if (state.comparison) state.comparison = comparisonState(state.comparison.canRefresh);
      if (reset) {
        resetOverview(true);
        state.cycles = [];
        state.pinnedCycle = null;
        state.nextCycle = null;
        state.catalogSnapshot = null;
        renderCatalog();
      }
      readFailure(null);
      setLoading();
      updateControls();
      try {
        const result = await api(catalogPath(kind, catalogSize), undefined, isCurrent);
        if (!isCurrent()) return;
        const before = chosen();
        const prior = selectedCycle();
        state.scope = result.scope;
        state.currentCycle = result.current_cycle_id;
        state.nextCycle = result.next_cursor;
        state.cycles = result.cycles;
        const snapshot = state.catalogSnapshot;
        if (!snapshot || snapshot.kind !== kind || snapshot.asOf !== result.as_of || snapshot.revision !== result.revision) {
          state.catalogSnapshot = {kind, asOf: result.as_of, revision: result.revision, totals: new Map()};
        }
        // Keep a previously selected deep cycle visible while its list page is unloaded.
        state.pinnedCycle = before && prior && state.nextCycle && (kind === "all" || prior.kind === kind)
          && !state.cycles.some(({id}) => id === before) ? prior : null;
        const wanted = before || (kind === "all" && state.currentCycle);
        if (wanted !== before) resetOverview(true);
        state.catalogPending = false;
        renderCatalog(wanted);
        if (chosen() !== before) resetOverview(true);
        if (chosen()) void loadOverview(chosen() === before);
        void loadComparison();
      } catch (error) {
        if (!isCurrent()) return;
        const retry = () => loadCatalog(reset);
        readFailure(error, retry);
        if (state.comparison) state.comparison.failure = {error, retry};
      } finally {
        if (isCurrent()) {
          state.catalogPending = false;
          setLoading();
          renderEmpty();
          updateControls();
        }
      }
    }

    async function loadMore(selectNext = false) {
      if (!active() || state.morePending || state.catalogPending || !state.nextCycle) return;
      const kind = selectValue("kind");
      const request = state.catalogRequest;
      const cursor = state.nextCycle;
      const isCurrent = () => active() && request === state.catalogRequest && selectValue("kind") === kind;
      state.morePending = true;
      if (state.comparison) state.comparison.pageFailure = null;
      updateControls();
      try {
        const result = await api(catalogPath(kind, catalogSize, cursor), undefined, isCurrent);
        if (!isCurrent()) return;
        const ids = new Set(state.cycles.map(({id}) => id));
        const fresh = result.cycles.filter(({id}) => !ids.has(id));
        state.cycles = [...state.cycles, ...fresh];
        state.nextCycle = result.next_cursor;
        if (state.pinnedCycle && fresh.some(({id}) => id === state.pinnedCycle.id)) {
          state.pinnedCycle = null;
        }
        renderCatalog();
        if (selectNext && fresh.length) chooseCycle(fresh[0].id);
        void loadComparison();
      } catch (error) {
        if (!isCurrent()) return;
        if ($("compare-dialog").open && state.comparison) {
          state.comparison.pageFailure = {error, retry: () => loadMore(selectNext)};
        } else {
          readFailure(error, () => loadCatalog());
        }
        if (error.code === "stale_quota_query" || error.code === "invalid_cursor") void loadCatalog();
      } finally {
        if (isCurrent()) {
          state.morePending = false;
          updateControls();
        }
      }
    }
    function chooseCycle(id = chosen(), restoreFocus = false) {
      if (!active() || !availableCycles().some((cycle) => cycle.id === id)) return;
      $("cycle").value = id;
      resetOverview(true);
      AhaForms.sync($("cycle"));
      updateControls();
      readFailure(null);
      void loadOverview();
      if (restoreFocus) focusSelect("cycle");
    }

    function renderPeriod(cycle) {
      const used = cycle?.quota?.used_percent;
      const hasQuota = Number.isFinite(used);
      const remaining = hasQuota ? 100 - used : null;
      text("balance", percent(remaining));
      $("meter").hidden = !hasQuota;
      if (hasQuota) $("meter").value = remaining;
      text("used", hasQuota ? "已用 " + percent(used) : "等待额度快照");
      text("observed", cycle?.quota?.observed_at ? compactTime(cycle.quota.observed_at, true) + " 采样" : "");
      text("remaining-title", cycle?.end ? "周期结束前剩余" : "周额度剩余");
      const kind = $("kind-badge");
      kind.textContent = kinds[cycle?.kind] || "";
      kind.dataset.kind = cycle?.kind || "";
      kind.hidden = !cycle;
      const status = $("cycle-status");
      status.textContent = stages[cycle?.status] || "";
      status.dataset.status = cycle?.status || "";
      text("period-start", cycle ? boundary(cycle.start) : "—");
      text("end-label", cycle?.end ? "实际结束" : "统计截至");
      text("period-end", cycle ? cycle.end ? boundary(cycle.end) : dateTime(state.overview?.as_of || cycle.as_of, true) : "—");
      text("scheduled-label", cycle?.end ? "原预计重置" : "下次预计重置");
      text("scheduled", cycle?.scheduled_at ? dateTime(cycle.scheduled_at, true) : "—");
      const start = instant(cycle?.start?.earliest);
      const end = instant(cycle?.end?.latest || state.overview?.as_of);
      const scheduled = instant(cycle?.scheduled_at);
      const timed = cycle?.start?.earliest === cycle?.start?.latest
        && (!cycle?.end || cycle.end.earliest === cycle.end.latest) && start < scheduled && end >= start;
      $("period-rail").hidden = !timed;
      if (timed) $("period-rail").style.setProperty("--quota-elapsed", Math.min(100, 100 * (end - start) / (scheduled - start)) + "%");
      const reason = cycle?.kind_basis === "user" ? "开启原因已由用户补记"
        : cycle?.kind_basis === "inferred" ? "按期推断" : "";
      const coverage = cycle?.coverage === "partial" ? "观测范围不完整，统计以可核实记录为准" : "";
      text("coverage", [reason, coverage].filter(Boolean).join(" · "));
    }

    function renderRanking(data) {
      const target = $("project-ranking");
      const selected = selectValue("project");
      const model = selectValue("model");
      text("project-scope", model === "all" ? "本周期已归属 Token" : model + " 的已归属 Token");
      if (data) state.ranking = {cycle: chosen(), model, rows: data.projects};
      const ranking = state.ranking;
      const rows = ranking?.cycle === chosen() && ranking.model === model ? ranking.rows : [];
      if (!rows.length) {
        target.replaceChildren(node("p", "field-help", state.overviewPending ? "正在读取项目分布…" : "暂无项目用量。"));
        return;
      }
      const total = rows.reduce((sum, project) => sum + BigInt(project.total_tokens), 0n);
      const focused = document.activeElement?.dataset?.quotaProject;
      const buttons = rows.map((project) => {
        const id = project.id || "unassigned";
        const item = button("", "quota-rank-row", () => {
          $("project").value = selectValue("project") === id ? "all" : id;
          changeFilter();
        });
        item.dataset.quotaProject = id;
        item.setAttribute("aria-pressed", String(id === selected));
        const share = total ? Number(BigInt(project.total_tokens) * 10000n / total) / 100 : 0;
        const line = node("span", "quota-rank-line");
        line.append(node("span", "", project.name || "未归属"),
          node("strong", "", formattedCount(project.total_tokens) + " · " + percent(share)));
        const track = node("span", "quota-rank-track");
        track.setAttribute("aria-hidden", "true");
        track.style.setProperty("--share", share + "%");
        track.append(node("span"));
        item.append(line, track);
        return item;
      });
      target.replaceChildren(...buttons);
      if (focused) buttons.find((item) => item.dataset.quotaProject === focused)?.focus({preventScroll: true});
    }

    function renderSummary(summary) {
      const count = state.detailView === "pending" ? summary?.pending_count : summary?.record_count;
      text("matched-count", summary ? formattedCount(summary.record_count) : "");
      text("pending-count", summary ? formattedCount(summary.pending_count) : "");
      text("summary", !summary ? "" : state.detailView === "pending"
        ? "待核对 " + formattedCount(count) + " 条" : formattedCount(count) + " 条 · "
          + formattedCount(summary.request_count) + " 个请求 · " + formattedCount(summary.total_tokens) + " Token");
      $("pending-note").hidden = state.detailView !== "pending";
      for (const item of $("detail-views").querySelectorAll("[data-quota-view]")) {
        const selected = item.dataset.quotaView === state.detailView;
        item.classList.toggle("active", selected);
        item.setAttribute("aria-pressed", String(selected));
      }
    }
    function renderOverview() {
      const data = state.overview;
      renderPeriod(data?.cycle || selectedCycle());
      renderRanking(data);
      renderSummary(data?.summary);
      renderTrend();
      updateControls();
    }
    function changeFilter() {
      AhaForms.sync($("details"));
      void loadOverview();
    }
    async function loadOverview(retain = false, recover = true) {
      const id = chosen();
      if (!active() || !id) return;
      const request = ++state.overviewRequest;
      const filters = localFilters();
      const isCurrent = () => active() && request === state.overviewRequest && chosen() === id
        && selectValue("project") === filters.project_id && selectValue("model") === filters.model;
      if (!retain) {
        state.overview = null;
        resetDetails();
      }
      state.overviewPending = true;
      text("details-feedback", "正在读取周期统计…");
      readFailure(null);
      setLoading();
      if (!retain) renderOverview();
      try {
        const data = await api(getPath(pathFor(id), filters), undefined, isCurrent);
        if (!isCurrent()) return;
        const kind = selectValue("kind");
        if (kind !== "all" && data.cycle.kind !== kind) {
          void loadCatalog(true);
          return;
        }
        state.overview = data;
        options("project", [["all", "全部项目"], ...data.options.projects.map(({id: key, name}) => [key || "unassigned", name || "未归属"])], filters.project_id);
        options("model", [["all", "全部模型"], ...data.options.models.map((key) => [key, key])], filters.model);
        if (!isCurrent()) {
          await loadOverview();
          return;
        }
        renderOverview();
        await loadRows(null, 1, recover);
      } catch (error) {
        if (isCurrent()) {
          if (error.code === "quota_cycle_not_found") {
            void loadCatalog(true);
            return;
          }
          readFailure(error, () => loadOverview());
          text("details-feedback", "");
        }
      } finally {
        if (isCurrent()) {
          state.overviewPending = false;
          setLoading();
          updateControls();
        }
      }
    }

    function sourceDescription(row) {
      return (row.sources || []).map((kind) => sourceNames[kind]).filter(Boolean).join(" · ") || "来源未确定";
    }
    function renderRows() {
      const page = state.page;
      $("pagination").hidden = !page || !(page.rows.length || page.prev_cursor || page.next_cursor);
      if (!page) {
        $("rows").replaceChildren();
        return;
      }
      if (!page.rows.length) {
        const box = node("div", "empty-state");
        box.append(node("h3", "", state.detailView === "pending" ? "暂无待核对的明细" : "当前筛选暂无明细"));
        $("rows").replaceChildren(box);
        return;
      }
      $("rows").replaceChildren(table([
        {title: "发生时间", value: (row) => {
          const item = button(dateTime(row.time, true), "text-button", () => showRecord(row, item));
          item.setAttribute("aria-haspopup", "dialog");
          return item;
        }},
        {title: "项目", value: (row) => row.project_name || "未归属", wrap: true},
        {title: "模型", value: (row) => row.model || "未记录"},
        {title: "来源", value: sourceDescription},
        {title: "Token", value: (row) => formattedCount(row.total_tokens), numeric: true},
        {title: "归属依据", value: (row) => basisLabels[row.basis] || "待核对"},
      ], page.rows, false, false));
      text("page-label", "第 " + counts(page.index) + " 页 · 本页 " + counts(page.rows.length) + " 条");
    }
    async function loadRows(cursor = null, index = 1, recover = true) {
      const data = state.overview;
      if (!active() || !data) return;
      const request = ++state.rowsRequest;
      const view = state.detailView;
      const isCurrent = () => active() && data === state.overview
        && request === state.rowsRequest && chosen() === data.cycle.id && state.detailView === view;
      state.rowsPending = true;
      state.retryRows = null;
      $("details-error").hidden = true;
      $("rows").setAttribute("aria-busy", "true");
      text("details-feedback", "正在读取明细…");
      updateControls();
      try {
        const path = getPath(pathFor(data.cycle.id) + "/details", {
          ...localFilters(), view, as_of: data.as_of, revision: data.revision, cursor, size: pageSize,
        });
        const result = await api(path, undefined, isCurrent);
        if (!isCurrent()) return;
        state.page = {...result, index};
        text("details-feedback", "");
        renderRows();
      } catch (error) {
        if (!isCurrent()) return;
        if (error.code === "stale_quota_query" && recover) {
          await loadOverview(false, false);
          return;
        }
        text("details-error-text", error.message);
        $("details-error").hidden = false;
        text("details-feedback", state.page ? "仍显示已读取的明细。" : "");
        state.retryRows = error.code === "stale_quota_query"
          ? () => loadOverview(false, false) : () => loadRows(cursor, index);
      } finally {
        if (isCurrent()) {
          state.rowsPending = false;
          $("rows").setAttribute("aria-busy", "false");
          updateControls();
        }
      }
    }
    async function stepDetail(direction) {
      const page = state.page;
      const cursor = direction < 0 ? page?.prev_cursor : page?.next_cursor;
      if (!page || !cursor || state.rowsPending) return;
      const index = page.index + direction;
      const from = $(direction < 0 ? "prev-page" : "next-page");
      const restore = document.activeElement === from;
      await loadRows(cursor, index);
      if (restore && active() && state.page?.index === index
        && (document.activeElement === document.body || document.activeElement === from && from.disabled)) {
        focus(from, $("details-heading"));
      }
    }

    const trendCanvas = $("trend");
    let trendPoints = [];
    let plotted = [];
    let keyboardIndex = -1;
    function trendValue(point) {
      if (state.metric === "quota") return percent(point.exact);
      return formattedCount(point.exact) + (state.metric === "tokens" ? " Token" : " 个请求");
    }
    function renderTrend() {
      const isQuota = state.metric === "quota";
      const valueKey = isQuota ? "used_percent" : state.metric === "tokens" ? "total_tokens" : "request_count";
      const points = state.overview?.trend[isQuota ? "quota" : "local"] || [];
      plotted = [];
      trendPoints = points.map((point) => ({time: instant(point.time), stamp: point.time,
        value: point[valueKey] == null ? NaN : Number(point[valueKey]), exact: point[valueKey]}))
        .filter((point) => Number.isFinite(point.time) && Number.isFinite(point.value));
      keyboardIndex = -1;
      $("trend-tip").hidden = true;
      trendCanvas.hidden = !trendPoints.length;
      $("trend-empty").hidden = Boolean(trendPoints.length);
      text("trend-empty", state.overviewPending && !state.overview ? "正在读取走势…"
        : isQuota ? "暂无可用的周额度快照。" : "当前筛选暂无已归属明细。");
      text("trend-scope", isQuota ? "账户快照 · 已用比例" : "已归属本机明细 · 累计");
      const end = trendPoints.at(-1);
      trendCanvas.setAttribute("aria-label", end ? "用量走势，最后一点 " + trendValue(end) : "用量走势");
      text("chart-caption", isQuota && end ? formattedCount(trendPoints.length) + " 个采样点" : "");
      drawTrend();
    }
    function drawTrendTimes(ctx, start, end, x, bottom, isQuota) {
      const left = x(start);
      const right = x(end);
      const startLabel = compactTime(new Date(start).toISOString());
      const endLabel = compactTime(new Date(end).toISOString());
      const labelGap = 8;
      const startEdge = left + ctx.measureText(startLabel).width;
      const endEdge = right - ctx.measureText(endLabel).width;
      ctx.textBaseline = "top";
      ctx.textAlign = "left";
      ctx.fillText(startLabel, left, bottom + 8);
      if (end - start <= 1000 || startEdge + labelGap > endEdge) return;
      ctx.textAlign = "right";
      ctx.fillText(endLabel, right, bottom + 8);
      if (!isQuota) return;

      const firstMidnight = (Math.floor((start + beijingOffsetMs) / dayMs) + 1) * dayMs - beijingOffsetMs;
      const dayWidth = x(start + dayMs) - left;
      const tickDays = Math.max(1, Math.ceil((ctx.measureText("00/00").width + labelGap) / dayWidth));
      let nextLabelLeft = startEdge + labelGap;
      ctx.textAlign = "center";
      for (let at = firstMidnight; at < end; at += tickDays * dayMs) {
        const position = x(at);
        const label = axisDateFormat.format(at);
        const halfWidth = ctx.measureText(label).width / 2;
        if (position + halfWidth + labelGap > endEdge) break;
        if (position - halfWidth < nextLabelLeft) continue;
        ctx.beginPath();
        ctx.moveTo(position, bottom);
        ctx.lineTo(position, bottom + 4);
        ctx.stroke();
        ctx.fillText(label, position, bottom + 8);
        nextLabelLeft = position + halfWidth + labelGap;
      }
    }
    function drawTrendArea(ctx, points, bottom) {
      if (points.length < 2) return;
      ctx.beginPath();
      ctx.moveTo(points[0].x, points[0].y);
      for (let index = 1; index < points.length; index += 1) {
        const point = points[index];
        ctx.lineTo(point.x, points[index - 1].y);
        ctx.lineTo(point.x, point.y);
      }
      ctx.stroke();
      ctx.lineTo(points.at(-1).x, bottom);
      ctx.lineTo(points[0].x, bottom);
      ctx.closePath();
      ctx.fill();
    }
    function drawTrend() {
      if (!active() || !trendPoints.length || !trendCanvas.getContext) return;
      const bounds = trendCanvas.getBoundingClientRect();
      const width = bounds.width; const height = bounds.height;
      if (width < 150 || height < 50) return;
      const ctx = trendCanvas.getContext("2d");
      if (!ctx) return;
      const ratio = window.devicePixelRatio || 1;
      trendCanvas.width = Math.round(width * ratio);
      trendCanvas.height = Math.round(height * ratio);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.font = "13px system-ui";
      const isQuota = state.metric === "quota";
      const max = isQuota ? 100 : Math.max(1, ...trendPoints.map(({value}) => value));
      const label = (value) => isQuota ? percent(value) : axisFormat.format(value);
      const left = Math.ceil(ctx.measureText(label(max)).width) + 10;
      const right = width - 5; const top = 12; const bottom = height - 29;
      const cycle = state.overview.cycle;
      const first = trendPoints[0].time; const last = trendPoints.at(-1).time;
      const from = instant(cycle.start?.earliest || cycle.start?.latest);
      const until = instant(cycle.end?.latest || state.overview.as_of);
      const start = Number.isFinite(from) ? Math.min(first, from) : first;
      const end = Number.isFinite(until) ? Math.max(last, until, start + 1) : Math.max(last, start + 1);
      const x = (date) => left + (date - start) * (right - left) / (end - start);
      const y = (value) => bottom - value * (bottom - top) / max;
      ctx.textBaseline = "middle"; ctx.textAlign = "right";
      ctx.fillStyle = "#59645a"; ctx.strokeStyle = "#dce4da";
      for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
        const ordinate = bottom - fraction * (bottom - top);
        ctx.fillText(label(max * fraction), left - 6, ordinate);
        ctx.beginPath(); ctx.moveTo(left, ordinate); ctx.lineTo(right, ordinate); ctx.stroke();
      }
      drawTrendTimes(ctx, start, end, x, bottom, isQuota);
      plotted = trendPoints.map((point) => ({...point, x: x(point.time), y: y(point.value)}));
      ctx.lineWidth = 2; ctx.strokeStyle = "#235744"; ctx.fillStyle = "#e6eee2";
      if (isQuota) {
        let runStart = 0;
        for (let index = 1; index < plotted.length; index += 1) {
          if (!hasQuotaGap(plotted[index - 1], plotted[index])) continue;
          drawTrendArea(ctx, plotted.slice(runStart, index), bottom);
          runStart = index;
        }
        drawTrendArea(ctx, plotted.slice(runStart), bottom);
      } else {
        drawTrendArea(ctx, [{x: left, y: bottom}, ...plotted, {x: right, y: plotted.at(-1).y}], bottom);
      }
      ctx.fillStyle = "#235744";
      for (const [index, point] of plotted.entries()) {
        ctx.beginPath();
        ctx.arc(point.x, point.y, index === keyboardIndex ? 4.5 : 2.4, 0, 2 * Math.PI);
        ctx.fill();
      }
    }
    if (typeof ResizeObserver === "function") new ResizeObserver(drawTrend).observe(trendCanvas);
    function showTrendPoint(index, announce = false) {
      const point = plotted[index];
      if (!point) return;
      const caption = compactTime(point.stamp, true) + " · " + trendValue(point);
      message("trend-tip", caption);
      if (announce) text("chart-caption", caption);
    }
    trendCanvas.addEventListener("focus", () => {
      if (!plotted.length || trendCanvas.hidden) return;
      keyboardIndex = plotted.length - 1;
      drawTrend();
      showTrendPoint(keyboardIndex, true);
    });
    trendCanvas.addEventListener("blur", () => {
      keyboardIndex = -1;
      $("trend-tip").hidden = true;
      drawTrend();
    });
    trendCanvas.addEventListener("keydown", (event) => {
      const last = plotted.length - 1;
      if (last < 0) return;
      if (event.key === "ArrowLeft") keyboardIndex = Math.max(0, keyboardIndex - 1);
      else if (event.key === "ArrowRight") keyboardIndex = Math.min(last, keyboardIndex + 1);
      else if (event.key === "Home") keyboardIndex = 0;
      else if (event.key === "End") keyboardIndex = last;
      else return;
      event.preventDefault();
      drawTrend();
      showTrendPoint(keyboardIndex, true);
    });
    trendCanvas.addEventListener("pointermove", (event) => {
      if (!active() || !plotted.length) return;
      const bounds = trendCanvas.getBoundingClientRect();
      const offset = event.clientX - bounds.left;
      const after = plotted.findIndex((point) => point.x >= offset);
      if (state.metric === "quota") {
        const ordinate = event.clientY - bounds.top;
        let hit = -1;
        let hitDistance = 4;
        for (const [index, point] of plotted.entries()) {
          const distance = Math.hypot(point.x - offset, point.y - ordinate);
          if (distance < hitDistance) {
            hit = index;
            hitDistance = distance;
          }
        }
        if (hit >= 0) {
          showTrendPoint(hit);
          return;
        }
        const observed = after >= 0 && plotted[after].x === offset;
        if (!observed && (after <= 0 || hasQuotaGap(plotted[after - 1], plotted[after]))) {
          message("trend-tip", "此处缺少周额度采样。");
          return;
        }
      }
      let closest = after < 0 ? plotted.length - 1 : after;
      if (after > 0 && offset - plotted[after - 1].x <= plotted[after].x - offset) {
        closest = after - 1;
      }
      showTrendPoint(closest);
    });
    trendCanvas.addEventListener("pointerleave", () => {
      if (keyboardIndex < 0) $("trend-tip").hidden = true;
      else showTrendPoint(keyboardIndex);
    });

    function openDialog(id, trigger) {
      AhaForms.closeAll();
      const dialog = $(id);
      openers.set(id, trigger);
      dialog.showModal();
      dialog.querySelector("[data-close]")?.focus({preventScroll: true});
    }
    function comparisonState(canRefresh = true) {
      return {pending: false, failure: null, pageFailure: null, canRefresh};
    }
    function updateComparisonStatus() {
      const comparison = state.comparison;
      if (!comparison) return;
      const loading = state.catalogPending || comparison.pending || state.morePending;
      message("compare-status", state.catalogPending ? "正在读取周期列表…"
        : comparison.pending ? "正在读取对比用量…" : state.morePending ? "正在读取更多周期…" : "");
      const failure = comparisonFailure();
      message("compare-error", failure?.error.message);
      $("compare-retry").hidden = !failure;
      const {busy, stopped} = appStatus();
      $("compare-retry").disabled = loading || busy || stopped;
      $("compare-rows").setAttribute("aria-busy", String(loading));
    }
    function renderComparison() {
      const target = $("compare-rows");
      const rows = availableCycles();
      text("compare-scope", kinds[selectValue("kind")] + " · 已加载 " + formattedCount(rows.length) + " 个周期");
      $("compare-more").hidden = !state.nextCycle;
      const focused = document.activeElement?.dataset?.quotaCompareCycle;
      if (!rows.length) {
        if (state.catalogPending) target.replaceChildren();
        else target.replaceChildren(node("p", "empty-state", "没有符合筛选的周期。"));
        if (focused) focus(target);
        return;
      }
      let retainedFocus = null;
      const totals = state.catalogSnapshot?.totals;
      target.replaceChildren(table([
        {title: "周期 / 开启方式", value: (cycle) => {
          const wrap = node("div");
          const link = button(cycleLabel(cycle), "text-button quota-period-link", () => {
            openers.delete("compare-dialog");
            $("compare-dialog").close();
            chooseCycle(cycle.id, true);
          });
          link.dataset.quotaCompareCycle = cycle.id;
          if (focused === cycle.id) retainedFocus = link;
          if (cycle.id === chosen()) link.setAttribute("aria-current", "true");
          const tag = node("span", "tag quota-kind-tag", kinds[cycle.kind]);
          tag.dataset.kind = cycle.kind;
          wrap.append(link, tag);
          return wrap;
        }, wrap: true},
        {title: "实际时长", value: (cycle) => elapsed(cycle.duration_seconds)},
        {title: "账户已用", value: (cycle) => percent(cycle.quota?.used_percent), numeric: true},
        {title: "本地 Token", value: (cycle) => formattedCount(totals?.get(cycle.id)?.total_tokens), numeric: true},
        {title: "明细", value: (cycle) => formattedCount(totals?.get(cycle.id)?.record_count), numeric: true},
      ], rows));
      if (focused) focus(retainedFocus, target);
    }
    async function loadComparison() {
      const comparison = state.comparison;
      const snapshot = state.catalogSnapshot;
      const isCurrent = () => active() && comparison === state.comparison && $("compare-dialog").open
        && snapshot === state.catalogSnapshot && snapshot.kind === selectValue("kind");
      if (!comparison || !snapshot || !isCurrent() || state.catalogPending || comparison.pending || comparison.failure) return;
      const missingIds = () => availableCycles().map(({id}) => id)
        .filter((id) => !snapshot.totals.has(id)).slice(0, comparisonSize);
      let ids = missingIds();
      if (!ids.length) return;
      comparison.pending = true;
      updateComparisonStatus();
      try {
        while (ids.length) {
          const {cycles} = await api(getPath("/api/quota-cycles/compare", {
            kind: snapshot.kind, ids: ids.join(","), as_of: snapshot.asOf, revision: snapshot.revision,
          }), undefined, isCurrent);
          if (!isCurrent()) return;
          if (cycles.length !== ids.length || cycles.some(({id}, index) => id !== ids[index])) {
            throw new Error("未能读取全部周期的对比用量。");
          }
          for (const cycle of cycles) snapshot.totals.set(cycle.id, cycle);
          renderComparison();
          ids = missingIds();
        }
      } catch (error) {
        if (!isCurrent()) return;
        if (error.code === "stale_quota_query") {
          snapshot.totals.clear();
          renderComparison();
          if (comparison.canRefresh) {
            comparison.canRefresh = false;
            void loadCatalog();
            return;
          }
          comparison.failure = {error, retry: () => loadCatalog()};
        } else {
          comparison.failure = {error, retry: () => {
            comparison.failure = null;
            return loadComparison();
          }};
        }
      } finally {
        if (isCurrent()) {
          comparison.pending = false;
          updateComparisonStatus();
        }
      }
    }
    function candidateLabels(row) {
      const candidates = row.candidate_cycle_ids || [];
      const visible = new Map(availableCycles().map((cycle) => [cycle.id, cycle]));
      for (const cycle of state.page?.candidate_cycles || []) visible.set(cycle.id, cycle);
      return candidates.map((id) => visible.get(id)).filter(Boolean).map(cycleLabel);
    }
    function showRecord(row, trigger) {
      const summary = node("div", "quota-drawer-summary");
      summary.append(node("strong", "", formattedCount(row.total_tokens) + " Token"), node("p", "", dateTime(row.time, true) + " · 北京时间"));
      const facts = node("dl", "quota-record-facts");
      const candidates = row.basis === "pending" ? candidateLabels(row) : [];
      const missingCandidates = (row.candidate_cycle_ids?.length || 0) - candidates.length;
      if (missingCandidates > 0) candidates.push("另有 " + counts(missingCandidates) + " 个候选周期，时间未确定");
      const fields = [
        ["项目", row.project_name || "未归属"], ["模型", row.model || "未记录"], ["来源", sourceDescription(row)],
        ["归属依据", basisLabels[row.basis] || "待核对"],
        ...(row.basis === "pending"
          ? [["候选周期", candidates.length ? candidates.join(" · ") : "请查看重置依据中的边界范围。"]]
          : [["额度周期", cycleLabel(selectedCycle())]]),
        ["新鲜输入", formattedCount(row.fresh_input_tokens)], ["输出", formattedCount(row.output_tokens)],
        ["缓存读取", formattedCount(row.cache_read_tokens)], ["缓存写入", formattedCount(row.cache_creation_tokens)],
        ["明细编号", row.record_key],
      ];
      for (const [label, value] of fields) facts.append(node("dt", "", label), node("dd", "", value));
      $("record-content").replaceChildren(summary, facts);
      openDialog("record-dialog", trigger);
    }

    function scopeActive(draft) {
      return active() && state.sourceDraft === draft && $("scope-dialog").open;
    }
    function updateScopeControls() {
      const draft = state.sourceDraft;
      if (!draft) return;
      const blocked = draft.saving || draft.loading || appStatus().syncBusy || appStatus().stopped;
      for (const input of draft.inputs) input.disabled = blocked;
      $("scope-since").disabled = blocked;
      $("scope-save").disabled = blocked || draft.stale || !draft.inputs.some((input) => input.checked);
      $("scope-reload").disabled = blocked;
      const dismiss = $("scope-dialog").querySelector("[data-close]");
      if (dismiss) dismiss.disabled = draft.saving;
    }
    function fillScope(draft, sources, retained = null) {
      const choices = sources.map((source) => {
        const choice = node("label", "checkbox-label");
        const input = node("input");
        input.type = "checkbox";
        input.value = source.id;
        input.checked = retained?.get(source.id) ?? Boolean(source.selected);
        const label = (source.label || sourceNames[source.kind]) + (source.since ? " · 自 " + source.since + " 起" : "");
        choice.append(input, node("span", "", label));
        return {choice, input};
      });
      draft.inputs = choices.map(({input}) => input);
      $("scope-sources").replaceChildren(...choices.map(({choice}) => choice));
      if (!choices.length) message("scope-feedback", "没有已配置的 Codex 来源，请先设置数据来源。");
      updateScopeControls();
    }
    function showScope() {
      if (!state.scope || $("open-scope").disabled) return;
      if (!state.scope.sources.length) {
        void openSourceSettings($("open-scope"));
        return;
      }
      const draft = state.sourceDraft = {revision: state.scope.revision, inputs: [], stale: false, saving: false, loading: false};
      $("scope-since").value = state.scope.since || "";
      message("scope-error");
      message("scope-feedback");
      $("scope-reload").hidden = true;
      fillScope(draft, state.scope.sources);
      openDialog("scope-dialog", $("open-scope"));
    }
    async function reloadScope() {
      const draft = state.sourceDraft;
      if (!draft || !scopeActive(draft) || draft.loading || draft.saving) return;
      const isCurrent = () => scopeActive(draft);
      const retained = new Map(draft.inputs.map((input) => [input.value, input.checked]));
      draft.loading = true;
      message("scope-error");
      message("scope-feedback", "正在读取额度来源…");
      updateScopeControls();
      try {
        const {scope} = await api(catalogPath("all", 1), undefined, isCurrent);
        if (!isCurrent()) return;
        state.scope = scope;
        draft.revision = scope.revision;
        draft.stale = false;
        $("scope-reload").hidden = true;
        message("scope-feedback", "已读取当前设置，请核对所选来源和起始日。");
        fillScope(draft, scope.sources, retained);
        renderSourceStatus();
      } catch (error) {
        if (isCurrent()) {
          message("scope-feedback");
          message("scope-error", error.message);
        }
      } finally {
        if (isCurrent()) {
          draft.loading = false;
          updateControls();
        }
      }
    }
    async function saveScope() {
      const draft = state.sourceDraft;
      if (!draft || !scopeActive(draft) || $("scope-save").disabled) return;
      const payload = {
        source_ids: draft.inputs.filter((input) => input.checked).map((input) => input.value),
        since: $("scope-since").value || null,
        expected_revision: draft.revision,
      };
      const isCurrent = () => scopeActive(draft);
      draft.saving = true;
      message("scope-error");
      message("scope-feedback", "正在保存额度来源…");
      updateScopeControls();
      try {
        const scope = await api("/api/quota-scope", payload, isCurrent);
        if (!isCurrent()) return;
        state.scope = scope;
        message("action-status", "已保存额度来源。可以同步读取周额度快照。");
        draft.saving = false;
        $("scope-dialog").close();
        renderSourceStatus();
        void loadCatalog();
      } catch (error) {
        if (!isCurrent()) return;
        message("scope-feedback");
        message("scope-error", error.message);
        if (error.code === "stale_quota_scope") {
          draft.stale = true;
          $("scope-reload").hidden = false;
        }
      } finally {
        if (isCurrent()) {
          draft.saving = false;
          updateScopeControls();
          if (document.activeElement === document.body) focus($("scope-save"), $("scope-reload"));
        }
      }
    }

    function evidenceActive(draft) {
      return active() && state.evidence === draft && $("evidence-dialog").open;
    }
    function updateEvidenceControls() {
      const draft = state.evidence;
      if (!draft) return;
      $("reason-editor").hidden = draft.revision == null;
      $("reason-actions").hidden = draft.revision == null;
      $("reason").disabled = draft.saving || draft.loading || appStatus().stopped;
      $("reason-save").disabled = $("reason").disabled || draft.stale || draft.revision == null
        || $("reason").value === draft.initialKind;
      $("evidence-reload").disabled = draft.loading || draft.saving;
      const dismiss = $("evidence-dialog").querySelector("[data-close]");
      if (dismiss) dismiss.disabled = draft.saving;
      AhaForms.sync($("reason"));
    }
    function renderEvidence(data) {
      const target = $("evidence-events");
      text("evidence-period", cycleLabel(data.cycle));
      target.replaceChildren(...data.events.map(({time, label, detail}) => {
        const item = node("li");
        if (time) {
          const timeElement = node("time", "", dateTime(time, true));
          timeElement.dateTime = time;
          item.append(timeElement);
        }
        item.append(node("strong", "", label));
        if (detail) item.append(node("p", "", detail));
        return item;
      }));
      if (!data.events.length) target.replaceChildren(node("li", "field-help", "暂无可展示的重置证据。"));
    }
    async function loadEvidence(draft, retain = false) {
      if (!evidenceActive(draft) || draft.loading) return;
      const isCurrent = () => evidenceActive(draft);
      draft.loading = true;
      const previous = $("reason").value;
      message("evidence-error");
      text("evidence-status", draft.saved ? "原因已保存，正在读取最新依据…" : "正在读取重置依据…");
      updateEvidenceControls();
      try {
        const data = await api(pathFor(draft.id) + "/evidence", undefined, isCurrent);
        if (!isCurrent()) return;
        renderEvidence(data);
        draft.revision = data.quota_revision;
        draft.initialKind = data.cycle.kind_basis === "user" ? data.cycle.kind : "";
        $("reason").value = retain ? previous : draft.initialKind;
        draft.stale = false;
        $("evidence-reload").hidden = true;
        text("evidence-status", draft.saved ? "已保存开启原因。" : "");
      } catch (error) {
        if (isCurrent()) {
          draft.stale = true;
          text("evidence-status", draft.saved ? "原因已保存，可重新读取依据。" : "");
          message("evidence-error", error.message);
          $("evidence-reload").hidden = false;
        }
      } finally {
        if (isCurrent()) {
          draft.loading = false;
          updateEvidenceControls();
        }
      }
    }
    function showEvidence() {
      const cycle = selectedCycle();
      if (!cycle || $("open-evidence").disabled) return;
      const draft = state.evidence = {
        id: cycle.id, revision: null, initialKind: "", stale: false, saving: false, loading: false, saved: false,
      };
      text("evidence-period", cycleLabel(cycle));
      $("evidence-events").replaceChildren();
      $("evidence-reload").hidden = true;
      openDialog("evidence-dialog", $("open-evidence"));
      void loadEvidence(draft);
    }
    async function saveReason() {
      const draft = state.evidence;
      if (!draft || !evidenceActive(draft) || $("reason-save").disabled) return;
      const isCurrent = () => evidenceActive(draft);
      const kind = $("reason").value || null;
      draft.saving = true;
      draft.saved = false;
      message("evidence-error");
      text("evidence-status", "正在保存开启原因…");
      updateEvidenceControls();
      try {
        await api(pathFor(draft.id) + "/reason", {kind, expected_revision: draft.revision}, isCurrent);
        if (!isCurrent()) return;
        draft.saved = true;
        draft.saving = false;
        draft.initialKind = kind || "";
        if (selectValue("kind") !== "all" && selectValue("kind") !== kind) {
          $("kind").value = "all";
          AhaForms.sync($("kind"));
        }
        void loadCatalog();
        await loadEvidence(draft);
      } catch (error) {
        if (!isCurrent()) return;
        text("evidence-status", "");
        message("evidence-error", error.message);
        if (error.code === "stale_quota_revision") {
          draft.stale = true;
          $("evidence-reload").hidden = false;
        }
      } finally {
        if (isCurrent()) {
          draft.saving = false;
          updateEvidenceControls();
        }
      }
    }

    function activate(visible) {
      if (!visible || appStatus().stopped) {
        if (!state.active) return;
        state.active = false;
        state.catalogRequest += 1;
        state.overviewRequest += 1;
        state.rowsRequest += 1;
        state.catalogPending = false;
        state.overviewPending = false;
        state.rowsPending = false;
        state.morePending = false;
        state.catalogSnapshot = null;
        state.comparison = null;
        text("details-feedback", "");
        setLoading();
        AhaForms.closeAll();
        for (const id of ["scope-dialog", "compare-dialog", "evidence-dialog", "record-dialog"]) {
          if ($(id).open) $(id).close();
        }
        return;
      }
      if (state.active) return;
      state.active = true;
      state.syncPublication = "";
      void loadCatalog();
    }

    $("kind").addEventListener("change", () => { void loadCatalog(true); });
    $("cycle").addEventListener("change", () => chooseCycle());
    $("older").addEventListener("click", () => {
      const next = state.cycles[state.cycles.findIndex(({id}) => id === chosen()) + 1];
      if (next) chooseCycle(next.id);
      else void loadMore(true);
    });
    $("newer").addEventListener("click", () => {
      const previous = state.cycles[state.cycles.findIndex(({id}) => id === chosen()) - 1];
      if (previous) chooseCycle(previous.id);
    });
    $("current").addEventListener("click", () => {
      if (selectValue("kind") === "all" && state.cycles.some(({id}) => id === state.currentCycle)) {
        chooseCycle(state.currentCycle, true);
      } else {
        $("kind").value = "all";
        AhaForms.sync($("kind"));
        void loadCatalog(true);
        focusSelect("kind");
      }
    });
    $("open-compare").addEventListener("click", () => {
      state.comparison = comparisonState();
      renderComparison();
      openDialog("compare-dialog", $("open-compare"));
      updateComparisonStatus();
      void loadComparison();
    });
    $("compare-more").addEventListener("click", () => { void loadMore(); });
    $("compare-retry").addEventListener("click", () => {
      const failure = comparisonFailure();
      if (!failure || $("compare-retry").disabled) return;
      focus($("compare-rows"));
      void failure.retry();
    });
    $("open-scope").addEventListener("click", showScope);
    $("scope-sources").addEventListener("change", updateScopeControls);
    $("scope-reload").addEventListener("click", () => { void reloadScope(); });
    $("scope-form").addEventListener("submit", (event) => { event.preventDefault(); void saveScope(); });
    $("sync").addEventListener("click", () => { void startSync(); });
    $("cancel-sync").addEventListener("click", () => { void cancelSync(); });
    $("retry").addEventListener("click", () => { void state.retryRead?.(); });
    $("open-evidence").addEventListener("click", showEvidence);
    $("reason").addEventListener("change", updateEvidenceControls);
    $("reason-form").addEventListener("submit", (event) => { event.preventDefault(); void saveReason(); });
    $("evidence-reload").addEventListener("click", () => {
      if (state.evidence) void loadEvidence(state.evidence, true);
    });
    for (const [id, selector, set] of [
      ["metrics", "[data-quota-metric]", (item) => { state.metric = item.dataset.quotaMetric; renderTrend(); }],
      ["detail-views", "[data-quota-view]", (item) => {
        state.detailView = item.dataset.quotaView;
        resetDetails();
        renderSummary(state.overview?.summary);
        void loadRows();
      }],
    ]) {
      const buttons = [...$(id).querySelectorAll(selector)];
      for (const item of buttons) item.addEventListener("click", () => {
        if (!active() || item.getAttribute("aria-pressed") === "true") return;
        for (const candidate of buttons) {
          candidate.classList.toggle("active", candidate === item);
          candidate.setAttribute("aria-pressed", String(candidate === item));
        }
        set(item);
      });
    }
    for (const id of ["model", "project"]) $(id).addEventListener("change", changeFilter);
    $("details-retry").addEventListener("click", () => { void state.retryRows?.(); });
    $("prev-page").addEventListener("click", () => { void stepDetail(-1); });
    $("next-page").addEventListener("click", () => { void stepDetail(1); });
    $("scope-dialog").addEventListener("cancel", (event) => { if (state.sourceDraft?.saving) event.preventDefault(); });
    $("evidence-dialog").addEventListener("cancel", (event) => { if (state.evidence?.saving) event.preventDefault(); });
    for (const id of ["scope-dialog", "compare-dialog", "evidence-dialog", "record-dialog"]) {
      $(id).addEventListener("close", () => {
        if ($(id).open) return;
        if (id === "scope-dialog") state.sourceDraft = null;
        if (id === "compare-dialog") state.comparison = null;
        if (id === "evidence-dialog") state.evidence = null;
        const opener = openers.get(id);
        openers.delete(id);
        if (active() && opener) focus(opener);
      });
    }
    return {activate, syncChanged, updateControls, sourcesChanged: () => { if (active()) void loadCatalog(); }};
  }

  return {create};
})();
