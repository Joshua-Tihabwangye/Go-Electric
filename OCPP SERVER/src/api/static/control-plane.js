(function () {
  const bootstrap = window.CONTROL_PLANE_BOOTSTRAP || {};
  const storageKeys = {
    sidebarCollapsed: "controlPlane.sidebarCollapsed",
    selectedCpId: "controlPlane.selectedCpId",
  };

  const persistedCpId = (() => {
    try {
      return localStorage.getItem(storageKeys.selectedCpId) || "";
    } catch (_) {
      return "";
    }
  })();

  const state = {
    selectedCpId: String(bootstrap.selectedCpId || persistedCpId || ""),
    currentPage: "fleet",
    charts: {},
    stream: null,
    refreshTimer: null,
    streamRefreshTimer: null,
    sidebarCollapsed: false,
    chargePointOptions: [],
    selectedCpDetail: null,
    commandPayloadValid: true,
  };

  const el = {
    cpShell: document.getElementById("cp-shell"),
    pageTitle: document.getElementById("page-title"),
    pageSubtitle: document.getElementById("page-subtitle"),
    selectedCpBadge: document.getElementById("selected-cp-badge"),
    selectedCpConnection: document.getElementById("selected-cp-connection"),
    heartbeatPulseChip: document.getElementById("heartbeat-pulse-chip"),
    heartbeatPulseDot: document.getElementById("heartbeat-pulse-dot"),
    heartbeatPulseLabel: document.getElementById("heartbeat-pulse-label"),
    heartbeatGlobalBadge: document.getElementById("heartbeat-global-badge"),
    streamStatus: document.getElementById("stream-status"),
    lastRefresh: document.getElementById("last-refresh"),

    kpiConnected: document.getElementById("kpi-connected"),
    kpiWebsocket: document.getElementById("kpi-websocket"),
    kpiTransactions: document.getElementById("kpi-transactions"),
    kpiSuccess: document.getElementById("kpi-success"),
    kpiReconnects: document.getElementById("kpi-reconnects"),
    kpiStale: document.getElementById("kpi-stale"),

    filterSearch: document.getElementById("filter-search"),
    filterStatus: document.getElementById("filter-status"),
    filterVendor: document.getElementById("filter-vendor"),
    filterModel: document.getElementById("filter-model"),
    applyFilters: document.getElementById("apply-filters"),
    fleetTableBody: document.getElementById("fleet-table-body"),
    fleetEmpty: document.getElementById("fleet-empty"),
    cpOverviewList: document.getElementById("cp-overview-list"),

    telemetryRange: document.getElementById("telemetry-range"),
    telemetryMeasurand: document.getElementById("telemetry-measurand"),
    telemetrySamples: document.getElementById("telemetry-samples"),
    telemetryStatusCount: document.getElementById("telemetry-status-count"),
    telemetryHeartbeatCount: document.getElementById("telemetry-heartbeat-count"),
    telemetryAvgRate: document.getElementById("telemetry-avg-rate"),
    telemetryEnergyEmpty: document.getElementById("telemetry-energy-empty"),
    telemetryRateEmpty: document.getElementById("telemetry-rate-empty"),
    telemetryStatusEmpty: document.getElementById("telemetry-status-empty"),
    telemetryHeartbeatEmpty: document.getElementById("telemetry-heartbeat-empty"),

    hbState: document.getElementById("hb-state"),
    hbAge: document.getElementById("hb-age"),
    hbInterval: document.getElementById("hb-interval"),
    hbMissed: document.getElementById("hb-missed"),
    hbDelay: document.getElementById("hb-delay"),
    hbLatency: document.getElementById("hb-latency"),
    hbStateBadge: document.getElementById("hb-state-badge"),
    healthHeartbeat: document.getElementById("health-heartbeat"),
    healthTransport: document.getElementById("health-transport"),
    healthProtocol: document.getElementById("health-protocol"),
    healthHeartbeatEmpty: document.getElementById("health-heartbeat-empty"),

    transactionsBody: document.getElementById("transactions-body"),
    transactionsEmpty: document.getElementById("transactions-empty"),

    commandCpSelect: document.getElementById("command-cp-select"),
    commandCpState: document.getElementById("command-cp-state"),
    commandCpSummary: document.getElementById("command-cp-summary"),
    commandName: document.getElementById("command-name"),
    commandPayload: document.getElementById("command-payload"),
    commandPreview: document.getElementById("command-preview"),
    sendCommand: document.getElementById("send-command"),
    sendCommandHint: document.getElementById("send-command-hint"),
    commandResult: document.getElementById("command-result"),
    commandHistoryScope: document.getElementById("command-history-scope"),
    commandsHistoryBody: document.getElementById("commands-history-body"),

    messageFilterAction: document.getElementById("message-filter-action"),
    messageFilterSearch: document.getElementById("message-filter-search"),
    messagesBody: document.getElementById("messages-body"),

    eventFilterSeverity: document.getElementById("event-filter-severity"),
    eventsList: document.getElementById("events-list"),

    configBody: document.getElementById("config-body"),
    configResult: document.getElementById("config-result"),
  };

  const pageMeta = {
    fleet: {
      title: "Fleet Overview",
      subtitle: "Monitor charge points, sessions, and transport health.",
    },
    telemetry: {
      title: "Live Telemetry",
      subtitle: "Track meter flow, status transitions, and heartbeat behavior in real time.",
    },
    health: {
      title: "Heartbeat & Health",
      subtitle: "Understand heartbeat integrity, websocket quality, and protocol reliability.",
    },
    transactions: {
      title: "Transactions",
      subtitle: "Inspect active and historical charging sessions.",
    },
    commands: {
      title: "Commands & Control",
      subtitle: "Send OCPP commands with an explicit charge point target and live feedback.",
    },
    messages: {
      title: "Raw OCPP Messages",
      subtitle: "Inspect CALL, CALLRESULT, and CALLERROR records without overwhelming payload blocks.",
    },
    events: {
      title: "Events & Faults",
      subtitle: "Review operational faults and command/event traces with compact detail expansion.",
    },
    configuration: {
      title: "Configuration",
      subtitle: "Review and edit OCPP configuration keys for a selected charge point.",
    },
  };

  function apiUrl(path, params) {
    const url = new URL(path, window.location.origin);
    Object.entries(params || {}).forEach(([key, value]) => {
      if (value !== undefined && value !== null && String(value).length > 0) {
        url.searchParams.set(key, String(value));
      }
    });
    return url.toString();
  }

  async function apiGet(path, params) {
    const resp = await fetch(apiUrl(path, params), { headers: { Accept: "application/json" } });
    if (!resp.ok) {
      throw new Error(`GET ${path} failed (${resp.status})`);
    }
    return await resp.json();
  }

  async function apiPost(path, payload) {
    let resp;
    try {
      resp = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (err) {
      const detail = err && err.message ? err.message : String(err);
      throw new Error(`POST ${path} failed (network): ${detail}`);
    }

    if (!resp.ok) {
      const text = await resp.text();
      let detail = text;
      try {
        const parsed = JSON.parse(text);
        detail = parsed && parsed.detail ? parsed.detail : text;
      } catch (_) {}
      throw new Error(`POST ${path} failed (${resp.status}): ${detail}`);
    }
    return await resp.json();
  }

  function normalizeStatus(status) {
    return String(status || "unknown")
      .toLowerCase()
      .replace(/[_\-\s]+/g, "");
  }

  function toneForStatus(status) {
    const raw = normalizeStatus(status);
    if (["online", "accepted", "charging", "healthy", "success", "available"].includes(raw)) return raw;
    if (["pending", "warning", "degraded", "preparing", "finishing", "suspended", "suspendedev", "suspendedevse"].includes(raw)) {
      return raw;
    }
    if (["offline", "rejected", "faulted", "failed", "error", "critical", "stale", "disconnected"].includes(raw)) return raw;
    return "unknown";
  }

  function toneForBadge(status) {
    const raw = normalizeStatus(status);
    if (["online", "healthy", "accepted", "charging", "available", "success"].includes(raw)) return "good";
    if (["warning", "degraded", "pending", "preparing", "finishing", "suspended", "unknown"].includes(raw)) return "warn";
    if (["offline", "rejected", "faulted", "failed", "error", "critical", "stale", "disconnected"].includes(raw)) return "bad";
    return "muted";
  }

  function setBadge(elm, text, tone) {
    if (!elm) return;
    elm.textContent = text;
    elm.className = `badge ${tone || ""}`.trim();
  }

  function setPulse(stateLabel, tone) {
    if (!el.heartbeatPulseChip || !el.heartbeatPulseDot || !el.heartbeatPulseLabel) return;
    const nextTone = tone || "muted";
    el.heartbeatPulseChip.className = `pulse-chip ${nextTone}`.trim();
    el.heartbeatPulseDot.className = `pulse-dot ${nextTone}`.trim();
    el.heartbeatPulseLabel.textContent = `Pulse: ${stateLabel || "--"}`;
  }

  function formatAgo(isoTs) {
    if (!isoTs) return "-";
    const ts = new Date(isoTs);
    if (Number.isNaN(ts.getTime())) return "-";
    const s = Math.max(0, Math.floor((Date.now() - ts.getTime()) / 1000));
    if (s < 60) return `${s}s ago`;
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    return `${Math.floor(s / 86400)}d ago`;
  }

  function formatTimestamp(isoTs) {
    if (!isoTs) return "-";
    const ts = new Date(isoTs);
    if (Number.isNaN(ts.getTime())) return "-";
    return ts.toLocaleString();
  }

  function formatNumber(value, suffix = "") {
    if (value === null || value === undefined || value === "") return "--";
    const num = Number(value);
    if (Number.isNaN(num)) return `--${suffix}`;
    return `${num}${suffix}`;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function badgeHtml(value, labelOverride) {
    const label = labelOverride || value || "Unknown";
    return `<span class="chip ${toneForStatus(value)}">${escapeHtml(label)}</span>`;
  }

  function applySidebarState() {
    if (!el.cpShell) return;
    el.cpShell.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
    try {
      localStorage.setItem(storageKeys.sidebarCollapsed, state.sidebarCollapsed ? "1" : "0");
    } catch (_) {}
  }

  function toggleSidebar() {
    state.sidebarCollapsed = !state.sidebarCollapsed;
    applySidebarState();
  }

  function selectedCpOption() {
    return state.chargePointOptions.find((cp) => cp.cp_id === state.selectedCpId) || null;
  }

  function updateSelectedCpBadge() {
    const cpLabel = state.selectedCpId ? `CP: ${state.selectedCpId}` : "CP: none";
    if (el.selectedCpBadge) {
      el.selectedCpBadge.textContent = cpLabel;
    }

    if (el.commandHistoryScope) {
      el.commandHistoryScope.textContent = state.selectedCpId ? `Scope: ${state.selectedCpId}` : "Scope: all";
    }

    if (el.commandCpSelect) {
      const hasOption = Array.from(el.commandCpSelect.options).some((opt) => opt.value === state.selectedCpId);
      el.commandCpSelect.value = hasOption ? state.selectedCpId : "";
    }

    const selected = selectedCpOption();
    if (el.selectedCpConnection) {
      if (!selected) {
        setBadge(el.selectedCpConnection, "CP status: --", "muted");
        setPulse("--", "muted");
      } else if (selected.online) {
        setBadge(el.selectedCpConnection, "CP status: online", "good");
        const overall = selected.health && selected.health.overall_health_status ? selected.health.overall_health_status : "online";
        setPulse(overall, toneForBadge(overall));
      } else {
        setBadge(el.selectedCpConnection, "CP status: offline", "bad");
        setPulse("offline", "bad");
      }
    }

    updateCommandAvailability();
    parseCommandPayload();
  }

  function persistSelectedCp() {
    try {
      if (state.selectedCpId) {
        localStorage.setItem(storageKeys.selectedCpId, state.selectedCpId);
      } else {
        localStorage.removeItem(storageKeys.selectedCpId);
      }
    } catch (_) {}
  }

  function setSelectedCp(cpId, options) {
    const nextId = String(cpId || "");
    const shouldRefresh = Boolean(options && options.refresh);
    const changed = nextId !== state.selectedCpId;
    state.selectedCpId = nextId;
    if (changed) {
      state.selectedCpDetail = null;
    }
    persistSelectedCp();
    updateSelectedCpBadge();

    if (changed && shouldRefresh) {
      refreshChargePointPanels().catch((err) => console.error(err));
    }
  }

  function switchPage(page) {
    state.currentPage = page;
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.page === page);
    });
    document.querySelectorAll(".page").forEach((panel) => {
      panel.classList.toggle("active", panel.dataset.page === page);
    });
    const meta = pageMeta[page];
    if (meta) {
      el.pageTitle.textContent = meta.title;
      el.pageSubtitle.textContent = meta.subtitle;
    }
  }

  function initCharts() {
    function makeLineChart(canvasId, label, color) {
      const ctx = document.getElementById(canvasId);
      if (!ctx || !window.Chart) return null;
      return new Chart(ctx, {
        type: "line",
        data: {
          labels: [],
          datasets: [
            {
              label,
              data: [],
              borderColor: color,
              backgroundColor: color,
              tension: 0.25,
              fill: false,
              pointRadius: 1.8,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            x: { ticks: { maxTicksLimit: 8, color: "#5f7083" }, grid: { color: "#edf3f9" } },
            y: { ticks: { color: "#5f7083" }, grid: { color: "#edf3f9" } },
          },
        },
      });
    }

    state.charts.fleetTrend = makeLineChart("fleet-trend-chart", "Sessions", "#0f8f7a");
    state.charts.energy = makeLineChart("telemetry-chart-energy", "Energy", "#1f78d1");
    state.charts.rate = makeLineChart("telemetry-chart-rate", "Rate", "#0f8f7a");
    state.charts.status = makeLineChart("telemetry-chart-status", "Status", "#cc7a00");
    state.charts.heartbeat = makeLineChart("telemetry-chart-heartbeat", "Heartbeat", "#3c62c8");
    state.charts.heartbeatIntervals = makeLineChart("health-heartbeat-interval-chart", "Interval", "#a24ec7");
  }

  function setChartData(chart, labels, values) {
    if (!chart) return;
    chart.data.labels = labels;
    chart.data.datasets[0].data = values;
    chart.update();
  }

  function setHidden(element, hidden) {
    if (!element) return;
    element.classList.toggle("hidden", hidden);
  }

  function renderChargePointSelector(items, connectedCount) {
    if (!el.commandCpSelect) return;

    const options = ["<option value=''>Select charge point</option>"];
    for (const cp of items) {
      const onlineMark = cp.online ? "online" : "offline";
      const healthMark = cp.health && cp.health.overall_health_status ? `, ${cp.health.overall_health_status}` : "";
      const label = `${cp.cp_id} (${onlineMark}${healthMark})`;
      options.push(`<option value="${escapeHtml(cp.cp_id)}">${escapeHtml(label)}</option>`);
    }

    el.commandCpSelect.innerHTML = options.join("");
    const hasSelected = items.some((cp) => cp.cp_id === state.selectedCpId);
    el.commandCpSelect.value = hasSelected ? state.selectedCpId : "";

    if (items.length === 0 && el.commandCpState) {
      el.commandCpState.className = "result-box muted";
      el.commandCpState.textContent = "No charge points are known yet. Connect at least one charge point to send commands.";
    } else if (!state.selectedCpId && connectedCount > 0 && el.commandCpState) {
      el.commandCpState.className = "result-box muted";
      el.commandCpState.textContent = "Select a charge point above to enable command execution.";
    }
  }

  async function refreshChargePointOptions() {
    const data = await apiGet("/api/admin/charge-points");
    const items = data.items || [];
    state.chargePointOptions = items;

    const connected = items.filter((cp) => cp.online);
    const hasCurrent = state.selectedCpId && items.some((cp) => cp.cp_id === state.selectedCpId);

    if (!hasCurrent) {
      if (!state.selectedCpId && connected.length === 1) {
        state.selectedCpId = connected[0].cp_id;
      } else if (!state.selectedCpId && items.length === 1) {
        state.selectedCpId = items[0].cp_id;
      } else if (state.selectedCpId && items.length > 0) {
        state.selectedCpId = connected.length > 0 ? connected[0].cp_id : items[0].cp_id;
      } else if (items.length === 0) {
        state.selectedCpId = "";
      }
      persistSelectedCp();
    }

    renderChargePointSelector(items, data.connected_count || connected.length);
    updateSelectedCpBadge();
  }

  function updateCommandAvailability() {
    const hasOptions = state.chargePointOptions.length > 0;
    const hasSelection = Boolean(state.selectedCpId);
    const selected = selectedCpOption();
    const isOnline = Boolean(selected && selected.online);
    const commandName = el.commandName ? el.commandName.value : "";
    let canSend = hasSelection && isOnline;
    let reason = "";

    if (!hasOptions) {
      reason = "No charge points are available yet.";
    } else if (!hasSelection) {
      reason = "Select a charge point to enable sending.";
    } else if (!isOnline) {
      reason = "Selected charge point is offline. Commands require an active WebSocket connection.";
    }

    if (canSend && commandName === "RemoteStopTransaction") {
      const detail = state.selectedCpDetail || {};
      const hasActiveTransaction = Boolean(detail.active_transaction_id || (selected && selected.active_transaction_id));
      let payloadHasTx = false;
      try {
        const payload = JSON.parse(el.commandPayload.value || "{}");
        payloadHasTx = payload.transactionId != null || payload.transaction_id != null;
      } catch (_) {
        payloadHasTx = false;
      }
      if (!hasActiveTransaction && !payloadHasTx) {
        canSend = false;
        reason = "RemoteStopTransaction needs transactionId in payload or an active transaction on the selected charge point.";
      }
    }

    if (canSend && !state.commandPayloadValid) {
      canSend = false;
      reason = "Payload JSON is invalid.";
    }

    if (el.sendCommand) {
      el.sendCommand.disabled = !canSend;
    }

    if (el.sendCommandHint) {
      el.sendCommandHint.textContent = reason || `Target: ${state.selectedCpId}`;
    }

    if (el.commandCpState) {
      if (!hasOptions) {
        el.commandCpState.className = "result-box muted";
        el.commandCpState.textContent = reason;
      } else if (!hasSelection) {
        el.commandCpState.className = "result-box muted";
        el.commandCpState.textContent = reason;
      } else if (!isOnline) {
        el.commandCpState.className = "result-box bad";
        el.commandCpState.textContent = reason;
      } else if (!canSend) {
        el.commandCpState.className = "result-box bad";
        el.commandCpState.textContent = reason;
      } else {
        el.commandCpState.className = "result-box good";
        el.commandCpState.textContent = `Selected charge point: ${state.selectedCpId}`;
      }
    }

    if (el.commandCpSummary) {
      if (!selected) {
        el.commandCpSummary.innerHTML = "<li><span>CP ID</span><span>-</span></li>";
      } else {
        const health = selected.health || {};
        const heartbeatAge = health.heartbeat_age_seconds == null ? "-" : `${Math.round(Number(health.heartbeat_age_seconds))}s`;
        el.commandCpSummary.innerHTML = `
          <li><span>CP ID</span><span>${escapeHtml(selected.cp_id)}</span></li>
          <li><span>Status</span><span>${badgeHtml(selected.online ? "online" : "offline")}</span></li>
          <li><span>Registration</span><span>${badgeHtml(selected.registration_status || "pending")}</span></li>
          <li><span>Active Tx</span><span>${escapeHtml(selected.active_transaction_id ?? "-")}</span></li>
          <li><span>Heartbeat Age</span><span>${escapeHtml(heartbeatAge)}</span></li>
          <li><span>Last Seen</span><span>${escapeHtml(formatAgo(selected.last_seen_at))}</span></li>
        `;
      }
    }
  }

  function parseCommandPayload() {
    if (!el.commandPayload || !el.commandPreview || !el.commandName) return null;
    try {
      const parsed = JSON.parse(el.commandPayload.value || "{}");
      el.commandPreview.textContent = JSON.stringify(
        {
          cp_id: state.selectedCpId || null,
          command: el.commandName.value,
          payload: parsed,
        },
        null,
        2
      );
      state.commandPayloadValid = true;
      updateCommandAvailability();
      return parsed;
    } catch (_) {
      el.commandPreview.textContent = "Invalid JSON payload";
      state.commandPayloadValid = false;
      updateCommandAvailability();
      return null;
    }
  }

  async function refreshFleetSummary() {
    const data = await apiGet("/api/control/fleet/summary");
    const k = data.kpis || {};
    el.kpiConnected.textContent = formatNumber(k.connected_charge_points);
    el.kpiWebsocket.textContent = formatNumber(k.active_websocket_links);
    el.kpiTransactions.textContent = formatNumber(k.active_transactions);
    el.kpiSuccess.textContent = k.command_success_rate == null ? "--" : `${k.command_success_rate}%`;
    el.kpiReconnects.textContent = formatNumber(k.reconnect_count);
    el.kpiStale.textContent = formatNumber(k.stale_heartbeat_count);

    const trend = data.trend || [];
    setChartData(
      state.charts.fleetTrend,
      trend.map((item) => new Date(item.bucket_start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      trend.map((item) => item.sessions || 0)
    );
  }

  async function refreshFleetTable() {
    const params = {
      search: el.filterSearch.value.trim(),
      status: el.filterStatus.value,
      vendor: el.filterVendor.value.trim(),
      model: el.filterModel.value.trim(),
    };
    const data = await apiGet("/api/control/fleet/charge-points", params);
    const items = data.items || [];
    el.fleetTableBody.innerHTML = "";

    if (items.length === 0) {
      el.fleetEmpty.classList.remove("hidden");
      return;
    }

    el.fleetEmpty.classList.add("hidden");
    for (const row of items) {
      const hbAge = row.heartbeat_age_seconds == null ? "-" : `${Math.round(Number(row.heartbeat_age_seconds))}s`;
      const modelLabel = `${row.vendor || "-"} / ${row.model || "-"}`;

      const tr = document.createElement("tr");
      tr.className = `table-row-clickable ${row.id === state.selectedCpId ? "table-row-active" : ""}`.trim();
      tr.innerHTML = `
        <td><span class="truncate" title="${escapeHtml(row.id)}">${escapeHtml(row.id)}</span></td>
        <td><span class="truncate" title="${escapeHtml(modelLabel)}">${escapeHtml(modelLabel)}</span></td>
        <td>${badgeHtml(row.registration_status)}</td>
        <td>${badgeHtml(row.current_charger_status || row.connection_status)}</td>
        <td>${escapeHtml(row.active_transaction_id ?? "-")}</td>
        <td>${escapeHtml(formatAgo(row.last_heartbeat || row.last_seen_at))}</td>
        <td>${badgeHtml(row.heartbeat_state || "unknown")}<br><small>${escapeHtml(hbAge)}</small></td>
        <td>${badgeHtml(row.websocket_health)}</td>
        <td>${escapeHtml(formatAgo(row.last_meter_value_timestamp))}</td>
        <td>${escapeHtml(row.fault_state || "None")}</td>
      `;
      tr.addEventListener("click", () => {
        setSelectedCp(row.id, { refresh: true });
      });
      el.fleetTableBody.appendChild(tr);
    }
  }

  async function refreshChargePointOverview() {
    if (!state.selectedCpId) {
      el.cpOverviewList.innerHTML = "<li><span>Selected CP</span><span>None</span></li>";
      state.selectedCpDetail = null;
      updateCommandAvailability();
      return;
    }
    const row = await apiGet(`/api/admin/charge-points/${encodeURIComponent(state.selectedCpId)}`);
    state.selectedCpDetail = row;
    const health = row.health || {};
    el.cpOverviewList.innerHTML = `
      <li><span>CP ID</span><span>${escapeHtml(row.cp_id)}</span></li>
      <li><span>Registration</span><span>${badgeHtml(row.registration_status)}</span></li>
      <li><span>Connection</span><span>${badgeHtml(row.online ? "online" : "offline")}</span></li>
      <li><span>Current Status</span><span>${badgeHtml((row.connector_statuses && row.connector_statuses[0] && row.connector_statuses[0].status) || "unknown")}</span></li>
      <li><span>Heartbeat State</span><span>${badgeHtml(health.overall_health_status || "unknown")}</span></li>
      <li><span>Heartbeat Age</span><span>${escapeHtml(health.heartbeat_age_seconds == null ? "-" : `${Math.round(Number(health.heartbeat_age_seconds))}s`)}</span></li>
      <li><span>Expected Interval</span><span>${escapeHtml(health.expected_heartbeat_interval_seconds ?? "-")}s</span></li>
      <li><span>Active Transaction</span><span>${escapeHtml(row.active_transaction_id ?? "-")}</span></li>
      <li><span>Last Message</span><span>${escapeHtml(formatAgo(row.last_message_at))}</span></li>
      <li><span>Reconnects</span><span>${escapeHtml(health.reconnect_count ?? 0)}</span></li>
    `;
    updateCommandAvailability();
  }

  function encodeStatus(status) {
    const map = {
      available: 1,
      preparing: 2,
      charging: 3,
      suspendedev: 4,
      suspendedevse: 5,
      finishing: 6,
      faulted: 7,
      unavailable: 8,
    };
    return map[normalizeStatus(status)] || 0;
  }

  async function refreshTelemetry() {
    if (!state.selectedCpId) {
      setChartData(state.charts.energy, [], []);
      setChartData(state.charts.rate, [], []);
      setChartData(state.charts.status, [], []);
      setChartData(state.charts.heartbeat, [], []);
      setHidden(el.telemetryEnergyEmpty, false);
      setHidden(el.telemetryRateEmpty, false);
      setHidden(el.telemetryStatusEmpty, false);
      setHidden(el.telemetryHeartbeatEmpty, false);
      el.telemetrySamples.textContent = "--";
      el.telemetryStatusCount.textContent = "--";
      el.telemetryHeartbeatCount.textContent = "--";
      el.telemetryAvgRate.textContent = "--";
      return;
    }

    const data = await apiGet(`/api/control/charge-points/${encodeURIComponent(state.selectedCpId)}/telemetry`, {
      range: el.telemetryRange.value,
      measurand: el.telemetryMeasurand.value.trim() || undefined,
    });

    const firstSeries = (data.series || [])[0] || { points: [] };
    const hasEnergyData = (firstSeries.points || []).length > 0;
    setChartData(
      state.charts.energy,
      firstSeries.points.map((p) => new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      firstSeries.points.map((p) => p.v)
    );
    setHidden(el.telemetryEnergyEmpty, hasEnergyData);

    const rate = data.meter_arrival_rate || [];
    const hasRateData = rate.length > 0;
    setChartData(
      state.charts.rate,
      rate.map((p) => new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      rate.map((p) => p.v)
    );
    setHidden(el.telemetryRateEmpty, hasRateData);

    const statusTimeline = data.status_timeline || [];
    const hasStatusData = statusTimeline.length > 0;
    setChartData(
      state.charts.status,
      statusTimeline.map((p) => new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      statusTimeline.map((p) => encodeStatus(p.status))
    );
    setHidden(el.telemetryStatusEmpty, hasStatusData);

    const heartbeat = data.heartbeat_timeline || [];
    const heartbeatHasData = heartbeat.length > 0;
    setChartData(
      state.charts.heartbeat,
      heartbeat.map((p) => new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      heartbeat.map((p) => (String(p.direction).toLowerCase() === "incoming" ? 1 : 2))
    );
    setHidden(el.telemetryHeartbeatEmpty, heartbeatHasData);

    const sampleCount = (data.series || []).reduce((sum, series) => sum + (series.points || []).length, 0);
    const avgRate = rate.length === 0 ? null : rate.reduce((sum, p) => sum + Number(p.v || 0), 0) / rate.length;

    el.telemetrySamples.textContent = String(sampleCount);
    el.telemetryStatusCount.textContent = String(statusTimeline.length);
    el.telemetryHeartbeatCount.textContent = String(heartbeat.length);
    el.telemetryAvgRate.textContent = avgRate == null ? "--" : `${avgRate.toFixed(1)}/min`;
  }

  async function refreshHealth() {
    if (!state.selectedCpId) {
      el.healthHeartbeat.innerHTML = `<li><span>Selected CP</span><span>-</span></li>`;
      el.healthTransport.innerHTML = `<li><span>Selected CP</span><span>-</span></li>`;
      el.healthProtocol.innerHTML = `<li><span>Selected CP</span><span>-</span></li>`;
      el.hbState.textContent = "--";
      el.hbAge.textContent = "--";
      el.hbInterval.textContent = "--";
      el.hbMissed.textContent = "--";
      el.hbDelay.textContent = "--";
      el.hbLatency.textContent = "--";
      setBadge(el.hbStateBadge, "--", "muted");
      setBadge(el.heartbeatGlobalBadge, "Heartbeat: no CP", "muted");
      setPulse("--", "muted");
      setChartData(state.charts.heartbeatIntervals, [], []);
      setHidden(el.healthHeartbeatEmpty, false);
      return;
    }

    const data = await apiGet(`/api/admin/charge-points/${encodeURIComponent(state.selectedCpId)}/health`);
    const hb = data.heartbeat || {};

    const hbState = data.overall_health_status || data.protocol_state || "unknown";
    const hbAge = data.heartbeat_age_seconds;
    const hbExpected = data.expected_heartbeat_interval_seconds;
    const hbMissed = data.missed_heartbeat_count;
    const hbDelay = data.average_heartbeat_delay_seconds;

    el.hbState.textContent = String(hbState).toUpperCase();
    el.hbAge.textContent = hbAge == null ? "--" : `${Math.round(Number(hbAge))}s`;
    el.hbInterval.textContent = hbExpected == null ? "--" : `${hbExpected}s`;
    el.hbMissed.textContent = hbMissed == null ? "--" : String(hbMissed);
    el.hbDelay.textContent = hbDelay == null ? "--" : `${Number(hbDelay).toFixed(2)}s`;
    el.hbLatency.textContent = data.latency_ms == null ? "--" : `${data.latency_ms}ms`;

    setBadge(el.hbStateBadge, `State: ${hbState}`, toneForBadge(hbState));
    setBadge(el.heartbeatGlobalBadge, `Heartbeat: ${hbState}`, toneForBadge(hbState));
    setPulse(hbState, toneForBadge(hbState));

    el.healthHeartbeat.innerHTML = `
      <li><span>Last Heartbeat.req</span><span>${escapeHtml(formatAgo(data.last_heartbeat_req_at))}</span></li>
      <li><span>Last Heartbeat.req (exact)</span><span>${escapeHtml(formatTimestamp(data.last_heartbeat_req_at))}</span></li>
      <li><span>Last Heartbeat.conf</span><span>${escapeHtml(formatAgo(data.last_heartbeat_conf_at))}</span></li>
      <li><span>Last Heartbeat.conf (exact)</span><span>${escapeHtml(formatTimestamp(data.last_heartbeat_conf_at))}</span></li>
      <li><span>Heartbeat Age</span><span>${escapeHtml(hbAge == null ? "-" : `${Math.round(Number(hbAge))} s`)}</span></li>
      <li><span>Expected Interval</span><span>${escapeHtml(hbExpected == null ? "-" : `${hbExpected} s`)}</span></li>
      <li><span>Missed Heartbeats</span><span>${escapeHtml(hbMissed == null ? "-" : hbMissed)}</span></li>
      <li><span>Delay Ratio</span><span>${escapeHtml(data.heartbeat_delay_ratio == null ? "-" : data.heartbeat_delay_ratio)}</span></li>
      <li><span>Average Delay</span><span>${escapeHtml(hbDelay == null ? "-" : `${Number(hbDelay).toFixed(2)} s`)}</span></li>
      <li><span>Latest Delay</span><span>${escapeHtml(data.latest_heartbeat_delay_seconds == null ? "-" : `${Number(data.latest_heartbeat_delay_seconds).toFixed(2)} s`)}</span></li>
    `;

    el.healthTransport.innerHTML = `
      <li><span>WebSocket Connected</span><span>${badgeHtml(data.websocket_connected ? "online" : "disconnected")}</span></li>
      <li><span>Transport State</span><span>${badgeHtml(data.transport_state || "unknown")}</span></li>
      <li><span>Ping Latency</span><span>${escapeHtml(data.latency_ms ?? "-")} ms</span></li>
      <li><span>Reconnect Count</span><span>${escapeHtml(data.reconnect_count ?? 0)}</span></li>
      <li><span>Disconnect Events</span><span>${escapeHtml(data.disconnect_count ?? 0)}</span></li>
    `;

    el.healthProtocol.innerHTML = `
      <li><span>Protocol State</span><span>${badgeHtml(data.protocol_state || hbState)}</span></li>
      <li><span>Boot Status</span><span>${badgeHtml(data.registration_status || "pending")}</span></li>
      <li><span>Last Protocol Exchange</span><span>${escapeHtml(formatAgo(data.last_protocol_exchange_at))}</span></li>
      <li><span>Protocol Activity Age</span><span>${escapeHtml(data.last_protocol_activity_seconds == null ? "-" : `${Math.round(Number(data.last_protocol_activity_seconds))} s`)}</span></li>
      <li><span>Command Timeouts</span><span>${escapeHtml(data.command_timeout_count ?? 0)}</span></li>
      <li><span>Protocol Errors</span><span>${escapeHtml(data.protocol_error_count ?? 0)}</span></li>
      <li><span>Message Failures</span><span>${escapeHtml(data.message_failure_count ?? 0)}</span></li>
    `;

    const intervalTimeline = hb.heartbeat_interval_timeline || [];
    setChartData(
      state.charts.heartbeatIntervals,
      intervalTimeline.map((point) => new Date(point.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      intervalTimeline.map((point) => point.v)
    );
    setHidden(el.healthHeartbeatEmpty, intervalTimeline.length > 0);
  }

  async function refreshTransactions() {
    if (!state.selectedCpId) {
      el.transactionsBody.innerHTML = "";
      el.transactionsEmpty.classList.remove("hidden");
      return;
    }
    const data = await apiGet(`/api/control/charge-points/${encodeURIComponent(state.selectedCpId)}/transactions`);
    const items = data.items || [];
    el.transactionsBody.innerHTML = "";
    if (items.length === 0) {
      el.transactionsEmpty.classList.remove("hidden");
      return;
    }
    el.transactionsEmpty.classList.add("hidden");

    for (const row of items) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(row.ocpp_transaction_id)}</td>
        <td>${badgeHtml(row.status)}</td>
        <td>${escapeHtml(row.connector_id)}</td>
        <td>${escapeHtml(row.energy_delivered ?? "-")}</td>
        <td>${escapeHtml(row.duration_seconds ?? "-")}s</td>
        <td>${escapeHtml(formatAgo(row.started_at))}</td>
        <td>${escapeHtml(row.ended_at ? formatAgo(row.ended_at) : "-")}</td>
        <td>${escapeHtml(row.stop_reason || "-")}</td>
      `;
      el.transactionsBody.appendChild(tr);
    }
  }

  async function sendCommand() {
    if (!state.selectedCpId) {
      el.commandResult.className = "result-box bad";
      el.commandResult.textContent = "Select a charge point first.";
      return;
    }

    const payload = parseCommandPayload();
    if (payload == null) {
      el.commandResult.className = "result-box bad";
      el.commandResult.textContent = "Payload JSON is invalid.";
      return;
    }

    el.commandResult.className = "result-box muted";
    el.commandResult.textContent = "Sending command...";

    try {
      const response = await apiPost("/api/admin/commands/execute", {
        cp_id: state.selectedCpId,
        command: el.commandName.value,
        payload,
      });
      const ok = response.accepted === true;
      el.commandResult.className = `result-box ${ok ? "good" : "bad"}`;
      el.commandResult.textContent = JSON.stringify(response, null, 2);
      try {
        await Promise.all([refreshChargePointOptions(), refreshCommandHistory(), refreshEvents(), refreshHealth(), refreshChargePointOverview()]);
      } catch (refreshErr) {
        console.error(refreshErr);
      }
    } catch (err) {
      el.commandResult.className = "result-box bad";
      el.commandResult.textContent = String(err.message || err);
    }
  }

  async function refreshCommandHistory() {
    const params = { cp_id: state.selectedCpId || undefined, limit: 100 };
    const data = await apiGet("/api/admin/commands/history", params);
    const rows = data.items || [];
    el.commandsHistoryBody.innerHTML = "";

    if (rows.length === 0) {
      el.commandsHistoryBody.innerHTML = `<tr><td colspan="7" class="empty-state">No commands yet.</td></tr>`;
      return;
    }

    for (const row of rows) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(formatAgo(row.started_at || row.timestamp))}</td>
        <td>${escapeHtml(row.cp_id || row.charge_point_id || "-")}</td>
        <td>${escapeHtml(row.command)}</td>
        <td>${escapeHtml(row.payload_summary || "-")}</td>
        <td>${badgeHtml(row.status)}</td>
        <td>${escapeHtml(row.duration_ms ?? "-")} ms</td>
        <td>${escapeHtml(row.error || (row.accepted ? "ok" : "-"))}</td>
      `;
      el.commandsHistoryBody.appendChild(tr);
    }
  }

  async function refreshMessages() {
    const params = {
      charge_point_id: state.selectedCpId || undefined,
      action: el.messageFilterAction.value.trim() || undefined,
      q: el.messageFilterSearch.value.trim() || undefined,
      limit: 250,
    };
    const data = await apiGet("/api/control/messages", params);
    const rows = data.items || [];
    el.messagesBody.innerHTML = "";

    for (const row of rows) {
      const payloadText = row.payload ? JSON.stringify(row.payload, null, 2) : (row.raw || "");
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(formatAgo(row.timestamp))}</td>
        <td>${badgeHtml(row.direction)}</td>
        <td>${escapeHtml(row.message_type || "-")}</td>
        <td><code>${escapeHtml(row.message_id || "-")}</code></td>
        <td>${escapeHtml(row.action || "-")}</td>
        <td>${escapeHtml(row.connector_id ?? "-")}</td>
        <td>${escapeHtml(row.transaction_id ?? "-")}</td>
        <td>${badgeHtml(row.validation_status)}</td>
        <td>
          <details>
            <summary>view</summary>
            <pre class="json-block">${escapeHtml(payloadText)}</pre>
            <button type="button" data-copy="${escapeHtml(payloadText)}">Copy</button>
          </details>
        </td>
      `;
      el.messagesBody.appendChild(tr);
    }

    el.messagesBody.querySelectorAll("button[data-copy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(btn.getAttribute("data-copy") || "");
        } catch (_) {}
      });
    });
  }

  async function refreshEvents() {
    const params = {
      charge_point_id: state.selectedCpId || undefined,
      severity: el.eventFilterSeverity.value || undefined,
      limit: 250,
    };
    const data = await apiGet("/api/control/events", params);
    const items = data.items || [];
    el.eventsList.innerHTML = "";

    if (items.length === 0) {
      el.eventsList.innerHTML = "<li class='warning'>No events yet.</li>";
      return;
    }

    for (const row of items) {
      const li = document.createElement("li");
      li.className = toneForStatus(row.severity || "info");
      li.innerHTML = `
        <div class="event-head">
          <strong>${escapeHtml(row.event_type)}</strong>
          ${badgeHtml(row.severity || "info")}
        </div>
        <small>${escapeHtml(formatAgo(row.timestamp))} | ${escapeHtml(row.charge_point_id || "-")}</small>
        <details class="event-details">
          <summary>Details</summary>
          <pre class="json-block">${escapeHtml(JSON.stringify(row.details || {}, null, 2))}</pre>
        </details>
      `;
      el.eventsList.appendChild(li);
    }
  }

  async function refreshConfig() {
    if (!state.selectedCpId) {
      el.configBody.innerHTML = "";
      el.configResult.className = "result-box muted";
      el.configResult.textContent = "Select a charge point to edit configuration.";
      return;
    }

    const data = await apiGet(`/api/control/charge-points/${encodeURIComponent(state.selectedCpId)}/configuration`);
    el.configBody.innerHTML = "";

    for (const row of data.items || []) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(row.key)}</td>
        <td><input data-config-key="${escapeHtml(row.key)}" value="${escapeHtml(row.value)}" /></td>
        <td>${escapeHtml(formatAgo(row.updated_at))}</td>
        <td><button type="button" data-config-apply="${escapeHtml(row.key)}">Apply</button></td>
      `;
      el.configBody.appendChild(tr);
    }

    el.configBody.querySelectorAll("button[data-config-apply]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.getAttribute("data-config-apply");
        const input = el.configBody.querySelector(`input[data-config-key="${CSS.escape(key)}"]`);
        const value = input ? input.value : "";
        try {
          const resp = await apiPost(`/api/control/charge-points/${encodeURIComponent(state.selectedCpId)}/configuration`, {
            key,
            value,
          });
          el.configResult.className = "result-box good";
          el.configResult.textContent = `Updated ${resp.item.key} at ${resp.item.updated_at}`;
          await Promise.all([refreshEvents(), refreshHealth()]);
        } catch (err) {
          el.configResult.className = "result-box bad";
          el.configResult.textContent = String(err.message || err);
        }
      });
    });
  }

  async function refreshChargePointPanels() {
    updateSelectedCpBadge();
    const results = await Promise.allSettled([
      refreshChargePointOverview(),
      refreshTelemetry(),
      refreshHealth(),
      refreshTransactions(),
      refreshCommandHistory(),
      refreshMessages(),
      refreshEvents(),
      refreshConfig(),
    ]);
    for (const result of results) {
      if (result.status === "rejected") {
        console.error(result.reason);
      }
    }
  }

  async function refreshAll() {
    try {
      await refreshChargePointOptions();
      const fleetResults = await Promise.allSettled([refreshFleetSummary(), refreshFleetTable()]);
      for (const result of fleetResults) {
        if (result.status === "rejected") {
          console.error(result.reason);
        }
      }
      await refreshChargePointPanels();
      setBadge(el.lastRefresh, `Refresh: ${new Date().toLocaleTimeString()}`, "muted");
    } catch (err) {
      console.error(err);
      setBadge(el.lastRefresh, "Refresh: error", "bad");
    }
  }

  function connectStream() {
    if (state.stream) {
      state.stream.close();
    }

    state.stream = new EventSource("/api/control/stream");
    setBadge(el.streamStatus, "Realtime: connecting", "muted");
    state.stream.onopen = () => setBadge(el.streamStatus, "Realtime: live", "good");
    state.stream.onerror = () => setBadge(el.streamStatus, "Realtime: reconnecting", "warn");
    state.stream.onmessage = () => {
      if (state.streamRefreshTimer) {
        clearTimeout(state.streamRefreshTimer);
      }
      state.streamRefreshTimer = setTimeout(() => {
        refreshAll().catch((err) => console.error(err));
      }, 600);
    };
  }

  function bindUi() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchPage(btn.dataset.page));
    });

    document.querySelectorAll("[data-sidebar-toggle]").forEach((btn) => {
      btn.addEventListener("click", toggleSidebar);
    });

    el.applyFilters.addEventListener("click", refreshFleetTable);
    [el.filterSearch, el.filterVendor, el.filterModel].forEach((input) => {
      input.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          refreshFleetTable().catch((err) => console.error(err));
        }
      });
    });
    el.filterStatus.addEventListener("change", () => refreshFleetTable().catch((err) => console.error(err)));

    el.telemetryRange.addEventListener("change", () => refreshTelemetry().catch((err) => console.error(err)));
    el.telemetryMeasurand.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        refreshTelemetry().catch((err) => console.error(err));
      }
    });

    if (el.commandCpSelect) {
      el.commandCpSelect.addEventListener("change", () => {
        setSelectedCp(el.commandCpSelect.value, { refresh: true });
      });
    }

    el.commandPayload.addEventListener("input", parseCommandPayload);
    el.commandName.addEventListener("change", parseCommandPayload);
    el.sendCommand.addEventListener("click", () => sendCommand().catch((err) => console.error(err)));

    el.messageFilterAction.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") refreshMessages().catch((err) => console.error(err));
    });
    el.messageFilterSearch.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") refreshMessages().catch((err) => console.error(err));
    });

    el.eventFilterSeverity.addEventListener("change", () => refreshEvents().catch((err) => console.error(err)));
  }

  function startRefreshLoop() {
    if (state.refreshTimer) clearInterval(state.refreshTimer);
    state.refreshTimer = setInterval(() => {
      refreshAll().catch((err) => console.error(err));
    }, 7000);
  }

  function init() {
    try {
      state.sidebarCollapsed = localStorage.getItem(storageKeys.sidebarCollapsed) === "1";
    } catch (_) {
      state.sidebarCollapsed = false;
    }

    applySidebarState();
    initCharts();
    bindUi();
    parseCommandPayload();
    updateSelectedCpBadge();
    switchPage("fleet");
    refreshAll().catch((err) => console.error(err));
    connectStream();
    startRefreshLoop();
  }

  window.addEventListener("beforeunload", () => {
    if (state.stream) state.stream.close();
    if (state.refreshTimer) clearInterval(state.refreshTimer);
  });

  init();
})();
