// Overview page: #/

import { axis, chart, durationAxis, heatmapLayer, leafletMap, theme, tooltip } from "./charts.js";
import { api, catChip, date, dur, durLabel, empty, esc, fmt, km, stat, t } from "./util.js";

const LOAD_RANGES = { "90d": 90, "6m": 183, "1y": 365, "2y": 730, all: 20000 };
const state = { loadRange: "1y", pcRange: "all", perKg: false, since: "", until: "", heatCat: "", heatPeriod: "all" };
let data = null;

export async function overviewPage(status, extraCards = "") {
  const d = await api("/api/overview");
  data = d;
  const l = d.load;
  const tot = d.totals.total;
  const noFtp = !status.has_ftp
    ? `<p class="notice warn">No FTP set yet: load is estimated from ride duration. <a href="#/settings">Set your FTP</a> for real numbers.</p>` : "";

  const loadCard = l ? `<div class="card"><h2>Today</h2><div class="stats big">
      ${stat(fmt(l.ctl), t("CTL", "Fitness"))}
      ${stat(fmt(l.atl), t("ATL", "Fatigue"))}
      ${stat(`${l.tsb > 0 ? "+" : ""}${fmt(l.tsb)}`, t("TSB", "Form"), formLabel(l.tsb))}
      ${stat(`${l.ramp > 0 ? "+" : ""}${fmt(l.ramp, 1)}`, tip7("Ramp rate"), "fitness change in 7 days")}
    </div>${noFtp}</div>` : "";

  return `<h1>Overview</h1>
    ${loadCard}
    ${extraCards}
    <div class="card">
      <div class="row spread"><h2>Fitness &amp; freshness</h2>${segmented("load-range", LOAD_RANGES, state.loadRange)}</div>
      <div id="load-chart" class="chart" style="height:320px"></div>
    </div>
    <div class="grid-2">
      <div class="card"><h2>Weekly load</h2><p class="muted small">Last 12 weeks — bars: TSS, line: hours</p>
        <div id="weekly-chart" class="chart" style="height:240px"></div></div>
      <div class="card"><h2>Training log</h2><p class="muted small">Last 26 weeks — dot size: TSS, colour: type. Click to open.</p>
        <div id="log-chart" class="chart" style="height:240px"></div></div>
    </div>
    <div class="card">
      <div class="row spread"><h2>Power curve</h2>
        <div class="row tight">${segmented("pc-range", { all: "All time", year: "This year", "90d": "90 days", custom: "Custom" }, state.pcRange)}
          ${segmented("pc-unit", { w: "W", wkg: "W/kg" }, state.perKg ? "wkg" : "w")}</div></div>
      <div id="pc-custom" class="row tight mt-s" ${state.pcRange === "custom" ? "" : "hidden"}>
        <label class="muted small">From <input type="date" id="pc-since" value="${state.since}"></label>
        <label class="muted small">Until <input type="date" id="pc-until" value="${state.until}"></label></div>
      <div id="pc-chart" class="chart" style="height:300px"></div>
      <p class="muted small" id="pc-note"></p>
    </div>
    <div class="grid-2">
      <div class="card"><h2>All rides</h2>
        <div class="stats big">${stat(fmt(tot.rides), "rides")}${stat(km(tot.distance_m, 0), "km")}
          ${stat(fmt(tot.moving_time_s / 3600), "hours")}${stat(fmt(tot.elevation_m), "m climbed")}
          ${stat(fmt(tot.work_kj), t("KJ", "kJ"))}</div>
        ${categoryTable(d.totals.by_category)}</div>
      <div class="card"><h2>Records</h2><div id="records">${empty("Loading…")}</div></div>
    </div>
    <div class="card">
      <div class="row spread"><h2>Heatmap <span class="muted small">all outdoor rides</span></h2>
        <div class="row tight">${segmented("heat-cat", { "": "All", road: "Road", gravel: "Gravel", mtb: "MTB" }, state.heatCat)}
          ${segmented("heat-period", { all: "All time", year: "This year", "12m": "12 months" }, state.heatPeriod)}</div></div>
      <div id="heatmap" class="map heat"></div>
      <p class="muted small" id="heat-note"></p>
    </div>
    ${d.bikes.length ? `<div class="card"><h2>Kilometres per bike</h2><div id="bike-chart" class="chart" style="height:${40 + d.bikes.length * 34}px"></div></div>` : ""}`;
}

const tip7 = (label) => `<abbr title="How much your fitness (CTL) rose or fell in the last 7 days. Above +8 per week is a steep build.">${label}</abbr>`;

function formLabel(tsb) {
  if (tsb > 25) return "very fresh — losing fitness";
  if (tsb > 5) return "fresh — good for a race";
  if (tsb > -10) return "neutral";
  if (tsb > -30) return "productive training";
  return "high fatigue — risk of overreaching";
}

export function segmented(id, options, active) {
  return `<div class="segmented" id="${id}">${Object.entries(options).map(([k, v]) =>
    `<button data-value="${k}" class="${k === active ? "active" : ""}">${typeof v === "number" ? k : v}</button>`).join("")}</div>`;
}

function categoryTable(rows) {
  if (!rows.length) return "";
  return `<table class="rides compact"><thead><tr><th>Type</th><th class="num">Rides</th><th class="num">km</th>
    <th class="num">Hours</th><th class="num">Elev. m</th></tr></thead><tbody>${rows.map((r) => `<tr>
    <td>${catChip(r.category)}</td><td class="num">${fmt(r.rides)}</td><td class="num">${km(r.distance_m, 0)}</td>
    <td class="num">${fmt(r.moving_time_s / 3600)}</td><td class="num">${fmt(r.elevation_m)}</td></tr>`).join("")}</tbody></table>`;
}

// ---------------------------------------------------------------- after render

export async function overviewAfter() {
  const d = data;
  if (!d || !document.getElementById("load-chart")) return;
  const th = theme();
  bindSegmented("load-range", (v) => { state.loadRange = v; loadChart(th); });
  bindSegmented("pc-range", (v) => {
    state.pcRange = v;
    document.getElementById("pc-custom").hidden = v !== "custom";
    pcChart(th);
  });
  bindSegmented("pc-unit", (v) => { state.perKg = v === "wkg"; pcChart(th); });
  for (const id of ["pc-since", "pc-until"]) {
    document.getElementById(id).addEventListener("change", (e) => {
      state[id === "pc-since" ? "since" : "until"] = e.target.value;
      pcChart(th);
    });
  }
  weeklyChart(d.weekly, th);
  logChart(d.log, th);
  if (d.bikes.length) bikeChart(d.bikes, th);
  bindSegmented("heat-cat", (v) => { state.heatCat = v; heatmap(th); });
  bindSegmented("heat-period", (v) => { state.heatPeriod = v; heatmap(th); });
  await Promise.all([loadChart(th), pcChart(th), recordsCard(), heatmap(th)]);
}

export function bindSegmented(id, onChange) {
  const box = document.getElementById(id);
  box?.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    box.querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
    onChange(b.dataset.value);
  }));
}

let loadInstance = null;
async function loadChart(th) {
  const { days } = await api(`/api/load?days=${LOAD_RANGES[state.loadRange]}`);
  if (!days.length) return;
  const x = days.map((r) => r.date);
  const option = {
    grid: { left: 40, right: 12, top: 36, bottom: 30 },
    legend: { top: 0, textStyle: { color: th.muted } },
    tooltip: tooltip({ trigger: "axis", formatter: (ps) => `<strong>${date(ps[0].axisValue)}</strong>` +
      ps.map((p) => `<br>${p.marker}${p.seriesName}: <strong>${fmt(p.value)}</strong>`).join("") }),
    xAxis: axis({ type: "category", data: x, axisLabel: { color: th.muted, formatter: (v) => shortDate(v, days.length) }, splitLine: { show: false } }),
    yAxis: [axis({ type: "value" }),
            { type: "value", show: false, max: Math.max(...days.map((r) => r.tss)) * 2.5 || 1 }],
    series: [
      { name: "Ride TSS", type: "bar", data: days.map((r) => Math.round(r.tss) || null), itemStyle: { color: th.muted, opacity: 0.35 },
        barMaxWidth: 6, yAxisIndex: 1 },
      { name: "Fitness (CTL)", type: "line", data: days.map((r) => +r.ctl.toFixed(1)), showSymbol: false, lineStyle: { color: th.ctl, width: 2 }, itemStyle: { color: th.ctl },
        areaStyle: { color: th.ctl, opacity: 0.08 } },
      { name: "Fatigue (ATL)", type: "line", data: days.map((r) => +r.atl.toFixed(1)), showSymbol: false, lineStyle: { color: th.atl, width: 1.2 }, itemStyle: { color: th.atl } },
      { name: "Form (TSB)", type: "line", data: days.map((r) => +r.tsb.toFixed(1)), showSymbol: false, lineStyle: { color: th.tsb, width: 1 }, itemStyle: { color: th.tsb },
        markLine: { silent: true, symbol: "none", data: [{ yAxis: 0 }], lineStyle: { color: th.border, type: "solid" }, label: { show: false } } },
    ],
  };
  if (loadInstance && !loadInstance.isDisposed()) loadInstance.setOption(option, true);
  else loadInstance = chart("load-chart", option);
}

function shortDate(iso, span) {
  const d = new Date(iso);
  return span > 400 ? d.toLocaleDateString("en-GB", { month: "short", year: "numeric" })
                    : d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function weeklyChart(weeks, th) {
  chart("weekly-chart", {
    grid: { left: 40, right: 40, top: 16, bottom: 28 },
    tooltip: tooltip({ trigger: "axis", formatter: (ps) => {
      const w = weeks[ps[0].dataIndex];
      return `<strong>Week of ${date(w.week)}</strong><br>TSS ${fmt(w.tss)} · ${dur(w.hours * 3600)} · ${km(w.km * 1000, 0)} km · ${w.rides} rides`;
    } }),
    xAxis: axis({ type: "category", data: weeks.map((w) => w.week),
                  axisLabel: { color: th.muted, formatter: (v) => new Date(v).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) } }),
    yAxis: [axis({ type: "value" }), axis({ type: "value", splitLine: { show: false }, axisLabel: { color: th.muted, formatter: "{value} h" } })],
    series: [
      { type: "bar", name: "TSS", data: weeks.map((w) => Math.round(w.tss)), itemStyle: { color: th.accent, borderRadius: [3, 3, 0, 0] }, barMaxWidth: 26 },
      { type: "line", name: "Hours", yAxisIndex: 1, data: weeks.map((w) => +w.hours.toFixed(1)), symbolSize: 5, lineStyle: { color: th.muted }, itemStyle: { color: th.muted } },
    ],
  });
}

function logChart(log, th) {
  const first = new Date(log.first);
  const today = new Date(log.today);
  const nWeeks = Math.round((today - first) / (7 * 864e5)) + 1;
  const weeks = [...Array(nWeeks).keys()].map((i) => new Date(first.getTime() + i * 7 * 864e5).toISOString().slice(0, 10));
  const dayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const points = [];
  for (const [day, rides] of Object.entries(log.days)) {
    const dd = new Date(day);
    const wi = Math.floor((dd - first) / (7 * 864e5));
    const wd = (dd.getDay() + 6) % 7;
    const tss = rides.reduce((a, r) => a + (r.tss || 0), 0);
    const main = rides.reduce((a, r) => ((r.tss || 0) > (a.tss || 0) ? r : a), rides[0]);
    points.push({ value: [wi, wd, tss], rides, itemStyle: { color: th.cat[main.category] || th.muted } });
  }
  const c = chart("log-chart", {
    grid: { left: 36, right: 8, top: 8, bottom: 24 },
    tooltip: tooltip({ trigger: "item", formatter: (p) => {
      const rides = p.data.rides;
      return `<strong>${date(rides[0].day)}</strong>` + rides.map((r) =>
        `<br>${esc(r.name)} · ${km(r.distance_m)} km · TSS ${fmt(r.tss)}`).join("");
    } }),
    xAxis: axis({ type: "category", data: weeks, splitLine: { show: false }, axisLine: { show: false },
                  axisLabel: { color: th.muted, interval: 3, formatter: (v) => new Date(v).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) } }),
    yAxis: axis({ type: "category", data: dayNames, inverse: true, axisLine: { show: false }, splitLine: { show: false } }),
    series: [{ type: "scatter", data: points, symbolSize: (v) => Math.max(5, Math.min(22, 4 + Math.sqrt(v[2]) * 1.5)) }],
  });
  c?.on("click", (p) => { location.hash = `#/ride/${p.data.rides[0].id}`; });
}

let pcInstance = null;
async function pcChart(th) {
  const params = new URLSearchParams();
  const today = new Date();
  if (state.pcRange === "year") params.set("since", `${today.getFullYear()}-01-01`);
  if (state.pcRange === "90d") params.set("since", new Date(today - 90 * 864e5).toISOString().slice(0, 10));
  if (state.pcRange === "custom") {
    if (state.since) params.set("since", state.since);
    if (state.until) params.set("until", new Date(new Date(state.until).getTime() + 864e5).toISOString().slice(0, 10));
  }
  if (state.perKg) params.set("per_kg", "true");
  const { curve } = await api(`/api/power-curve?${params}`);
  const note = document.getElementById("pc-note");
  if (!document.getElementById("pc-chart")) return;
  if (!curve.length) {
    pcInstance?.clear();
    note.textContent = state.perKg ? "No weight known: set your weight in Settings to see W/kg." : "No power data in this period.";
    return;
  }
  note.textContent = "Click a point to open the ride it came from.";
  const unit = state.perKg ? "W/kg" : "W";
  const val = (r) => (state.perKg ? +r.wkg.toFixed(2) : Math.round(r.watts));
  const option = {
    grid: { left: 48, right: 16, top: 16, bottom: 30 },
    tooltip: tooltip({ trigger: "item", formatter: (p) => {
      const r = curve[p.dataIndex];
      return `<strong>${durLabel(r.duration_s)}: ${p.value[1]} ${unit}</strong><br>${esc(r.name)}<br>${date(r.start_date_local)}`;
    } }),
    xAxis: durationAxis(),
    yAxis: axis({ type: "value", name: unit, scale: true }),
    series: [{ type: "line", data: curve.map((r) => [r.duration_s, val(r)]), symbolSize: 7, smooth: 0.2,
               lineStyle: { color: th.watts, width: 2.5 }, itemStyle: { color: th.watts },
               areaStyle: { color: th.watts, opacity: 0.08 } }],
  };
  if (pcInstance && !pcInstance.isDisposed()) pcInstance.setOption(option, true);
  else {
    pcInstance = chart("pc-chart", option);
    pcInstance?.on("click", (p) => { location.hash = `#/ride/${pcInstance.curve[p.dataIndex].id}`; });
  }
  pcInstance.curve = curve;
}

async function recordsCard() {
  const r = await api("/api/records");
  const row = (label, rec, value) => rec ? `<tr><td>${label}</td><td class="num"><strong>${value}</strong></td>
      <td><a href="#/ride/${rec.id}">${esc(rec.name)}</a> <span class="muted small">${date(rec.start_date_local)}</span></td></tr>` : "";
  const power = Object.entries(r.power).map(([d, rec]) => row(`Best ${durLabel(+d)}`, rec, rec ? `${fmt(rec.value)} W` : "")).join("");
  const slot = document.getElementById("records");
  if (!slot) return;
  slot.innerHTML = `<table class="rides compact records"><tbody>
    ${row("Longest ride", r.longest_distance_m, r.longest_distance_m && `${km(r.longest_distance_m.value)} km`)}
    ${row("Longest time", r.longest_moving_time_s, r.longest_moving_time_s && dur(r.longest_moving_time_s.value))}
    ${row("Most climbing", r.most_elevation_m, r.most_elevation_m && `${fmt(r.most_elevation_m.value)} m`)}
    ${row(`Highest ${t("NP")} <span class="muted small">(20 min+)</span>`, r.highest_np, r.highest_np && `${fmt(r.highest_np.value)} W`)}
    ${row(`Highest ${t("TSS")}`, r.highest_tss, r.highest_tss && fmt(r.highest_tss.value))}
    ${row("Most work", r.most_work_kj, r.most_work_kj && `${fmt(r.most_work_kj.value)} kJ`)}
    ${power}
    ${row("Highest heart rate", r.max_hr, r.max_hr && `${fmt(r.max_hr.value)} bpm`)}
  </tbody></table>`;
}

function bikeChart(bikes, th) {
  const rows = [...bikes].reverse();
  chart("bike-chart", {
    grid: { left: 170, right: 90, top: 4, bottom: 4 },
    tooltip: tooltip({ trigger: "item", formatter: (p) => {
      const b = rows[p.dataIndex];
      return `<strong>${esc(b.id)}</strong><br>${km(b.distance_m, 0)} km · ${fmt(b.rides)} rides<br>last ride ${date(b.last_ride)}`;
    } }),
    xAxis: { type: "value", show: false },
    yAxis: axis({ type: "category", data: rows.map((b) => b.id), axisLine: { show: false }, splitLine: { show: false },
                  axisLabel: { color: th.text, width: 160, overflow: "truncate" } }),
    series: [{ type: "bar", barWidth: "60%", data: rows.map((b) => Math.round(b.distance_m / 1000)),
               itemStyle: { color: th.accent, borderRadius: [0, 4, 4, 0] },
               label: { show: true, position: "right", color: th.muted, formatter: (p) => `${fmt(p.value)} km` } }],
  });
}

let heat = null;
async function heatmap(th) {
  const params = new URLSearchParams();
  if (state.heatCat) params.set("category", state.heatCat);
  const now = new Date();
  if (state.heatPeriod === "year") params.set("since", `${now.getFullYear()}-01-01`);
  if (state.heatPeriod === "12m") params.set("since", new Date(now - 365 * 864e5).toISOString().slice(0, 10));
  const { tracks } = await api(`/api/heatmap?${params}`);
  const el = document.getElementById("heatmap");
  if (!el) return;
  if (!heat?.map || !el.contains(heat.map.getContainer())) {
    const map = leafletMap(el, null);
    if (!map) return;
    heat = { map, layer: null };
  }
  heat.layer?.remove();
  document.getElementById("heat-note").textContent = tracks.length ? `${tracks.length} rides` : "No outdoor rides with GPS here.";
  if (!tracks.length) return;
  heat.layer = heatmapLayer(heat.map, tracks, th.hr);
  // Zoom to home: the rides that start near the median start point (holidays far away stay reachable by zooming out).
  const lines = heat.layer.getLayers();
  const starts = lines.map((l) => l.getLatLngs()[0]).filter(Boolean);
  const med = (xs) => xs.sort((a, b) => a - b)[Math.floor(xs.length / 2)];
  const home = L.latLng(med(starts.map((p) => p.lat)), med(starts.map((p) => p.lng)));
  const near = lines.filter((l) => l.getLatLngs()[0]?.distanceTo(home) < 60000);
  const bounds = L.featureGroup(near.length ? near : lines).getBounds();
  heat.map.fitBounds(bounds, { padding: [10, 10] });
}
