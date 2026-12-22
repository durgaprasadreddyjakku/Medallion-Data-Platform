/* Medallion Pipeline Interactive Dashboard (No external CDN dependencies) */
"use strict";

const PALETTE = [
  "#2563eb", // blue
  "#7c3aed", // purple
  "#0d9488", // teal
  "#4f46e5", // indigo
  "#06b6d4", // cyan
  "#8b5cf6", // violet
  "#14b8a6", // bright teal
  "#3b82f6", // sky blue
  "#f59e0b", // amber
  "#ec4899", // pink
];

const state = {
  data: null,
  activeTab: "overview",
  silverView: "sales",
  silverPage: 1,
  silverPageSize: 25,
  silverSort: { key: "date", dir: "desc" },
  rejectView: "invalid",
  rejectPage: 1,
  rejectPageSize: 25,
  selectedLineageId: null,
  selectedFile: null,
};

/* ---------- Formatting & Safety ---------- */
function esc(val) {
  if (val === null || val === undefined) return "";
  return String(val)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtMoney(v) {
  const n = Number(v || 0);
  return "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtInt(v) {
  return Number(v || 0).toLocaleString("en-US");
}

function fmtBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function shortDate(iso) {
  if (!iso) return "";
  const parts = String(iso).split("-");
  if (parts.length === 3) return `${parts[1]}/${parts[2]}`;
  return String(iso);
}

function statusBadge(status) {
  const s = String(status || "UNKNOWN").toUpperCase();
  if (s === "SUCCESS" || s === "STORED" || s === "VALIDATED" || s === "PUBLISHED") {
    return `<span class="chip chip-teal">${esc(s)}</span>`;
  }
  if (s === "FAILED" || s === "CORRUPT") {
    return `<span class="chip chip-rose">${esc(s)}</span>`;
  }
  return `<span class="chip chip-blue">${esc(s)}</span>`;
}

function showAlert(msg, kind = "info") {
  const el = document.getElementById("alertBanner");
  el.className = `alert-banner alert-${kind}`;
  el.innerHTML = `<span>${esc(msg)}</span><button class="btn btn-ghost btn-sm" type="button" id="dismissAlert">Dismiss</button>`;
  el.classList.remove("hidden");
  document.getElementById("dismissAlert")?.addEventListener("click", () => el.classList.add("hidden"));
}

/* ---------- Interactive Tooltip ---------- */
const tooltip = document.getElementById("chartTooltip");
function attachTooltip(node, htmlText) {
  node.style.cursor = "pointer";
  node.addEventListener("mouseenter", (e) => {
    tooltip.innerHTML = htmlText;
    tooltip.classList.remove("hidden");
    positionTooltip(e);
  });
  node.addEventListener("mousemove", positionTooltip);
  node.addEventListener("mouseleave", () => tooltip.classList.add("hidden"));
}
function positionTooltip(e) {
  const pad = 14;
  let x = e.clientX + pad;
  let y = e.clientY + pad;
  if (x + 220 > window.innerWidth) x = e.clientX - 220;
  if (y + 90 > window.innerHeight) y = e.clientY - 80;
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${y}px`;
}

/* ---------- SVG Chart Renderers ---------- */
function renderAreaTrendChart(container, dailySales) {
  if (!dailySales || !dailySales.length) {
    container.innerHTML = `<div class="empty-state">No daily revenue data available yet.</div>`;
    return;
  }
  const W = 680, H = 250;
  const M = { top: 20, right: 20, bottom: 42, left: 66 };
  const iw = W - M.left - M.right;
  const ih = H - M.top - M.bottom;
  const maxVal = Math.max(...dailySales.map((d) => Number(d[1])), 1) * 1.12;
  const n = dailySales.length;

  const xPos = (i) => (n === 1 ? M.left + iw / 2 : M.left + (i / (n - 1)) * iw);
  const yPos = (v) => M.top + ih - (Number(v) / maxVal) * ih;

  const pts = dailySales.map((d, i) => [xPos(i), yPos(d[1]), d]);
  const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${pts[pts.length - 1][0].toFixed(1)},${(M.top + ih).toFixed(1)} L${pts[0][0].toFixed(1)},${(M.top + ih).toFixed(1)} Z`;

  let grid = "";
  for (let i = 0; i <= 4; i++) {
    const val = (maxVal / 4) * i;
    const y = yPos(val);
    grid += `<line x1="${M.left}" y1="${y}" x2="${W - M.right}" y2="${y}" stroke="#e2e8f0" stroke-dasharray="${i === 0 ? "" : "4 4"}"/>`;
    grid += `<text x="${M.left - 10}" y="${y + 4}" text-anchor="end" font-size="11" fill="#64748b">$${Math.round(val).toLocaleString()}</text>`;
  }

  const labelStep = Math.max(1, Math.ceil(n / 8));
  let xLabels = "";
  pts.forEach((p, i) => {
    if (i % labelStep === 0 || i === n - 1) {
      xLabels += `<text x="${p[0]}" y="${H - 16}" text-anchor="middle" font-size="10.5" fill="#64748b">${esc(shortDate(p[2][0]))}</text>`;
    }
  });

  const dots = pts
    .map(
      (p, i) =>
        `<circle class="trend-dot" data-idx="${i}" cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="4.2" fill="#ffffff" stroke="#2563eb" stroke-width="2.4"/>`
    )
    .join("");

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" style="display:block">
      <defs>
        <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#4f46e5" stop-opacity="0.28"/>
          <stop offset="100%" stop-color="#0d9488" stop-opacity="0.02"/>
        </linearGradient>
        <linearGradient id="lineGrad" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="#2563eb"/>
          <stop offset="50%" stop-color="#7c3aed"/>
          <stop offset="100%" stop-color="#0d9488"/>
        </linearGradient>
      </defs>
      ${grid}
      <path d="${areaPath}" fill="url(#areaGrad)"/>
      <path d="${linePath}" fill="none" stroke="url(#lineGrad)" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
      ${dots}
      ${xLabels}
    </svg>`;

  container.querySelectorAll(".trend-dot").forEach((el) => {
    const idx = Number(el.dataset.idx);
    const [dateStr, rev, cnt] = dailySales[idx];
    attachTooltip(el, `<strong>${esc(dateStr)}</strong><br/>Revenue: ${fmtMoney(rev)}<br/>Transactions: ${fmtInt(cnt)}`);
    el.addEventListener("mouseenter", () => el.setAttribute("r", "6.2"));
    el.addEventListener("mouseleave", () => el.setAttribute("r", "4.2"));
  });
}

function renderVerticalBarChart(container, dailySales) {
  if (!dailySales || !dailySales.length) {
    container.innerHTML = `<div class="empty-state">No revenue bar data available.</div>`;
    return;
  }
  const W = 700, H = 260;
  const M = { top: 20, right: 16, bottom: 44, left: 66 };
  const iw = W - M.left - M.right;
  const ih = H - M.top - M.bottom;
  const maxVal = Math.max(...dailySales.map((d) => Number(d[1])), 1) * 1.12;
  const n = dailySales.length;
  const slot = iw / n;
  const bw = Math.max(4, Math.min(28, slot * 0.68));

  let grid = "";
  for (let i = 0; i <= 4; i++) {
    const val = (maxVal / 4) * i;
    const y = M.top + ih - (val / maxVal) * ih;
    grid += `<line x1="${M.left}" y1="${y}" x2="${W - M.right}" y2="${y}" stroke="#e2e8f0" stroke-dasharray="${i === 0 ? "" : "4 4"}"/>`;
    grid += `<text x="${M.left - 10}" y="${y + 4}" text-anchor="end" font-size="11" fill="#64748b">$${Math.round(val).toLocaleString()}</text>`;
  }

  const labelStep = Math.max(1, Math.ceil(n / 10));
  let bars = "";
  dailySales.forEach((d, i) => {
    const val = Number(d[1]);
    const bh = Math.max(2, (val / maxVal) * ih);
    const x = M.left + i * slot + (slot - bw) / 2;
    const y = M.top + ih - bh;
    bars += `<rect class="vbar" data-idx="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="url(#vBarGrad)"/>`;
    if (i % labelStep === 0 || i === n - 1) {
      bars += `<text x="${(x + bw / 2).toFixed(1)}" y="${H - 16}" text-anchor="middle" font-size="10.5" fill="#64748b">${esc(shortDate(d[0]))}</text>`;
    }
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" style="display:block">
      <defs>
        <linearGradient id="vBarGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#2563eb"/>
          <stop offset="100%" stop-color="#0d9488"/>
        </linearGradient>
      </defs>
      ${grid}
      ${bars}
    </svg>`;

  container.querySelectorAll(".vbar").forEach((el) => {
    const [dateStr, rev, cnt] = dailySales[Number(el.dataset.idx)];
    attachTooltip(el, `<strong>${esc(dateStr)}</strong><br/>Revenue: ${fmtMoney(rev)}<br/>Transactions: ${fmtInt(cnt)}`);
  });
}

function renderHorizontalBars(container, items, isCurrency = true, colorStart = "#2563eb", colorEnd = "#7c3aed") {
  if (!items || !items.length) {
    container.innerHTML = `<div class="empty-state">No records available for chart.</div>`;
    return;
  }
  const maxVal = Math.max(...items.map((x) => Number(x.value)), 1);
  const gradId = `hbar-${Math.random().toString(36).slice(2, 8)}`;
  const rows = items
    .map((item, idx) => {
      const pct = Math.max(2, (Number(item.value) / maxVal) * 100);
      const valText = isCurrency ? fmtMoney(item.value) : fmtInt(item.value);
      return `
        <div class="hbar-row" data-idx="${idx}" style="display:grid;grid-template-columns:120px 1fr 92px;gap:10px;align-items:center;margin:9px 0;font-size:12px;">
          <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#334155;font-weight:500" title="${esc(item.label)}">${esc(item.label)}</div>
          <div style="height:11px;background:#eaf0f8;border-radius:99px;overflow:hidden">
            <div style="height:100%;width:${pct.toFixed(1)}%;border-radius:99px;background:linear-gradient(90deg,${colorStart},${colorEnd})"></div>
          </div>
          <div style="text-align:right;font-weight:700;color:#0f172a;font-variant-numeric:tabular-nums">${esc(valText)}</div>
        </div>`;
    })
    .join("");
  container.innerHTML = `<div style="width:100%" id="${gradId}">${rows}</div>`;
  container.querySelectorAll(".hbar-row").forEach((el) => {
    const item = items[Number(el.dataset.idx)];
    const valText = isCurrency ? fmtMoney(item.value) : fmtInt(item.value);
    attachTooltip(el, `<strong>${esc(item.label)}</strong><br/>${esc(item.tooltip || valText)}`);
  });
}

function renderDonutChart(container, items, isCurrency = true) {
  if (!items || !items.length) {
    container.innerHTML = `<div class="empty-state">No distribution data available.</div>`;
    return;
  }
  const total = items.reduce((s, i) => s + Number(i.value || 0), 0) || 1;
  const r = 60, cx = 82, cy = 82, strokeW = 24;
  const circ = 2 * Math.PI * r;
  let offset = 0;

  const slices = items
    .map((item, idx) => {
      const val = Number(item.value || 0);
      const frac = val / total;
      const len = frac * circ;
      const color = PALETTE[idx % PALETTE.length];
      const seg = `<circle class="donut-seg" data-idx="${idx}" cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${color}" stroke-width="${strokeW}" stroke-dasharray="${len.toFixed(2)} ${(circ - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})"/>`;
      offset += len;
      return seg;
    })
    .join("");

  const centerText = isCurrency ? fmtMoney(total).replace(/\.00$/, "") : fmtInt(total);
  const centerLbl = isCurrency ? "Total" : "Records";

  const legend = items
    .slice(0, 7)
    .map((item, idx) => {
      const pct = ((Number(item.value || 0) / total) * 100).toFixed(1);
      const color = PALETTE[idx % PALETTE.length];
      return `
        <div class="legend-row">
          <div class="legend-left">
            <span class="legend-swatch" style="background:${color}"></span>
            <span class="legend-name" title="${esc(item.label)}">${esc(item.label)}</span>
          </div>
          <span class="legend-val">${pct}%</span>
        </div>`;
    })
    .join("");

  container.innerHTML = `
    <div class="donut-wrap">
      <svg viewBox="0 0 164 164" width="164" height="164" style="flex-shrink:0">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#edf2f7" stroke-width="${strokeW}"/>
        ${slices}
        <text x="${cx}" y="${cy - 2}" text-anchor="middle" font-size="13" font-weight="800" fill="#0f172a">${esc(centerText)}</text>
        <text x="${cx}" y="${cy + 14}" text-anchor="middle" font-size="10.5" fill="#64748b">${centerLbl}</text>
      </svg>
      <div class="donut-legend">${legend}</div>
    </div>`;

  container.querySelectorAll(".donut-seg").forEach((el) => {
    const item = items[Number(el.dataset.idx)];
    const pct = ((Number(item.value || 0) / total) * 100).toFixed(1);
    const valStr = isCurrency ? fmtMoney(item.value) : fmtInt(item.value);
    attachTooltip(el, `<strong>${esc(item.label)}</strong><br/>${valStr} (${pct}%)`);
  });
}

/* ---------- Navigation ---------- */
function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${tabName}`));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* ---------- Data Loading ---------- */
async function loadDashboard() {
  try {
    const resp = await fetch("/api/dashboard");
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.error || `HTTP ${resp.status}`);
    }
    const data = await resp.json();
    state.data = data;

    document.getElementById("loadingState").classList.add("hidden");
    renderAll();
    switchTab(state.activeTab);
  } catch (err) {
    document.getElementById("loadingState").innerHTML =
      `<div style="color:#be123c;font-weight:700">Failed to load dashboard: ${esc(err.message)}</div>`;
    showAlert(`Failed to load dashboard data: ${err.message}`, "error");
  }
}

/* ---------- Render All Sections ---------- */
function renderAll() {
  if (!state.data) return;
  const { system, summary, bronze, silver, gold, lineage, rejected } = state.data;

  // Header pills
  const modeBadge = document.getElementById("modeBadge");
  if (system.storage_mode === "aws") {
    modeBadge.className = "badge badge-purple";
    modeBadge.textContent = `AWS S3 · ${system.bucket || "Unconfigured"}`;
  } else {
    modeBadge.className = "badge badge-teal";
    modeBadge.textContent = "LOCAL S3-COMPATIBLE MODE";
  }

  const statusBadgeEl = document.getElementById("pipelineStatusBadge");
  const st = String(summary.latest_status || "IDLE").toUpperCase();
  statusBadgeEl.textContent = st;
  statusBadgeEl.className = `badge ${st === "SUCCESS" ? "badge-teal" : st === "FAILED" ? "badge-rose" : "badge-blue"}`;

  const activeRejCount = (rejected.active_records || []).length;
  document.getElementById("rejectedNavCount").textContent = fmtInt(activeRejCount);
  document.getElementById("footerMeta").textContent = `Bucket: ${system.bucket} · Mode: ${system.storage_mode.toUpperCase()} · ${system.aws.aws_ready ? "AWS credentials ready" : "AWS credentials not configured (local mode active)"}`;

  renderOverview();
  renderBronze();
  renderSilver();
  renderGold();
  renderLineage();
  renderRejected();
}

/* ---------- TAB 1: Overview ---------- */
function renderOverview() {
  const { system, summary, bronze, silver, gold, lineage } = state.data;
  const kpis = gold.kpis;

  // Hero ring & chips
  const qRate = Math.max(0, Math.min(100, Number(summary.data_quality_rate || 0)));
  const circ = 314.16;
  document.getElementById("qualityRingFill").style.strokeDashoffset = (circ - (qRate / 100) * circ).toFixed(2);
  document.getElementById("qualityRingPct").textContent = `${qRate.toFixed(1)}%`;

  document.getElementById("heroLastRun").textContent = `Last run: ${summary.latest_run_time ? fmtDate(summary.latest_run_time) : "None yet"}`;
  const reconciled =
    summary.latest_input_records ===
    summary.latest_valid_records + summary.latest_rejected_records + summary.latest_duplicate_records;
  document.getElementById("heroReconcile").textContent = reconciled
    ? `✓ Counts Reconciled (${fmtInt(summary.latest_input_records)} = ${fmtInt(summary.latest_valid_records)} + ${fmtInt(summary.latest_rejected_records)} + ${fmtInt(summary.latest_duplicate_records)})`
    : "⚠ Check Reconciliation";
  document.getElementById("heroAwsNote").textContent = system.aws.aws_ready
    ? `AWS Connected (${system.aws.region || "default"})`
    : "Local Mode (No AWS credentials required)";

  // KPI Cards
  document.getElementById("kpiRevenue").textContent = fmtMoney(kpis.total_revenue);
  document.getElementById("kpiRevenueSub").textContent = `From ${fmtInt(kpis.transaction_count)} Silver sales rows`;
  document.getElementById("kpiTx").textContent = fmtInt(kpis.transaction_count);
  document.getElementById("kpiAovSub").textContent = `Avg order value: ${fmtMoney(kpis.average_order_value)}`;
  document.getElementById("kpiCustomers").textContent = fmtInt(kpis.customer_record_count);
  document.getElementById("kpiCitiesSub").textContent = `Across ${fmtInt(kpis.unique_cities)} cities`;
  document.getElementById("kpiInput").textContent = fmtInt(summary.latest_input_records);
  document.getElementById("kpiInputSub").textContent = `${fmtInt(Object.keys(summary.latest_by_dataset || {}).length)} active datasets`;
  document.getElementById("kpiDuplicates").textContent = fmtInt(summary.latest_duplicate_records);
  document.getElementById("kpiRejected").textContent = fmtInt(summary.latest_rejected_records);

  // Layer summary cards
  document.getElementById("ovBronzeCount").textContent = fmtInt(bronze.object_count);
  document.getElementById("ovBronzeInput").textContent = fmtInt(summary.latest_input_records);
  document.getElementById("ovSilverValid").textContent = fmtInt(silver.sales_count + silver.customers_count);
  document.getElementById("ovSilverParts").textContent = fmtInt(silver.business_date_partition_count);
  document.getElementById("ovGoldArtifacts").textContent = fmtInt((gold.artifacts || []).length);
  document.getElementById("ovGoldExecs").textContent = fmtInt((lineage.records || []).length);

  // Charts
  document.getElementById("trendBadge").textContent = `${(kpis.daily_sales || []).length} days`;
  renderAreaTrendChart(document.getElementById("chartDailyTrend"), kpis.daily_sales || []);
  renderDonutChart(
    document.getElementById("chartCategoryDonut"),
    (kpis.category_breakdown || []).map((c) => ({ label: c.category, value: c.revenue })),
    true
  );
  renderHorizontalBars(
    document.getElementById("chartCityRevenue"),
    (kpis.city_revenue || []).slice(0, 8).map((c) => ({
      label: c.city,
      value: c.revenue,
      tooltip: `${fmtMoney(c.revenue)} · ${fmtInt(c.transactions)} txns`,
    })),
    true,
    "#0d9488",
    "#2563eb"
  );
  renderHorizontalBars(
    document.getElementById("chartTopCustomers"),
    (kpis.customer_stats || []).slice(0, 8).map((c) => ({
      label: c.customer,
      value: c.total_spent,
      tooltip: `${fmtMoney(c.total_spent)} · ${fmtInt(c.transactions)} orders (${c.city})`,
    })),
    true,
    "#7c3aed",
    "#2563eb"
  );

  // Recent Executions
  const recent = (lineage.records || []).slice(0, 6);
  const el = document.getElementById("overviewExecutionsTable");
  if (!recent.length) {
    el.innerHTML = `<div class="empty-state">No executions recorded yet. Click "Run Sample Pipeline" or upload a dataset.</div>`;
    return;
  }
  el.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th>Execution ID</th><th>Dataset</th><th>Source File</th><th>Status</th>
          <th class="num">Input</th><th class="num">Valid</th><th class="num">Rejected</th><th class="num">Duplicates</th>
          <th>Timestamp</th>
        </tr></thead>
        <tbody>
          ${recent
            .map(
              (r) => `
            <tr class="clickable" data-exec="${esc(r.execution_id)}">
              <td class="mono">${esc(r.execution_id)}</td>
              <td><span class="chip chip-blue">${esc(r.dataset || "—")}</span></td>
              <td class="truncate">${esc(r.source_filename || r.source_key || "—")}</td>
              <td>${statusBadge(r.status)}</td>
              <td class="num">${fmtInt(r.input_record_count)}</td>
              <td class="num">${fmtInt(r.valid_record_count)}</td>
              <td class="num">${fmtInt(r.rejected_record_count)}</td>
              <td class="num">${fmtInt(r.duplicate_record_count)}</td>
              <td>${fmtDate(r.timestamp_utc)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;
  el.querySelectorAll("tr[data-exec]").forEach((tr) => {
    tr.addEventListener("click", () => {
      state.selectedLineageId = tr.dataset.exec;
      switchTab("lineage");
      renderLineage();
    });
  });
}

/* ---------- TAB 2: Bronze ---------- */
function renderBronze() {
  const { bronze, system } = state.data;
  const objs = bronze.objects || [];
  document.getElementById("bronzeModePill").textContent =
    system.storage_mode === "aws" ? `AWS S3: ${system.bucket}` : "Local S3-Compatible Storage";

  const totalBytes = objs.reduce((s, o) => s + Number(o.file_size_bytes || 0), 0);
  const csvCount = objs.filter((o) => o.file_format === "csv").length;
  const jsonCount = objs.filter((o) => o.file_format === "json").length;

  document.getElementById("brObjectCount").textContent = fmtInt(objs.length);
  document.getElementById("brTotalSize").textContent = fmtBytes(totalBytes);
  document.getElementById("brFormatSplit").textContent = `${csvCount} / ${jsonCount}`;
  document.getElementById("brLatestTime").textContent = objs[0] ? fmtDate(objs[0].ingestion_timestamp) : "—";

  const q = (document.getElementById("bronzeSearch").value || "").trim().toLowerCase();
  const filtered = objs.filter((o) =>
    !q ||
    [o.filename, o.dataset, o.execution_id, o.bronze_key, o.file_format].some((v) =>
      String(v || "").toLowerCase().includes(q)
    )
  );

  const el = document.getElementById("bronzeObjectsTable");
  if (!filtered.length) {
    el.innerHTML = `<div class="empty-state">No Bronze objects match your filter.</div>`;
    return;
  }
  el.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th>Source File</th><th>Dataset</th><th>Format</th><th class="num">Size</th>
          <th class="num">Raw Rows</th><th>Execution ID</th><th>Ingestion Time (UTC)</th>
          <th>SHA-256</th><th>Status</th><th>Actions</th>
        </tr></thead>
        <tbody>
          ${filtered
            .map(
              (o) => `
            <tr>
              <td><strong>${esc(o.filename)}</strong><div class="muted small mono truncate">${esc(o.bronze_key)}</div></td>
              <td><span class="chip chip-purple">${esc(o.dataset)}</span></td>
              <td><span class="chip chip-slate">${esc((o.file_format || "").toUpperCase())}</span></td>
              <td class="num">${fmtBytes(o.file_size_bytes)}</td>
              <td class="num">${o.raw_record_count !== null && o.raw_record_count !== undefined ? fmtInt(o.raw_record_count) : "—"}</td>
              <td class="mono">${esc(o.execution_id || "—")}</td>
              <td>${fmtDate(o.ingestion_timestamp)}</td>
              <td class="mono" title="${esc(o.sha256 || "")}">${esc((o.sha256 || "").slice(0, 12) || "—")}…</td>
              <td>${statusBadge(o.status)}</td>
              <td>
                <div class="btn-group">
                  <button class="btn btn-ghost btn-sm btn-br-preview" data-key="${esc(o.bronze_key)}" data-name="${esc(o.filename)}" type="button">Preview</button>
                  <a class="btn btn-ghost btn-sm" href="/api/object/download?key=${encodeURIComponent(o.bronze_key)}">Download</a>
                </div>
              </td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;

  el.querySelectorAll(".btn-br-preview").forEach((btn) => {
    btn.addEventListener("click", () => openBronzePreview(btn.dataset.key, btn.dataset.name));
  });
}

async function openBronzePreview(key, filename) {
  const panel = document.getElementById("bronzePreviewPanel");
  const title = document.getElementById("bronzePreviewTitle");
  const sub = document.getElementById("bronzePreviewSub");
  const tableEl = document.getElementById("bronzePreviewTable");
  panel.classList.remove("hidden");
  title.textContent = `Raw Record Preview · ${filename}`;
  sub.textContent = `Loading ${key}…`;
  tableEl.innerHTML = `<div class="empty-state">Fetching raw records…</div>`;
  try {
    const resp = await fetch(`/api/object/preview?key=${encodeURIComponent(key)}&limit=100`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    sub.textContent = `Showing first ${fmtInt((data.rows || []).length)} of ${fmtInt(data.total_rows || 0)} raw records from ${key}`;
    if (data.rows && data.headers) {
      tableEl.innerHTML = buildGenericTable(data.headers, data.rows);
    } else {
      tableEl.innerHTML = `<div class="empty-state">Non-tabular object format: ${esc(data.format)}</div>`;
    }
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    tableEl.innerHTML = `<div class="empty-state" style="color:#be123c">${esc(err.message)}</div>`;
  }
}

function buildGenericTable(headers, rows) {
  if (!rows || !rows.length) return `<div class="empty-state">No records found.</div>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
        <tbody>
          ${rows
            .map(
              (r) =>
                `<tr>${headers.map((h) => `<td>${esc(r[h] === null || r[h] === undefined ? "" : r[h])}</td>`).join("")}</tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;
}

/* ---------- TAB 3: Silver ---------- */
function renderSilver() {
  const { silver, summary } = state.data;
  const latestByDs = summary.latest_by_dataset || {};

  document.getElementById("svSalesCount").textContent = fmtInt(silver.sales_count);
  document.getElementById("svCustomersCount").textContent = fmtInt(silver.customers_count);
  document.getElementById("svPartitionCount").textContent = fmtInt(silver.business_date_partition_count);

  const salesRatio = Number((latestByDs.sales || {}).missing_value_ratio || 0) * 100;
  const custRatio = Number((latestByDs.customers || {}).missing_value_ratio || 0) * 100;
  document.getElementById("svMissingRatio").textContent = `${Math.max(salesRatio, custRatio).toFixed(2)}%`;

  // Schema cards
  document.getElementById("silverSchemaCards").innerHTML = `
    <div class="schema-box">
      <h4>Sales Schema (CSV / JSON)</h4>
      <ul class="schema-list">
        <li><span>transaction_id</span><span class="chip chip-blue">Required · Unique</span></li>
        <li><span>customer</span><span class="chip chip-blue">Required · Trimmed</span></li>
        <li><span>amount</span><span class="chip chip-teal">Decimal ≥ 0 (2 dp)</span></li>
        <li><span>date</span><span class="chip chip-teal">ISO YYYY-MM-DD</span></li>
        <li><span>category / city / payment_method</span><span class="chip chip-slate">Optional</span></li>
      </ul>
    </div>
    <div class="schema-box">
      <h4>Customers Schema (JSON / CSV)</h4>
      <ul class="schema-list">
        <li><span>customer_id</span><span class="chip chip-blue">Required · Unique</span></li>
        <li><span>customer</span><span class="chip chip-blue">Required · Trimmed</span></li>
        <li><span>city</span><span class="chip chip-purple">Default: Unknown</span></li>
        <li><span>email</span><span class="chip chip-teal">Validated format</span></li>
        <li><span>segment / signup_date</span><span class="chip chip-slate">Optional</span></li>
      </ul>
    </div>`;

  // Quality Gate Bars
  const threshold = 20;
  const barHtml = [
    { name: "Sales Required Fields Missing %", val: salesRatio },
    { name: "Customers Required Fields Missing %", val: custRatio },
  ]
    .map((b) => {
      const w = Math.min(100, (b.val / threshold) * 100);
      return `
        <div class="qbar-item">
          <div class="qbar-head"><span>${esc(b.name)}</span><span>${b.val.toFixed(2)}% / ${threshold}% max</span></div>
          <div class="qbar-track"><div class="qbar-fill ${b.val > 15 ? "warn" : ""}" style="width:${Math.max(2, w).toFixed(1)}%"></div></div>
        </div>`;
    })
    .join("");
  document.getElementById("silverQualityBars").innerHTML =
    barHtml +
    `<p class="muted small" style="margin-top:12px">Both datasets pass the 20% missing-value threshold gate. Invalid rows are routed to <code>rejected/</code> and duplicates are tracked separately.</p>`;

  // Filter dropdown options
  const isSales = state.silverView === "sales";
  const rows = isSales ? silver.sales_records || [] : silver.customer_records || [];
  const filterSel = document.getElementById("silverFilter");
  const prevFilter = filterSel.value;
  if (isSales) {
    const cats = [...new Set(rows.map((r) => r.category || "General"))].sort();
    filterSel.innerHTML = `<option value="">All Categories</option>` + cats.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  } else {
    const cities = [...new Set(rows.map((r) => r.city || "Unknown"))].sort();
    filterSel.innerHTML = `<option value="">All Cities</option>` + cities.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  }
  if ([...filterSel.options].some((o) => o.value === prevFilter)) filterSel.value = prevFilter;

  document.getElementById("silverTableTitle").textContent = isSales
    ? "Validated Silver Sales Records"
    : "Validated Silver Customer Records";
  document.getElementById("silverTableSub").textContent = isSales
    ? `Source: ${silver.latest_sales_key || "—"}`
    : `Source: ${silver.latest_customers_key || "—"}`;

  // Apply search, filter & sort
  const q = (document.getElementById("silverSearch").value || "").trim().toLowerCase();
  const fv = filterSel.value;
  let filtered = rows.filter((r) => {
    if (fv && (isSales ? (r.category || "General") !== fv : (r.city || "Unknown") !== fv)) return false;
    if (!q) return true;
    return Object.values(r).some((v) => String(v || "").toLowerCase().includes(q));
  });

  const headers = rows[0] ? Object.keys(rows[0]) : isSales ? ["transaction_id", "customer", "amount", "date"] : ["customer_id", "customer", "city"];
  const sortKey = headers.includes(state.silverSort.key) ? state.silverSort.key : headers[0];
  filtered.sort((a, b) => {
    const av = a[sortKey] ?? "";
    const bv = b[sortKey] ?? "";
    if (sortKey === "amount") return state.silverSort.dir === "asc" ? Number(av) - Number(bv) : Number(bv) - Number(av);
    return state.silverSort.dir === "asc" ? String(av).localeCompare(String(bv)) : String(bv).localeCompare(String(av));
  });

  const totalPages = Math.max(1, Math.ceil(filtered.length / state.silverPageSize));
  state.silverPage = Math.min(Math.max(1, state.silverPage), totalPages);
  const start = (state.silverPage - 1) * state.silverPageSize;
  const pageRows = filtered.slice(start, start + state.silverPageSize);

  const tblEl = document.getElementById("silverRecordsTable");
  if (!pageRows.length) {
    tblEl.innerHTML = `<div class="empty-state">No validated records match your search.</div>`;
  } else {
    tblEl.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead><tr>
            ${headers
              .map(
                (h) =>
                  `<th class="sortable ${h === "amount" ? "num" : ""}" data-sort="${esc(h)}">${esc(h)} ${
                    sortKey === h ? (state.silverSort.dir === "asc" ? "▲" : "▼") : ""
                  }</th>`
              )
              .join("")}
          </tr></thead>
          <tbody>
            ${pageRows
              .map(
                (r) =>
                  `<tr>${headers
                    .map((h) => {
                      const val = r[h] ?? "";
                      if (h === "amount") return `<td class="num"><strong>${fmtMoney(val)}</strong></td>`;
                      if (h === "category" || h === "segment") return `<td><span class="chip chip-purple">${esc(val)}</span></td>`;
                      if (h === "city") return `<td><span class="chip ${val === "Unknown" ? "chip-amber" : "chip-teal"}">${esc(val)}</span></td>`;
                      return `<td>${esc(val)}</td>`;
                    })
                    .join("")}</tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
    tblEl.querySelectorAll("th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        if (state.silverSort.key === k) {
          state.silverSort.dir = state.silverSort.dir === "asc" ? "desc" : "asc";
        } else {
          state.silverSort = { key: k, dir: k === "amount" || k === "date" ? "desc" : "asc" };
        }
        renderSilver();
      });
    });
  }

  renderPagination(
    document.getElementById("silverPagination"),
    state.silverPage,
    totalPages,
    filtered.length,
    start,
    pageRows.length,
    (p) => {
      state.silverPage = p;
      renderSilver();
    }
  );

  // Partitions Table
  const ptFilter = document.getElementById("partitionTypeFilter").value;
  const parts = (silver.partitions || []).filter((p) => ptFilter === "all" || p.partition_type === ptFilter);
  const pEl = document.getElementById("silverPartitionsTable");
  if (!parts.length) {
    pEl.innerHTML = `<div class="empty-state">No Silver partitions available.</div>`;
  } else {
    pEl.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Dataset</th><th>Partition Type</th><th>Partition Date</th><th class="num">Records</th>
            <th class="num">Size</th><th>Object Path</th><th>Action</th>
          </tr></thead>
          <tbody>
            ${parts
              .slice(0, 60)
              .map(
                (p) => `
              <tr>
                <td><span class="chip chip-blue">${esc(p.dataset)}</span></td>
                <td><span class="chip ${p.partition_type === "business_date" ? "chip-teal" : "chip-slate"}">${esc(p.partition_type)}</span></td>
                <td class="mono">${esc(p.date || "—")}</td>
                <td class="num">${fmtInt(p.record_count)}</td>
                <td class="num">${fmtBytes(p.size_bytes)}</td>
                <td class="mono truncate" title="${esc(p.key)}">${esc(p.key)}</td>
                <td><a class="btn btn-ghost btn-sm" href="/api/object/download?key=${encodeURIComponent(p.key)}">CSV</a></td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  }
}

/* ---------- TAB 4: Gold ---------- */
function renderGold() {
  const { gold } = state.data;
  const kpis = gold.kpis || {};
  const report = gold.executive_report || {};

  document.getElementById("gRevenue").textContent = fmtMoney(kpis.total_revenue);
  document.getElementById("gTx").textContent = fmtInt(kpis.transaction_count);
  document.getElementById("gAov").textContent = fmtMoney(kpis.average_order_value);
  document.getElementById("gSalesCust").textContent = fmtInt(kpis.unique_sales_customers);
  document.getElementById("gCustMaster").textContent = fmtInt(kpis.customer_record_count);
  if (report.peak_day) {
    document.getElementById("gPeakDay").textContent = report.peak_day.date;
    document.getElementById("gPeakDaySub").textContent = `${fmtMoney(report.peak_day.revenue)} (${fmtInt(report.peak_day.transactions)} txns)`;
  } else {
    document.getElementById("gPeakDay").textContent = "—";
    document.getElementById("gPeakDaySub").textContent = "$0.00";
  }

  document.getElementById("execHighlights").innerHTML = (report.highlights || [])
    .map((h) => `<li>${esc(h)}</li>`)
    .join("") || `<li class="muted">Run the pipeline to generate executive highlights.</li>`;

  // Charts
  renderVerticalBarChart(document.getElementById("goldDailyBarChart"), kpis.daily_sales || []);
  renderDonutChart(
    document.getElementById("goldCategoryDonut"),
    (kpis.category_breakdown || []).map((c) => ({ label: c.category, value: c.revenue })),
    true
  );
  renderHorizontalBars(
    document.getElementById("goldCustomerChart"),
    (kpis.customer_stats || []).slice(0, 10).map((c) => ({
      label: c.customer,
      value: c.total_spent,
      tooltip: `${fmtMoney(c.total_spent)} across ${fmtInt(c.transactions)} orders`,
    })),
    true,
    "#7c3aed",
    "#0d9488"
  );
  renderHorizontalBars(
    document.getElementById("goldCityDistChart"),
    (kpis.city_distribution || []).slice(0, 10).map((c) => ({
      label: c.city,
      value: c.count,
      tooltip: `${fmtInt(c.count)} customer profiles`,
    })),
    false,
    "#0d9488",
    "#2563eb"
  );
  renderDonutChart(
    document.getElementById("goldSegmentDonut"),
    (kpis.segment_distribution || []).map((s) => ({ label: s.segment, value: s.count })),
    false
  );

  // Daily Revenue Table
  const daily = kpis.daily_sales || [];
  document.getElementById("goldDailyTable").innerHTML = daily.length
    ? `<div class="table-wrap"><table><thead><tr><th>Business Date</th><th class="num">Revenue</th><th class="num">Transactions</th><th class="num">Avg Order Value</th></tr></thead><tbody>
        ${daily
          .slice()
          .reverse()
          .map(
            ([d, rev, cnt]) =>
              `<tr><td class="mono">${esc(d)}</td><td class="num"><strong>${fmtMoney(rev)}</strong></td><td class="num">${fmtInt(cnt)}</td><td class="num">${fmtMoney(cnt ? rev / cnt : 0)}</td></tr>`
          )
          .join("")}
      </tbody></table></div>`
    : `<div class="empty-state">No daily revenue records available.</div>`;

  // Customer Statistics Table
  const cq = (document.getElementById("goldCustomerSearch").value || "").trim().toLowerCase();
  const cstats = (kpis.customer_stats || []).filter(
    (c) => !cq || [c.customer, c.city, c.segment].some((v) => String(v || "").toLowerCase().includes(cq))
  );
  document.getElementById("goldCustomerTable").innerHTML = cstats.length
    ? `<div class="table-wrap"><table><thead><tr><th>Rank</th><th>Customer</th><th>City</th><th>Segment</th><th class="num">Transactions</th><th class="num">Avg Order Value</th><th class="num">Total Spent</th></tr></thead><tbody>
        ${cstats
          .slice(0, 60)
          .map(
            (c, i) => `
          <tr>
            <td class="muted">#${i + 1}</td>
            <td><strong>${esc(c.customer)}</strong></td>
            <td><span class="chip chip-teal">${esc(c.city)}</span></td>
            <td><span class="chip chip-purple">${esc(c.segment)}</span></td>
            <td class="num">${fmtInt(c.transactions)}</td>
            <td class="num">${fmtMoney(c.avg_order_value)}</td>
            <td class="num"><strong>${fmtMoney(c.total_spent)}</strong></td>
          </tr>`
          )
          .join("")}
      </tbody></table></div>`
    : `<div class="empty-state">No matching customer statistics.</div>`;

  // Category table
  const cats = kpis.category_breakdown || [];
  document.getElementById("goldCategoryTable").innerHTML = cats.length
    ? `<div class="table-wrap"><table><thead><tr><th>Category</th><th class="num">Txns</th><th class="num">Share</th><th class="num">Revenue</th></tr></thead><tbody>
        ${cats
          .map(
            (c) => `<tr><td><strong>${esc(c.category)}</strong></td><td class="num">${fmtInt(c.transactions)}</td><td class="num">${c.share_pct.toFixed(1)}%</td><td class="num"><strong>${fmtMoney(c.revenue)}</strong></td></tr>`
          )
          .join("")}
      </tbody></table></div>`
    : `<div class="empty-state">No category metrics available.</div>`;

  // Gold Artifacts
  const arts = gold.artifacts || [];
  document.getElementById("goldArtifactsTable").innerHTML = arts.length
    ? `<div class="table-wrap"><table><thead><tr><th>Artifact</th><th class="num">Size</th><th>Actions</th></tr></thead><tbody>
        ${arts
          .slice(0, 12)
          .map(
            (a) => `
          <tr>
            <td class="truncate" title="${esc(a.key)}"><strong>${esc(a.filename)}</strong></td>
            <td class="num">${fmtBytes(a.size_bytes)}</td>
            <td>
              ${a.filename.endsWith(".html") ? `<a class="btn btn-ghost btn-sm" target="_blank" href="/api/object/download?key=${encodeURIComponent(a.key)}&inline=1">Open</a> ` : ""}
              <a class="btn btn-ghost btn-sm" href="/api/object/download?key=${encodeURIComponent(a.key)}">Save</a>
            </td>
          </tr>`
          )
          .join("")}
      </tbody></table></div>`
    : `<div class="empty-state">No Gold artifacts generated yet.</div>`;
}

/* ---------- TAB 5: Data Lineage ---------- */
function renderLineage() {
  const { lineage } = state.data;
  const records = lineage.records || [];
  const sel = document.getElementById("lineageRunSelect");

  if (!records.length) {
    sel.innerHTML = `<option value="">No executions available</option>`;
    document.getElementById("lineageSvgWrap").innerHTML = `<div class="empty-state">No lineage records yet.</div>`;
    document.getElementById("lineageStageDetails").innerHTML = "";
    document.getElementById("lineageHistoryTable").innerHTML = `<div class="empty-state">No execution history.</div>`;
    return;
  }

  if (!state.selectedLineageId || !records.some((r) => r.execution_id === state.selectedLineageId)) {
    state.selectedLineageId = records[0].execution_id;
  }

  sel.innerHTML = records
    .map(
      (r) =>
        `<option value="${esc(r.execution_id)}" ${r.execution_id === state.selectedLineageId ? "selected" : ""}>${esc(r.dataset || "unknown")} · ${esc(r.source_filename || "")} · ${esc(r.execution_id)} (${esc(r.status)})</option>`
    )
    .join("");

  const rec = records.find((r) => r.execution_id === state.selectedLineageId) || records[0];
  document.getElementById("lineageGraphSub").textContent = `Execution ${rec.execution_id} · ${fmtDate(rec.timestamp_utc)} · Mode: ${String(rec.storage_mode || "local").toUpperCase()}`;
  const stBadge = document.getElementById("lineageGraphStatus");
  stBadge.textContent = rec.status || "UNKNOWN";
  stBadge.className = `badge ${rec.status === "SUCCESS" ? "badge-teal" : "badge-rose"}`;

  // Draw crisp SVG DAG connecting Source -> Bronze -> Silver -> (Rejected / Duplicates) -> Gold -> Lineage
  const isOk = rec.status === "SUCCESS";
  const nodes = [
    { x: 18, y: 78, w: 155, h: 74, title: "SOURCE FILE", sub: rec.source_filename || "incoming", meta: rec.dataset || "—", color: "#2563eb", bg: "#eff6ff" },
    { x: 215, y: 78, w: 160, h: 74, title: "BRONZE LAYER", sub: "Raw Preserved", meta: `${fmtInt(rec.input_record_count)} input rows`, color: "#d97706", bg: "#fffbeb" },
    { x: 417, y: 78, w: 165, h: 74, title: "SILVER LAYER", sub: "Validated & Clean", meta: `${fmtInt(rec.valid_record_count)} valid rows`, color: "#4f46e5", bg: "#eef2ff" },
    { x: 625, y: 20, w: 165, h: 66, title: "GOLD KPIs", sub: isOk ? "Metrics & Report" : "Skipped on fail", meta: rec.kpi_summary_key ? "Published" : "—", color: "#0d9488", bg: "#f0fdfa" },
    { x: 625, y: 140, w: 165, h: 66, title: "REJECT / AUDIT", sub: `${fmtInt(rec.rejected_record_count)} invalid`, meta: `${fmtInt(rec.duplicate_record_count)} duplicates`, color: "#e11d48", bg: "#fff1f2" },
    { x: 832, y: 78, w: 155, h: 74, title: "LINEAGE LOG", sub: rec.status || "—", meta: rec.lineage_key ? "Audited" : "—", color: "#7c3aed", bg: "#f5f3ff" },
  ];

  const edges = [
    [nodes[0], nodes[1], "#2563eb"],
    [nodes[1], nodes[2], "#d97706"],
    [nodes[2], nodes[3], "#0d9488"],
    [nodes[2], nodes[4], "#e11d48"],
    [nodes[3], nodes[5], "#7c3aed"],
    [nodes[4], nodes[5], "#94a3b8"],
  ];

  const edgeSvg = edges
    .map(([a, b, color]) => {
      const x1 = a.x + a.w, y1 = a.y + a.h / 2;
      const x2 = b.x, y2 = b.y + b.h / 2;
      const mx = (x1 + x2) / 2;
      return `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="${color}" stroke-width="2.4" marker-end="url(#arrowHead)" opacity="0.82"/>`;
    })
    .join("");

  const nodeSvg = nodes
    .map(
      (n) => `
      <g>
        <rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="12" fill="${n.bg}" stroke="${n.color}" stroke-width="2"/>
        <text x="${n.x + 12}" y="${n.y + 22}" font-size="10" font-weight="800" fill="${n.color}" letter-spacing="0.6">${esc(n.title)}</text>
        <text x="${n.x + 12}" y="${n.y + 42}" font-size="12.5" font-weight="700" fill="#0f172a">${esc(String(n.sub).slice(0, 20))}</text>
        <text x="${n.x + 12}" y="${n.y + 59}" font-size="11" fill="#475569">${esc(String(n.meta).slice(0, 22))}</text>
      </g>`
    )
    .join("");

  document.getElementById("lineageSvgWrap").innerHTML = `
    <svg viewBox="0 0 1005 226" width="100%" style="min-width:740px;display:block">
      <defs>
        <marker id="arrowHead" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
          <path d="M0,0 L8,4 L0,8 Z" fill="#64748b"/>
        </marker>
      </defs>
      ${edgeSvg}
      ${nodeSvg}
    </svg>`;

  const details = [
    ["Source Key", rec.source_key],
    ["Bronze Key", rec.bronze_key],
    ["Silver Key", rec.silver_key],
    ["Rejected Key", rec.rejected_key || "None (0 invalid rows)"],
    ["Duplicates Key", rec.duplicates_key || "None (0 duplicates)"],
    ["Gold KPI Summary", rec.kpi_summary_key],
    ["Gold Executive Report", rec.executive_report_key],
    ["Gold HTML Dashboard", rec.dashboard_key],
    ["Missing-Value Ratio", rec.missing_value_ratio !== null && rec.missing_value_ratio !== undefined ? `${(Number(rec.missing_value_ratio) * 100).toFixed(2)}%` : "—"],
    ["Date Partitions", rec.date_partition_count !== null && rec.date_partition_count !== undefined ? fmtInt(rec.date_partition_count) : "—"],
    ["SHA-256 Checksum", rec.sha256 ? `${rec.sha256.slice(0, 24)}…` : "—"],
    ["Error Detail", rec.error ? (typeof rec.error === "object" ? `${rec.error.type}: ${rec.error.message}` : String(rec.error)) : "None"],
  ];
  document.getElementById("lineageStageDetails").innerHTML = details
    .map(([lbl, val]) => `<div class="lineage-detail-card"><div class="lbl">${esc(lbl)}</div><div class="val mono">${esc(val || "—")}</div></div>`)
    .join("");

  // Execution History Table
  const q = (document.getElementById("lineageSearch").value || "").trim().toLowerCase();
  const filtered = records.filter(
    (r) => !q || [r.execution_id, r.source_filename, r.dataset, r.status].some((v) => String(v || "").toLowerCase().includes(q))
  );

  const histEl = document.getElementById("lineageHistoryTable");
  histEl.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th>Execution ID</th><th>Dataset</th><th>Source File</th><th>Status</th>
          <th class="num">Input</th><th class="num">Valid</th><th class="num">Rejected</th><th class="num">Duplicates</th>
          <th class="num">Missing %</th><th>Mode</th><th>Timestamp</th>
        </tr></thead>
        <tbody>
          ${filtered
            .map(
              (r) => `
            <tr class="clickable ${r.execution_id === state.selectedLineageId ? "selected-row" : ""}" data-exec="${esc(r.execution_id)}">
              <td class="mono">${esc(r.execution_id)}</td>
              <td><span class="chip chip-blue">${esc(r.dataset || "—")}</span></td>
              <td class="truncate">${esc(r.source_filename || "—")}</td>
              <td>${statusBadge(r.status)}</td>
              <td class="num">${fmtInt(r.input_record_count)}</td>
              <td class="num">${fmtInt(r.valid_record_count)}</td>
              <td class="num">${fmtInt(r.rejected_record_count)}</td>
              <td class="num">${fmtInt(r.duplicate_record_count)}</td>
              <td class="num">${r.missing_value_ratio !== null && r.missing_value_ratio !== undefined ? `${(Number(r.missing_value_ratio) * 100).toFixed(2)}%` : "—"}</td>
              <td><span class="chip chip-slate">${esc((r.storage_mode || "local").toUpperCase())}</span></td>
              <td>${fmtDate(r.timestamp_utc)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;

  histEl.querySelectorAll("tr[data-exec]").forEach((tr) => {
    tr.addEventListener("click", () => {
      state.selectedLineageId = tr.dataset.exec;
      renderLineage();
    });
  });
}

/* ---------- TAB 6: Rejected Records ---------- */
function renderRejected() {
  const { summary, rejected } = state.data;
  const scope = document.getElementById("rejectedScope").value;
  const dsFilter = document.getElementById("rejectedDatasetFilter").value;
  const q = (document.getElementById("rejectedSearch").value || "").trim().toLowerCase();

  document.getElementById("rjInput").textContent = fmtInt(summary.latest_input_records);
  document.getElementById("rjValid").textContent = fmtInt(summary.latest_valid_records);
  document.getElementById("rjInvalid").textContent = fmtInt(summary.latest_rejected_records);
  document.getElementById("rjDup").textContent = fmtInt(summary.latest_duplicate_records);

  const expected = summary.latest_valid_records + summary.latest_rejected_records + summary.latest_duplicate_records;
  const ok = expected === summary.latest_input_records;
  const rCard = document.getElementById("reconcileCard");
  rCard.className = `reconcile-banner ${ok ? "reconcile-ok" : "reconcile-warn"}`;
  rCard.innerHTML = `
    <span>${ok ? "✓ Exact Data Reconciliation Verified" : "⚠ Reconciliation Mismatch Detected"}:
      Bronze Input (${fmtInt(summary.latest_input_records)}) = Valid Silver (${fmtInt(summary.latest_valid_records)}) + Invalid Rejected (${fmtInt(summary.latest_rejected_records)}) + Duplicates Removed (${fmtInt(summary.latest_duplicate_records)})</span>
    <span class="mono">${ok ? "DIFF: 0" : `DIFF: ${summary.latest_input_records - expected}`}</span>`;

  const isInvalid = state.rejectView === "invalid";
  document.getElementById("rejectedTableTitle").textContent = isInvalid
    ? "Invalid Rejected Records"
    : "Duplicate Records Removed";
  document.getElementById("rejectedTableSub").textContent = isInvalid
    ? "Rows isolated due to schema, data type, date format, or missing required field violations"
    : "Duplicate rows skipped during Silver deduplication (first valid occurrence retained)";

  const sourceList = isInvalid
    ? scope === "latest" ? rejected.active_records || [] : rejected.records || []
    : scope === "latest" ? rejected.active_duplicates || [] : rejected.duplicates || [];

  const filtered = sourceList.filter((item) => {
    if (dsFilter !== "all" && item.dataset !== dsFilter) return false;
    if (!q) return true;
    const blob = JSON.stringify({
      row: item.row_number,
      key: item.key,
      source: item.source_file,
      errors: item.errors,
      reason: item.reason,
      rec: item.record,
    }).toLowerCase();
    return blob.includes(q);
  });

  const totalPages = Math.max(1, Math.ceil(filtered.length / state.rejectPageSize));
  state.rejectPage = Math.min(Math.max(1, state.rejectPage), totalPages);
  const start = (state.rejectPage - 1) * state.rejectPageSize;
  const pageRows = filtered.slice(start, start + state.rejectPageSize);

  const tblEl = document.getElementById("rejectedRecordsTable");
  if (!pageRows.length) {
    tblEl.innerHTML = `<div class="empty-state">No ${isInvalid ? "rejected" : "duplicate"} records match your filters.</div>`;
  } else if (isInvalid) {
    tblEl.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Row #</th><th>Dataset</th><th>Source File</th><th>Record ID</th><th>Customer</th>
            <th>Amount / City</th><th>Date / Email</th><th>Validation Errors</th>
          </tr></thead>
          <tbody>
            ${pageRows
              .map((r) => {
                const rec = r.record || {};
                const idVal = rec.transaction_id !== undefined ? rec.transaction_id : rec.customer_id;
                const col5 = r.dataset === "sales" ? rec.amount : rec.city;
                const col6 = r.dataset === "sales" ? rec.date : rec.email || rec.signup_date;
                const errChips = (r.errors || [])
                  .map((e) => `<span class="chip chip-rose">${esc(e)}</span>`)
                  .join("");
                return `
                  <tr>
                    <td class="mono">${esc(r.row_number)}</td>
                    <td><span class="chip chip-blue">${esc(r.dataset)}</span></td>
                    <td class="truncate">${esc(r.source_file || "—")}</td>
                    <td class="mono">${esc(idVal === null || idVal === undefined || idVal === "" ? "(empty)" : idVal)}</td>
                    <td>${esc(rec.customer === null || rec.customer === undefined || String(rec.customer).trim() === "" ? "(empty)" : rec.customer)}</td>
                    <td class="mono">${esc(col5 === null || col5 === undefined || col5 === "" ? "(empty)" : col5)}</td>
                    <td class="mono">${esc(col6 === null || col6 === undefined || col6 === "" ? "(empty)" : col6)}</td>
                    <td><div class="err-tags">${errChips}</div></td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  } else {
    tblEl.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Row #</th><th>Dataset</th><th>Duplicate Key</th><th>Customer</th>
            <th>Amount / City</th><th>Date</th><th>Source File</th><th>Reason</th>
          </tr></thead>
          <tbody>
            ${pageRows
              .map((r) => {
                const rec = r.record || {};
                return `
                  <tr>
                    <td class="mono">${esc(r.row_number)}</td>
                    <td><span class="chip chip-blue">${esc(r.dataset)}</span></td>
                    <td class="mono"><strong>${esc(r.key)}</strong></td>
                    <td>${esc(rec.customer || "—")}</td>
                    <td class="mono">${esc(r.dataset === "sales" ? fmtMoney(rec.amount) : rec.city || "Unknown")}</td>
                    <td class="mono">${esc(rec.date || rec.signup_date || "—")}</td>
                    <td class="truncate">${esc(r.source_file || "—")}</td>
                    <td><span class="chip chip-amber">${esc(r.reason || "Duplicate key")}</span></td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  renderPagination(
    document.getElementById("rejectedPagination"),
    state.rejectPage,
    totalPages,
    filtered.length,
    start,
    pageRows.length,
    (p) => {
      state.rejectPage = p;
      renderRejected();
    }
  );
}

/* ---------- Pagination Helper ---------- */
function renderPagination(container, page, totalPages, totalRows, startIdx, count, onChange) {
  if (totalRows <= 0) {
    container.innerHTML = "";
    return;
  }
  container.innerHTML = `
    <div>Showing <strong>${startIdx + 1}–${startIdx + count}</strong> of <strong>${fmtInt(totalRows)}</strong> records</div>
    <div class="page-btns">
      <button class="btn btn-ghost btn-sm" type="button" ${page <= 1 ? "disabled" : ""} data-pg="${page - 1}">← Prev</button>
      <span>Page <strong>${page}</strong> of <strong>${totalPages}</strong></span>
      <button class="btn btn-ghost btn-sm" type="button" ${page >= totalPages ? "disabled" : ""} data-pg="${page + 1}">Next →</button>
    </div>`;
  container.querySelectorAll("button[data-pg]").forEach((b) => {
    b.addEventListener("click", () => onChange(Number(b.dataset.pg)));
  });
}

/* ---------- Actions ---------- */
async function runSamplePipeline() {
  const btn = document.getElementById("btnRunSample");
  btn.disabled = true;
  btn.textContent = "Running…";
  try {
    const resp = await fetch("/api/run-sample", { method: "POST" });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || "One or more sample runs failed.");
    }
    showAlert(`Sample pipeline executed cleanly across ${data.results.length} datasets (Bronze → Silver → Gold → Lineage).`, "success");
    await loadDashboard();
  } catch (err) {
    showAlert(`Pipeline run failed: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<svg class="icon" viewBox="0 0 20 20" fill="currentColor"><path d="M6.3 3.7A1 1 0 0 0 4.8 4.5v11a1 1 0 0 0 1.5.8l9.2-5.5a1 1 0 0 0 0-1.7L6.3 3.7Z"/></svg> Run Sample Pipeline`;
  }
}

async function handleFileUpload(e) {
  e.preventDefault();
  if (!state.selectedFile) return;
  const btn = document.getElementById("btnUploadSubmit");
  const resBox = document.getElementById("uploadResult");
  btn.disabled = true;
  btn.textContent = "Processing…";
  resBox.classList.add("hidden");
  try {
    const formData = new FormData();
    formData.append("file", state.selectedFile);
    const resp = await fetch("/api/upload", { method: "POST", body: formData });
    const data = await resp.json();
    if (!resp.ok) {
      const msg = data.pipeline?.error || data.error || `HTTP ${resp.status}`;
      resBox.className = "upload-result error";
      resBox.innerHTML = `<strong>Pipeline Failed:</strong> ${esc(msg)}`;
      resBox.classList.remove("hidden");
      showAlert(`Upload failed validation: ${msg}`, "error");
      await loadDashboard();
      return;
    }
    const sv = data.pipeline.silver;
    resBox.className = "upload-result";
    resBox.innerHTML = `<strong>✓ Pipeline Succeeded (${esc(sv.dataset)})</strong><br/>Input: ${fmtInt(sv.input_record_count)} · Valid: ${fmtInt(sv.valid_record_count)} · Rejected: ${fmtInt(sv.rejected_record_count)} · Duplicates: ${fmtInt(sv.duplicate_record_count)}`;
    resBox.classList.remove("hidden");
    showAlert(`Successfully ingested & processed ${state.selectedFile.name}!`, "success");
    state.selectedFile = null;
    document.getElementById("fileInput").value = "";
    document.getElementById("selectedFileName").classList.add("hidden");
    await loadDashboard();
  } catch (err) {
    resBox.className = "upload-result error";
    resBox.textContent = `Upload error: ${err.message}`;
    resBox.classList.remove("hidden");
  } finally {
    btn.textContent = "Upload & Run Pipeline";
    btn.disabled = !state.selectedFile;
  }
}

/* ---------- Wire Events ---------- */
function wireEvents() {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  document.querySelectorAll("[data-jump]").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.jump));
  });

  document.getElementById("btnRunSample").addEventListener("click", runSamplePipeline);
  document.getElementById("btnRefresh").addEventListener("click", loadDashboard);

  // Bronze
  document.getElementById("bronzeSearch").addEventListener("input", renderBronze);
  document.getElementById("btnCloseBronzePreview").addEventListener("click", () => {
    document.getElementById("bronzePreviewPanel").classList.add("hidden");
  });

  // Silver
  document.querySelectorAll("[data-silver-view]").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-silver-view]").forEach((x) => x.classList.toggle("active", x === b));
      state.silverView = b.dataset.silverView;
      state.silverPage = 1;
      document.getElementById("silverSearch").value = "";
      document.getElementById("silverFilter").value = "";
      renderSilver();
    });
  });
  document.getElementById("silverSearch").addEventListener("input", () => { state.silverPage = 1; renderSilver(); });
  document.getElementById("silverFilter").addEventListener("change", () => { state.silverPage = 1; renderSilver(); });
  document.getElementById("partitionTypeFilter").addEventListener("change", renderSilver);
  document.getElementById("btnDownloadSilver").addEventListener("click", () => {
    const key = state.silverView === "sales" ? state.data?.silver?.latest_sales_key : state.data?.silver?.latest_customers_key;
    if (key) window.location.href = `/api/object/download?key=${encodeURIComponent(key)}`;
  });

  // Gold
  document.getElementById("goldCustomerSearch").addEventListener("input", renderGold);
  document.getElementById("btnOpenGoldReport").addEventListener("click", () => {
    const htmlArt = (state.data?.gold?.artifacts || []).find((a) => a.filename.endsWith(".html"));
    if (htmlArt) window.open(`/api/object/download?key=${encodeURIComponent(htmlArt.key)}&inline=1`, "_blank");
    else showAlert("No HTML executive report found yet.", "info");
  });
  document.getElementById("btnDownloadGoldJson").addEventListener("click", () => {
    const jsonArt = (state.data?.gold?.artifacts || []).find((a) => a.filename.startsWith("executive_report_") && a.filename.endsWith(".json"));
    if (jsonArt) window.location.href = `/api/object/download?key=${encodeURIComponent(jsonArt.key)}`;
    else showAlert("No executive report JSON found yet.", "info");
  });

  // Lineage
  document.getElementById("lineageRunSelect").addEventListener("change", (e) => {
    state.selectedLineageId = e.target.value;
    renderLineage();
  });
  document.getElementById("lineageSearch").addEventListener("input", renderLineage);

  // Rejected
  document.querySelectorAll("[data-reject-view]").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-reject-view]").forEach((x) => x.classList.toggle("active", x === b));
      state.rejectView = b.dataset.rejectView;
      state.rejectPage = 1;
      renderRejected();
    });
  });
  document.getElementById("rejectedScope").addEventListener("change", () => { state.rejectPage = 1; renderRejected(); });
  document.getElementById("rejectedDatasetFilter").addEventListener("change", () => { state.rejectPage = 1; renderRejected(); });
  document.getElementById("rejectedSearch").addEventListener("input", () => { state.rejectPage = 1; renderRejected(); });

  // Upload Dropzone
  const dropZone = document.getElementById("dropZone");
  const fileInput = document.getElementById("fileInput");
  const setFile = (f) => {
    if (!f) return;
    state.selectedFile = f;
    const tag = document.getElementById("selectedFileName");
    tag.textContent = `${f.name} (${fmtBytes(f.size)})`;
    tag.classList.remove("hidden");
    document.getElementById("btnUploadSubmit").disabled = false;
  };
  dropZone.addEventListener("click", () => fileInput.click());
  dropZone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); } });
  dropZone.addEventListener("dragover", (e) => { e.preventDefault(); dropZone.classList.add("dragover"); });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    if (e.dataTransfer.files?.length) setFile(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener("change", () => { if (fileInput.files?.length) setFile(fileInput.files[0]); });
  document.getElementById("uploadForm").addEventListener("submit", handleFileUpload);
}

wireEvents();
loadDashboard();
