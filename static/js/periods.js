// Year & Month page: #/periods?year=2026&month=5

import { axis, chart, durationAxis, theme, tooltip, zonesChart } from "./charts.js";
import { bindSegmented, segmented } from "./overview.js";
import { ridesTable } from "./rides.js";
import { api, CAT_LABEL, durLabel, empty, esc, fmt, km, postJSON, stat } from "./util.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                     "October", "November", "December"];
const METRICS = { distance_km: "Distance", hours: "Time", elevation_m: "Climbing", tss: "TSS" };
const UNIT = { distance_km: "km", hours: "h", elevation_m: "m", tss: "" };
const GOAL_LABEL = { distance_km: "Distance (km)", hours: "Time (hours)", elevation_m: "Climbing (m)" };
const STATUS = { done: ["Achieved", "ok"], on_track: ["On track", "ok"], behind: ["Behind", "warn"],
                 missed: ["Missed", "error"], upcoming: ["Not started", "muted"] };

const state = { metric: "distance_km" };
let data = null, sel = null;

export async function periodsPage(params) {
  const now = new Date();
  const year = +(params.get("year") || now.getFullYear());
  const month = params.get("month") ? +params.get("month") : null;
  sel = { year, month };
  const d = await api(`/api/periods/${year}?${new URLSearchParams({ metric: state.metric, ...(month ? { month } : {}) })}`);
  data = d;
  const years = [...new Set([now.getFullYear(), year, ...d.years])].sort((a, b) => b - a);
  const title = `${month ? MONTH_NAMES[month - 1] + " " : ""}${year}`;
  const cur = d.current.total, prev = d.previous.total;

  const picker = `<div class="card picker">
      <select id="year-select">${years.map((y) => `<option ${y === year ? "selected" : ""}>${y}</option>`).join("")}</select>
      <div class="segmented months">
        <a href="#/periods?year=${year}" class="${month ? "" : "active"}">Whole year</a>
        ${MONTHS.map((m, i) => `<a href="#/periods?year=${year}&month=${i + 1}" class="${month === i + 1 ? "active" : ""}">${m}</a>`).join("")}
      </div>
    </div>`;

  if (!cur.rides && !d.goals.length) {
    return `<h1>${title}</h1>${picker}<div class="card">${empty("No rides in this period.")}</div>${goalsCard(d)}`;
  }

  const cmp = (a, b, digits = 0) => {
    if (!b) return a ? `<span class="delta up">new</span>` : "";
    const pct = ((a - b) / b) * 100;
    if (Math.abs(pct) < 0.5) return `<span class="delta">same</span>`;
    return `<span class="delta ${pct > 0 ? "up" : "down"}">${pct > 0 ? "↑" : "↓"} ${fmt(Math.abs(pct))} %</span>`;
  };
  const was = (v) => `<em>was ${v}</em>`;
  const box = (value, label, a, b, prevText) => `<div><strong>${value}</strong><span>${label} ${cmp(a, b)}</span>${was(prevText)}</div>`;

  return `<h1>${title}${d.to_date ? ` <span class="muted small">so far</span>` : ""}</h1>
    ${picker}
    <div class="card">
      <p class="muted small">Compared with ${esc(d.previous_label)}.</p>
      <div class="stats big">
        ${box(km(cur.distance_m, 0), "km", cur.distance_m, prev.distance_m, km(prev.distance_m, 0))}
        ${box(fmt(cur.moving_time_s / 3600, 1), "hours", cur.moving_time_s, prev.moving_time_s, fmt(prev.moving_time_s / 3600, 1))}
        ${box(fmt(cur.elevation_m), "m climbed", cur.elevation_m, prev.elevation_m, fmt(prev.elevation_m))}
        ${box(fmt(cur.rides), "rides", cur.rides, prev.rides, fmt(prev.rides))}
        ${box(fmt(cur.active_days), "days on the bike", cur.active_days, prev.active_days, fmt(prev.active_days))}
        ${box(fmt(cur.tss), "TSS", cur.tss, prev.tss, fmt(prev.tss))}
        ${box(fmt(cur.work_kj), "kJ", cur.work_kj, prev.work_kj, fmt(prev.work_kj))}
        ${stat(km(cur.avg_distance_m), "km per ride", prev.avg_distance_m ? `was ${km(prev.avg_distance_m)}` : "")}
        ${stat(fmt(cur.avg_speed_kmh, 1), "km/h average", prev.avg_speed_kmh ? `was ${fmt(prev.avg_speed_kmh, 1)}` : "")}
        ${stat(fmt(cur.per_week_km), "km per week", prev.per_week_km ? `was ${fmt(prev.per_week_km)}` : "")}
      </div>
    </div>
    ${goalsCard(d)}
    <div class="card">
      <div class="row spread"><h2>Cumulative ${METRICS[state.metric].toLowerCase()}</h2>
        ${segmented("cum-metric", METRICS, state.metric)}</div>
      <div id="cum-chart" class="chart" style="height:320px"></div>
    </div>
    <div class="grid-2">
      <div class="card"><h2>By type</h2>${d.current.by_category.length > 1
        ? `<div id="cat-chart" class="chart" style="height:240px"></div>` : ""}
        <table class="rides compact"><thead><tr><th>Type</th><th class="num">Rides</th><th class="num">km</th>
        <th class="num">Hours</th><th class="num">Elev. m</th></tr></thead><tbody>${d.current.by_category.map((r) => `<tr>
        <td><span class="chip small"><i class="dot cat-${r.category}"></i>${CAT_LABEL[r.category]}</span></td>
        <td class="num">${fmt(r.rides)}</td><td class="num">${km(r.distance_m, 0)}</td>
        <td class="num">${fmt(r.moving_time_s / 3600, 1)}</td><td class="num">${fmt(r.elevation_m)}</td></tr>`).join("")}</tbody></table>
      </div>
      <div class="card"><h2>Power curve</h2>${d.power_curve.period.length
        ? `<div id="period-pc" class="chart" style="height:280px"></div>` : empty("No power data in this period.")}</div>
    </div>
    <div class="grid-2">
      <div class="card"><h2>Time in power zones</h2>${d.zones.power
        ? `<div id="period-pz" class="chart" style="height:250px"></div>` : empty("Needs power data and an FTP (Settings).")}</div>
      <div class="card"><h2>Time in heart-rate zones</h2>${d.zones.hr
        ? `<div id="period-hz" class="chart" style="height:250px"></div>` : empty("Needs heart-rate data and an LTHR or max HR (Settings).")}</div>
    </div>
    <div class="card"><h2>Rides</h2><div id="period-rides"><p class="muted">Loading…</p></div></div>`;
}

function goalsCard(d) {
  const { year, month } = sel;
  const bars = d.goals.map((g) => {
    const pct = Math.min(100, (100 * g.actual) / g.target);
    const exp = Math.min(100, (100 * g.expected) / g.target);
    const [label, cls] = STATUS[g.status];
    const unit = g.metric === "distance_km" ? "km" : g.metric === "hours" ? "h" : "m";
    const per = g.period_type === "year" ? year : `${MONTH_NAMES[month - 1]}`;
    const extra = g.status === "behind" || g.status === "on_track"
      ? `projected ${fmt(g.projected)} ${unit} · ${fmt(g.remaining_per_week, g.metric === "hours" ? 1 : 0)} ${unit}/week needed` : "";
    return `<div class="goal">
      <div class="row spread"><span><strong>${GOAL_LABEL[g.metric].replace(/ \(.*/, "")}</strong> · ${per}</span>
        <span>${fmt(g.actual)} / ${fmt(g.target)} ${unit} <span class="badge ${cls}">${label}</span></span></div>
      <div class="goalbar"><div style="width:${pct}%" class="${cls}"></div>${g.status === "on_track" || g.status === "behind"
        ? `<i style="left:${exp}%" title="Where you should be today"></i>` : ""}</div>
      ${extra ? `<p class="muted small">${extra}</p>` : ""}</div>`;
  }).join("");
  const existing = (ptype, metric) => d.goals.find((g) => g.period_type === ptype && g.metric === metric)?.target ?? "";
  const inputs = (ptype) => Object.keys(GOAL_LABEL).map((m) =>
    `<label>${GOAL_LABEL[m]} <input type="number" min="0" step="any" data-ptype="${ptype}" data-metric="${m}" value="${existing(ptype, m)}"></label>`).join("");
  return `<div class="card"><h2>Goals</h2>
    ${bars || `<p class="muted">No goals for this period yet.</p>`}
    <details class="mt" ${bars ? "" : "open"}><summary>Set goals</summary>
      <form id="goals-form">
        <h3 class="mt">${year}</h3><div class="form-grid">${inputs("year")}</div>
        ${month ? `<h3 class="mt">${MONTH_NAMES[month - 1]} ${year}</h3><div class="form-grid">${inputs("month")}</div>` : ""}
        <p class="muted small">Leave empty or 0 to remove a goal.</p>
        <button class="btn btn-primary">Save goals</button>
      </form>
    </details></div>`;
}

export function periodsAfter() {
  if (!data) return;
  const th = theme();
  document.getElementById("year-select")?.addEventListener("change", (e) => {
    location.hash = `#/periods?year=${e.target.value}${sel.month ? `&month=${sel.month}` : ""}`;
  });
  document.getElementById("goals-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const { year, month } = sel;
    for (const inp of ev.target.querySelectorAll("input[data-metric]")) {
      const ptype = inp.dataset.ptype;
      const before = data.goals.find((g) => g.period_type === ptype && g.metric === inp.dataset.metric)?.target ?? "";
      if (String(before) === inp.value) continue;
      await postJSON("/api/goals", { period_type: ptype, period: ptype === "year" ? String(year) : `${year}-${String(month).padStart(2, "0")}`,
                                     metric: inp.dataset.metric, target: +inp.value || 0 }, "PUT");
    }
    dispatchEvent(new HashChangeEvent("hashchange"));
  });
  if (!document.getElementById("cum-chart")) return;
  bindSegmented("cum-metric", async (v) => {
    state.metric = v;
    const d = await api(`/api/periods/${sel.year}?${new URLSearchParams({ metric: v, ...(sel.month ? { month: sel.month } : {}) })}`);
    data.cumulative = d.cumulative;
    document.querySelector("#cum-chart").previousElementSibling.querySelector("h2").textContent = `Cumulative ${METRICS[v].toLowerCase()}`;
    cumulativeChart(th, true);
  });
  cumulativeChart(th);
  if (document.getElementById("cat-chart")) catChart(th);
  if (data.power_curve.period.length) periodPowerCurve(th);
  if (data.zones.power) zonesChart("period-pz", data.zones.power);
  if (data.zones.hr) zonesChart("period-hz", data.zones.hr);
  const range = { since: data.since, until: data.until, q: "", category: "", bike: "", sort: "date", desc: true, offset: 0, limit: 25 };
  ridesTable("period-rides", range, { compact: true }).load();
}

let cumInstance = null;
function cumulativeChart(th, update = false) {
  const { series, metric } = data.cumulative;
  const n = series[0].values.length;
  const base = new Date(Date.UTC(sel.year, sel.month ? sel.month - 1 : 0, 1));
  const labels = [...Array(n).keys()].map((i) => new Date(base.getTime() + i * 864e5));
  const unit = UNIT[metric];
  const option = {
    grid: { left: 56, right: 80, top: 16, bottom: 30 },
    tooltip: tooltip({ trigger: "axis", formatter: (ps) => {
      const day = labels[ps[0].dataIndex].toLocaleDateString("en-GB", { day: "numeric", month: "long" });
      return `<strong>${day}</strong>` + ps.filter((p) => p.value != null)
        .map((p) => `<br>${p.marker}${p.seriesName}: <strong>${fmt(p.value)}</strong> ${unit}`).join("");
    } }),
    xAxis: axis({ type: "category", data: labels.map((d) => d.toISOString().slice(0, 10)), boundaryGap: false,
      axisLabel: { color: th.muted, interval: sel.month ? 4 : (i, v) => v.endsWith("-01"),
                   formatter: (v) => sel.month ? String(+v.slice(8)) : MONTHS[+v.slice(5, 7) - 1] } }),
    yAxis: axis({ type: "value", axisLabel: { color: th.muted, formatter: (v) => fmt(v) } }),
    series: series.map((s, i) => ({
      name: String(s.year), type: "line", showSymbol: false, data: s.values,
      lineStyle: i === 0 ? { width: 3, color: th.accent } : { width: 1.2, color: th.muted, opacity: Math.max(0.25, 0.8 - i * 0.1) },
      itemStyle: { color: i === 0 ? th.accent : th.muted },
      endLabel: { show: true, color: i === 0 ? th.text : th.muted, fontWeight: i === 0 ? 600 : 400,
                  formatter: () => `${s.year} · ${fmt(s.total)}` },
      labelLayout: { moveOverlap: "shiftY" },
      z: 10 - i,
    })),
  };
  if (update && cumInstance && !cumInstance.isDisposed()) cumInstance.setOption(option, true);
  else cumInstance = chart("cum-chart", option);
}

function catChart(th) {
  const rows = data.current.by_category;
  chart("cat-chart", {
    tooltip: tooltip({ trigger: "item", formatter: (p) => `${p.name}: <strong>${km(p.value * 1000, 0)} km</strong> (${fmt(p.percent)} %)` }),
    series: [{ type: "pie", radius: ["45%", "72%"], itemStyle: { borderColor: th.surface, borderWidth: 2 },
               label: { color: th.text, formatter: (p) => `${p.name}\n${fmt(p.percent)} %` },
               data: rows.map((r) => ({ name: CAT_LABEL[r.category], value: Math.round(r.distance_m / 1000),
                                        itemStyle: { color: th.cat[r.category] } })) }],
  });
}

function periodPowerCurve(th) {
  const pc = data.power_curve;
  const best = Object.entries(pc.best_ever).map(([k, v]) => [+k, Math.round(v)]).sort((a, b) => a[0] - b[0]);
  const c = chart("period-pc", {
    grid: { left: 48, right: 16, top: 36, bottom: 30 },
    legend: { top: 0, textStyle: { color: th.muted } },
    tooltip: tooltip({ trigger: "axis", formatter: (ps) => `<strong>${durLabel(ps[0].value[0])}</strong>` +
      ps.map((p) => `<br>${p.marker}${p.seriesName}: <strong>${p.value[1]} W</strong>`).join("") }),
    xAxis: durationAxis(),
    yAxis: axis({ type: "value", name: "W", scale: true }),
    series: [
      { name: "Best ever", type: "line", showSymbol: false, data: best, lineStyle: { color: th.muted, type: "dashed" }, itemStyle: { color: th.muted } },
      { name: "This period", type: "line", symbolSize: 5, data: pc.period.map((r) => [r.duration_s, Math.round(r.watts)]),
        lineStyle: { color: th.watts, width: 2.5 }, itemStyle: { color: th.watts }, areaStyle: { color: th.watts, opacity: 0.08 } },
    ],
  });
  c?.on("click", (p) => { if (p.seriesIndex === 1) location.hash = `#/ride/${pc.period[p.dataIndex].id}`; });
}
