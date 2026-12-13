// Ride detail page: #/ride/<id>

import { axis, chart, durationAxis, leafletMap, theme, tooltip, zonesChart } from "./charts.js";
import { api, catChip, clock, date, dur, durLabel, empty, esc, fmt, km, longDate, stat, t, TSS_SOURCE } from "./util.js";

const STREAMS = [
  { key: "altitude", label: "Elevation", unit: "m", color: "altitude", area: true },
  { key: "watts", label: "Power", unit: "W", color: "watts" },
  { key: "heartrate", label: "Heart rate", unit: "bpm", color: "hr" },
  { key: "velocity", label: "Speed", unit: "km/h", color: "speed" },
  { key: "cadence", label: "Cadence", unit: "rpm", color: "cadence" },
  { key: "temp", label: "Temperature", unit: "°C", color: "temp" },
];
const BADGE = { best: ["Best ever", "ok"], pr: ["PR at the time", "ok"], year: ["Best of the year so far", "warn"] };

let current = null;   // { id, data, chart, map, marker }
// On touch screens a drag must scroll the page, so selecting is a mode you switch on.
const TOUCH = matchMedia("(pointer: coarse)").matches;

export async function ridePage(id) {
  let d;
  try {
    d = await api(`/api/rides/${id}`);
  } catch (e) {
    current = null;
    return `<p class="crumbs"><a href="#/activities">← Rides</a></p><div class="card">${empty(
      e.message === "Ride not found" ? "This ride doesn’t exist (any more): it may have been deleted." : e.message)}</div>`;
  }
  current = { id, data: d };
  const r = d.ride, m = d.metrics, a = d.athlete;
  const bike = [r.gear_id, [r.brand_name, r.model_name].filter(Boolean).join(" ")].filter(Boolean);
  const strava = r.strava_id ? `<a href="https://www.strava.com/activities/${r.strava_id}" target="_blank" rel="noopener">Strava ↗</a>` : "";
  const hasSeries = !!d.series;
  const ftpNote = !a.ftp && r.has_power
    ? `<p class="notice warn">No FTP set for this date: IF, TSS and power zones need one. <a href="#/settings">Set your FTP</a>.</p>` : "";

  return `
    <p class="crumbs"><a href="#/activities">← Rides</a></p>
    <div class="title-row">
      <div>
        <h1>${esc(r.name || "Ride")}</h1>
        <p class="muted">${longDate(r.start_date_local)} · ${catChip(r.category)}
          ${bike.length ? ` · ${esc(bike[0])}` : ""}${r.device_name ? ` · ${esc(r.device_name)}` : ""}${strava ? ` · ${strava}` : ""}</p>
      </div>
    </div>
    ${r.description ? `<p class="description">${esc(r.description)}</p>` : ""}
    ${ftpNote}
    <div class="card">${keyStats(r, m)}</div>
    ${d.track ? `<div class="card map-card"><div id="map" class="map"></div></div>` : ""}
    ${hasSeries ? `<div class="card">
        <div class="row spread"><h2>Ride data</h2>
          <span class="muted small">${TOUCH ? `<button class="btn small-btn" id="select-mode">Select a part</button>` : "Drag across the chart to select a part"}
            · <button class="linklike" id="reset-zoom">show all</button></span></div>
        <div id="streams" class="chart" style="height:${streamHeight(d.series)}px"></div>
        <div id="range-stats"></div>
      </div>` : `<div class="card">${empty("No recorded data for this ride (e.g. a manual entry): only the totals are known.")}</div>`}
    <div class="grid-2">
      <div class="card"><h2>Power zones</h2>${d.power_zones ? `<div id="pz" class="chart" style="height:250px"></div>`
        : empty(r.has_power ? "Set your FTP in Settings to see power zones." : "No power data for this ride.")}</div>
      <div class="card"><h2>Heart-rate zones</h2>${d.hr_zones ? `<div id="hz" class="chart" style="height:250px"></div>`
        : empty(m.avg_hr ? "Set your LTHR or max HR in Settings to see heart-rate zones." : "No heart-rate data for this ride.")}</div>
    </div>
    ${d.power_curve ? `<div class="grid-2">
      <div class="card"><h2>Power curve</h2><div id="pcurve" class="chart" style="height:280px"></div></div>
      <div class="card"><h2>Best efforts</h2>${effortsTable(d.best_efforts)}</div>
    </div>` : ""}
    ${climbsCard(d.climbs)}
    <div id="matches-slot"></div>
    ${lapsCard(r.laps)}
    ${splitsCard(d.splits)}`;
}

function keyStats(r, m) {
  const num = (v, digits = 0) => (v == null ? "–" : fmt(v, digits));
  const items = [
    stat(km(r.distance_m), "km"),
    stat(dur(r.moving_time_s), "moving time", r.elapsed_time_s > (r.moving_time_s || 0) + 60 ? `${dur(r.elapsed_time_s)} total` : ""),
    stat(num(r.elevation_gain_m), "m climbed"),
    stat(r.distance_m && r.moving_time_s ? fmt(r.distance_m / r.moving_time_s * 3.6, 1) : "–", "km/h avg"),
  ];
  if (m.avg_watts != null) {
    items.push(
      stat(num(m.avg_watts), "W avg", r.max_watts ? `max ${fmt(r.max_watts)}` : ""),
      stat(num(m.np), t("NP", "NP (W)")),
      stat(num(m.intensity_factor, 2), t("IF")),
      stat(num(m.variability_index, 2), t("VI")),
      stat(num(m.work_kj), t("KJ", "kJ")),
      stat(num(m.watts_per_kg, 2), "W/kg avg"),
    );
  }
  items.push(stat(m.tss == null ? "–" : `${fmt(m.tss)}${m.tss_source !== "power" ? "<sup>" + (m.tss_source === "hr" ? "hr" : "est") + "</sup>" : ""}`,
    t("TSS"), m.tss_source ? TSS_SOURCE[m.tss_source] : ""));
  if (m.avg_hr != null) {
    items.push(stat(num(m.avg_hr), "bpm avg", m.max_hr_filtered ? `max ${fmt(m.max_hr_filtered)}` : ""));
    if (m.efficiency_factor != null) items.push(stat(num(m.efficiency_factor, 2), t("EF")));
    if (m.decoupling_pct != null) items.push(stat(`${fmt(m.decoupling_pct, 1)} %`, t("DEC", "Decoupling")));
  }
  if (r.average_cadence) items.push(stat(num(r.average_cadence), "rpm avg"));
  if (r.calories) items.push(stat(num(r.calories), "kcal"));
  return `<div class="stats big">${items.join("")}</div>`;
}

function streamHeight(series) {
  const n = STREAMS.filter((s) => series[s.key]).length;
  return 36 + n * 110;
}

function effortsTable(efforts) {
  if (!efforts?.length) return empty("No power data.");
  return `<table class="rides compact"><thead><tr><th>Duration</th><th class="num">Watts</th><th></th></tr></thead><tbody>${
    efforts.map((e) => `<tr><td>${durLabel(e.duration_s)}</td><td class="num"><strong>${fmt(e.watts)}</strong></td>
      <td>${e.badge ? `<span class="badge ${BADGE[e.badge][1]}">${e.badge === "year" ? `Best of ${e.year} so far` : BADGE[e.badge][0]}</span>` : ""}</td></tr>`).join("")
  }</tbody></table>`;
}

const pct = (g) => (g == null ? "–" : `${fmt(g * 100, 1)} %`);
const ordinal = (n) => { const s = ["th", "st", "nd", "rd"], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); };

function climbsCard(climbs) {
  if (!climbs?.length) return "";
  const rows = climbs.map((c) => `<tr class="clickable" data-start="${c.start_s}" data-len="${c.end_s - c.start_s}">
      <td>${c.seq}</td><td class="num">${km(c.start_dist_m)}</td><td class="num">${km(c.length_m, 2)}</td>
      <td class="num">${fmt(c.gain_m)}</td><td class="num">${pct(c.avg_grade)}</td><td class="num hide-sm">${pct(c.max_grade)}</td>
      <td class="num"><strong>${clock(c.duration_s)}</strong></td><td class="num hide-sm">${fmt(c.vam)}</td>
      <td class="num">${c.avg_watts == null ? "–" : fmt(c.avg_watts)}</td><td class="num hide-sm">${c.wkg == null ? "–" : fmt(c.wkg, 2)}</td>
      <td class="num hide-sm">${c.avg_hr == null ? "–" : fmt(c.avg_hr)}</td>
      <td class="nowrap">${c.passes > 1
        ? `<button class="linklike show-passes" data-id="${c.id}">${c.rank === 1 ? "🏆 fastest" : `${ordinal(c.rank)}`} of ${c.passes}</button>`
        : `<span class="muted small">first time</span>`}</td></tr>
      <tr class="passes-row" id="passes-${c.id}" hidden><td colspan="12"></td></tr>`).join("");
  return `<div class="card"><h2>Climbs</h2>
    <p class="muted small">Detected automatically (at least 300 m, 20 m up and 3 % on average). Click a climb to zoom in;
      “of N” compares with your other passes over the same climb.</p>
    <div class="table-wrap"><table class="rides compact laps"><thead><tr><th>#</th><th class="num">At km</th><th class="num">km</th>
      <th class="num">Gain m</th><th class="num">Avg</th><th class="num hide-sm">Max</th><th class="num">Time</th>
      <th class="num hide-sm">${t("VAM")}</th><th class="num">W</th><th class="num hide-sm">W/kg</th><th class="num hide-sm">HR</th><th>Passes</th></tr></thead>
      <tbody>${rows}</tbody></table></div></div>`;
}

async function showPasses(btn) {
  const row = document.getElementById(`passes-${btn.dataset.id}`);
  if (!row.hidden) { row.hidden = true; return; }
  const { passes } = await api(`/api/climbs/${btn.dataset.id}/passes`);
  const best = passes[0].duration_s;
  row.firstElementChild.innerHTML = `<table class="rides compact passes"><thead><tr><th>#</th><th>Date</th><th>Ride</th>
    <th class="num">Time</th><th class="num">+/-</th><th class="num">W</th><th class="num">HR</th></tr></thead><tbody>${
    passes.map((p, i) => `<tr class="${p.activity_id === current.id ? "this-ride" : ""}"><td>${i + 1}</td><td class="nowrap">${date(p.start_date_local)}</td>
      <td><a href="#/ride/${p.activity_id}">${esc(p.name)}</a></td><td class="num"><strong>${clock(p.duration_s)}</strong></td>
      <td class="num muted">${i ? `+${clock(p.duration_s - best)}` : ""}</td>
      <td class="num">${p.avg_watts == null ? "–" : fmt(p.avg_watts)}</td><td class="num">${p.avg_hr == null ? "–" : fmt(p.avg_hr)}</td></tr>`).join("")
  }</tbody></table>`;
  row.hidden = false;
}

async function loadMatches(th) {
  const slot = document.getElementById("matches-slot");
  const { rides } = await api(`/api/rides/${current.id}/matches`);
  if (!rides.length || !document.getElementById("matches-slot")) return;
  slot.innerHTML = `<div class="card"><h2>Same route <span class="muted small">${rides.length} times</span></h2>
    <p class="muted small">Rides with the same start, finish, distance (±5 %) and course.</p>
    <div id="matches-chart" class="chart" style="height:220px"></div>
    <div class="table-wrap"><table class="rides compact"><thead><tr><th>Date</th><th>Ride</th><th class="num">Time</th>
      <th class="num">km/h</th><th class="num">NP</th><th class="num">Avg HR</th></tr></thead><tbody>${
      [...rides].reverse().map((r) => `<tr class="${r.this ? "this-ride" : ""}"><td class="nowrap">${date(r.start_date_local)}</td>
        <td>${r.this ? `<strong>${esc(r.name)}</strong> <span class="muted small">(this ride)</span>` : `<a href="#/ride/${r.id}">${esc(r.name)}</a>`}</td>
        <td class="num">${dur(r.moving_time_s)}</td><td class="num">${fmt(r.avg_speed_kmh, 1)}</td>
        <td class="num">${r.np == null ? "–" : fmt(r.np)}</td><td class="num">${r.avg_hr == null ? "–" : fmt(r.avg_hr)}</td></tr>`).join("")
    }</tbody></table></div></div>`;
  const x = rides.map((r) => r.start_date_local.slice(0, 10));
  const hasNp = rides.some((r) => r.np != null);
  const c = chart("matches-chart", {
    grid: { left: 44, right: 44, top: 30, bottom: 26 },
    legend: { top: 0, textStyle: { color: th.muted } },
    tooltip: tooltip({ trigger: "axis" }),
    xAxis: axis({ type: "category", data: x, axisLabel: { color: th.muted, formatter: (v) => date(v) } }),
    yAxis: [axis({ type: "value", name: "km/h", scale: true }), axis({ type: "value", name: "W / bpm", scale: true, splitLine: { show: false } })],
    series: [
      { name: "km/h", type: "line", data: rides.map((r) => r.avg_speed_kmh && +r.avg_speed_kmh.toFixed(1)), symbolSize: (v, p) => (rides[p.dataIndex].this ? 12 : 6),
        lineStyle: { color: th.speed }, itemStyle: { color: th.speed } },
      ...(hasNp ? [{ name: "NP", type: "line", yAxisIndex: 1, data: rides.map((r) => r.np && Math.round(r.np)), symbolSize: 5, lineStyle: { color: th.watts, opacity: 0.7 }, itemStyle: { color: th.watts } }] : []),
      { name: "Avg HR", type: "line", yAxisIndex: 1, data: rides.map((r) => r.avg_hr && Math.round(r.avg_hr)), symbolSize: 5, lineStyle: { color: th.hr, opacity: 0.7 }, itemStyle: { color: th.hr } },
    ],
  });
  c?.on("click", (p) => { if (!rides[p.dataIndex].this) location.hash = `#/ride/${rides[p.dataIndex].id}`; });
}

function lapsCard(laps) {
  if (!laps || laps.length < 2) return "";
  const rows = laps.map((l, i) => `<tr class="clickable" data-start="${l.start_offset_s ?? ""}" data-len="${l.elapsed_s ?? ""}">
      <td>${i + 1}</td><td class="num">${km(l.distance_m, 2)}</td><td class="num">${clock(l.moving_s)}</td>
      <td class="num">${l.distance_m && l.moving_s ? fmt(l.distance_m / l.moving_s * 3.6, 1) : "–"}</td>
      <td class="num">${fmt(l.avg_watts)}</td><td class="num">${fmt(l.normalized_watts)}</td>
      <td class="num">${fmt(l.avg_hr)}</td><td class="num hide-sm">${fmt(l.avg_cadence)}</td><td class="num hide-sm">${fmt(l.ascent_m)}</td></tr>`).join("");
  return `<div class="card"><h2>Laps</h2><p class="muted small">Click a lap to zoom in on it.</p>
    <div class="table-wrap"><table class="rides compact laps"><thead><tr><th>#</th><th class="num">km</th><th class="num">Time</th>
    <th class="num">km/h</th><th class="num">Avg W</th><th class="num">NP</th><th class="num">Avg HR</th>
    <th class="num hide-sm">Cadence</th><th class="num hide-sm">Climb m</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
}

function splitsCard(splits) {
  if (!splits?.length) return "";
  const rows = splits.map((s) => `<tr class="clickable" data-start="${s.start}" data-len="${s.end - s.start}">
      <td>${s.km}</td><td class="num">${clock(s.moving_s)}</td><td class="num">${fmt(s.avg_speed_kmh, 1)}</td>
      <td class="num">${fmt(s.avg_watts)}</td><td class="num">${fmt(s.avg_hr)}</td>
      <td class="num">${s.elevation_change_m == null ? "–" : (s.elevation_change_m > 0 ? "+" : "") + fmt(s.elevation_change_m)}</td></tr>`).join("");
  return `<div class="card"><details><summary><h2 class="inline">Splits per km</h2> <span class="muted">(${splits.length})</span></summary>
    <div class="table-wrap"><table class="rides compact laps"><thead><tr><th>km</th><th class="num">Time</th><th class="num">km/h</th>
    <th class="num">Avg W</th><th class="num">Avg HR</th><th class="num">Elev. m</th></tr></thead><tbody>${rows}</tbody></table></div>
    </details></div>`;
}

// ---------------------------------------------------------------- after render: charts and map

export function rideAfter() {
  if (!current) return;
  const { data: d } = current;
  const th = theme();
  if (d.track) {
    current.map = leafletMap("map", d.track);
    current.marker = L.circleMarker([0, 0], { radius: 7, color: "#fff", weight: 2, fillColor: th.accent, fillOpacity: 1 });
  }
  if (d.series) streamsChart(d.series, th);
  if (d.power_zones) zonesChart("pz", d.power_zones.map((z) => ({ ...z, sub: `from ${z.from_w} W` })), th);
  if (d.hr_zones) zonesChart("hz", d.hr_zones.map((z) => ({ ...z, sub: `from ${z.from_bpm} bpm` })), th);
  if (d.power_curve) powerCurveChart(d.power_curve, th);
  document.querySelectorAll("button.show-passes").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); showPasses(b); }));
  loadMatches(th);
  document.querySelectorAll("tr.clickable").forEach((tr) => tr.addEventListener("click", (ev) => {
    if (ev.target.closest("a, button")) return;
    if (tr.dataset.start === "" || !current.chart) return;
    const s = +tr.dataset.start, e = s + (+tr.dataset.len || 0);
    zoomTo(s, e);
    document.getElementById("streams").scrollIntoView({ behavior: "smooth", block: "center" });
  }));
}

function streamsChart(series, th) {
  const shown = STREAMS.filter((s) => series[s.key]);
  const top = 20, rowH = 110, gap = 0;
  const xs = series.t;
  const grids = shown.map((_, i) => ({ left: 56, right: 16, top: top + i * (rowH + gap), height: rowH - 28 }));
  const option = {
    grid: grids,
    tooltip: tooltip({
      trigger: "axis",
      axisPointer: { type: "line", link: [{ xAxisIndex: "all" }] },
      formatter: (ps) => {
        const i = ps[0].dataIndex;
        const dist = series.distance?.[i];
        const head = `<strong>${clock(xs[i])}</strong>${dist != null ? ` · ${fmt(dist, 2)} km` : ""}`;
        return head + ps.map((p) => p.value[1] == null ? "" :
          `<br>${p.marker}${p.seriesName}: <strong>${fmt(p.value[1], p.seriesName === "Speed" ? 1 : 0)}</strong> ${shown[p.seriesIndex].unit}`).join("");
      },
    }),
    axisPointer: { link: [{ xAxisIndex: "all" }], lineStyle: { color: th.muted } },
    xAxis: shown.map((_, i) => axis({
      type: "value", gridIndex: i, min: 0, max: xs[xs.length - 1],
      axisLabel: { show: i === shown.length - 1, color: th.muted, formatter: (v) => clock(v) },
      splitLine: { show: false },
    })),
    yAxis: shown.map((s, i) => axis({
      type: "value", gridIndex: i, name: `${s.label} (${s.unit})`, nameLocation: "end", nameGap: 6,
      nameTextStyle: { color: th.muted, align: "left", padding: [0, 0, 0, -48] },
      scale: s.key !== "watts" && s.key !== "cadence", splitNumber: 2,
    })),
    dataZoom: [{ type: "slider", show: false, xAxisIndex: shown.map((_, i) => i), filterMode: "none" }],
    brush: { xAxisIndex: "all", brushLink: "all", throttleType: "debounce", throttleDelay: 100,
             brushStyle: { color: "rgba(14,138,126,.15)", borderColor: th.accent, borderWidth: 1 },
             outOfBrush: { colorAlpha: 1 } },
    toolbox: { show: false, feature: { brush: { type: ["lineX"] } } },
    series: shown.map((s, i) => ({
      name: s.label, type: "line", xAxisIndex: i, yAxisIndex: i, showSymbol: false, sampling: "lttb",
      lineStyle: { width: 1.2, color: th[s.color] }, itemStyle: { color: th[s.color] },
      areaStyle: s.area ? { color: th[s.color], opacity: 0.25 } : undefined,
      markArea: s.key === "altitude" && current.data.climbs?.length ? {
        silent: true, itemStyle: { color: th.hr, opacity: 0.12 },
        data: current.data.climbs.map((c) => [{ xAxis: c.start_s }, { xAxis: c.end_s }]) } : undefined,
      data: xs.map((x, j) => [x, series[s.key][j]]),
      connectNulls: s.key === "altitude",
    })),
  };
  const c = chart("streams", option);
  current.chart = c;
  // drag across the chart = zoom into that part
  const armBrush = () => c.dispatchAction({ type: "takeGlobalCursor", key: "brush",
                                             brushOption: { brushType: "lineX", brushMode: "single" } });
  const disarm = () => c.dispatchAction({ type: "takeGlobalCursor", key: "brush", brushOption: { brushType: false } });
  const modeBtn = document.getElementById("select-mode");
  if (TOUCH) {
    modeBtn.addEventListener("click", () => {
      const on = !modeBtn.classList.toggle("active");
      modeBtn.textContent = on ? "Select a part" : "Drag to select…";
      if (on) disarm(); else armBrush();
    });
  } else {
    armBrush();
  }
  c.on("brushEnd", (ev) => {
    const range = ev.areas?.[0]?.coordRange;
    c.dispatchAction({ type: "brush", areas: [] });
    if (range && range[1] - range[0] >= 5) zoomTo(range[0], range[1]);
    if (TOUCH) {
      modeBtn.classList.remove("active");
      modeBtn.textContent = "Select a part";
      disarm();
    } else {
      armBrush();
    }
  });
  c.on("datazoom", () => {
    const dz = c.getOption().dataZoom[0];
    const full = xs[xs.length - 1];
    const s = dz.startValue ?? (dz.start / 100) * full, e = dz.endValue ?? (dz.end / 100) * full;
    showRange(s, e, full);
  });
  c.on("updateAxisPointer", (ev) => {
    if (!current.map || !series.latlng) return;
    const x = ev.axesInfo?.[0]?.value;
    if (x == null) return;
    const ll = series.latlng[Math.round(x / series.step)];
    if (ll) current.marker.setLatLng(ll).addTo(current.map);
  });
  c.getZr().on("globalout", () => current.marker?.remove());
  document.getElementById("reset-zoom").addEventListener("click", () => zoomTo(0, xs[xs.length - 1]));
}

function zoomTo(s, e) {
  const n = current.chart.getOption().xAxis.length;
  current.chart.dispatchAction({ type: "dataZoom", dataZoomIndex: 0, startValue: s, endValue: e,
                                 xAxisIndex: [...Array(n).keys()] });
}

let rangeTimer;
function showRange(s, e, full) {
  const slot = document.getElementById("range-stats");
  clearTimeout(rangeTimer);
  if (e - s >= full - 2) {
    slot.innerHTML = "";
    highlightTrack(null);
    return;
  }
  rangeTimer = setTimeout(async () => {
    const r = await api(`/api/rides/${current.id}/range?start=${Math.floor(s)}&end=${Math.ceil(e)}`);
    const items = [
      stat(clock(r.elapsed_s), "duration"),
      r.distance_m != null ? stat(km(r.distance_m, 2), "km") : "",
      r.avg_speed_kmh != null ? stat(fmt(r.avg_speed_kmh, 1), "km/h") : "",
      r.elevation_gain_m != null ? stat(fmt(r.elevation_gain_m), "m climbed",
        r.avg_grade_pct != null ? `${fmt(r.avg_grade_pct, 1)} % avg grade` : "") : "",
      r.avg_watts != null ? stat(fmt(r.avg_watts), "W avg", `max ${fmt(r.max_watts)}`) : "",
      r.np != null ? stat(fmt(r.np), t("NP", "NP (W)")) : "",
      r.intensity_factor != null ? stat(fmt(r.intensity_factor, 2), t("IF")) : "",
      r.watts_per_kg != null ? stat(fmt(r.watts_per_kg, 2), "W/kg") : "",
      r.vam != null && r.elevation_gain_m > 20 ? stat(fmt(r.vam), t("VAM")) : "",
      r.avg_hr != null ? stat(fmt(r.avg_hr), "bpm avg", `max ${fmt(r.max_hr)}`) : "",
      r.avg_cadence != null ? stat(fmt(r.avg_cadence), "rpm") : "",
    ];
    slot.innerHTML = `<div class="selection"><h3>Selection ${clock(r.start)} – ${clock(r.end)}</h3>
      <div class="stats">${items.join("")}</div></div>`;
    highlightTrack(s, e);
  }, 250);
}

function highlightTrack(s, e) {
  const { map, data } = current;
  if (!map) return;
  current.hl?.remove();
  current.hl = null;
  if (s == null || !data.series.latlng) return;
  const step = data.series.step;
  const pts = data.series.latlng.slice(Math.floor(s / step), Math.ceil(e / step) + 1).filter(Boolean);
  if (pts.length > 1) {
    current.hl = L.polyline(pts, { color: theme().watts, weight: 6 }).addTo(map);
    map.fitBounds(current.hl.getBounds(), { padding: [24, 24], maxZoom: 15 });
  }
}

function powerCurveChart(pc, th) {
  const pts = (o) => Object.entries(o).map(([k, v]) => [+k, Math.round(v)]).sort((a, b) => a[0] - b[0]);
  chart("pcurve", {
    grid: { left: 48, right: 16, top: 36, bottom: 30 },
    legend: { top: 0, textStyle: { color: th.muted } },
    tooltip: tooltip({ trigger: "axis", formatter: (ps) => `<strong>${durLabel(ps[0].value[0])}</strong>` +
      ps.map((p) => `<br>${p.marker}${p.seriesName}: <strong>${p.value[1]} W</strong>`).join("") }),
    xAxis: durationAxis(),
    yAxis: axis({ type: "value", name: "W", scale: true }),
    series: [
      { name: "Best ever", type: "line", showSymbol: false, data: pts(pc.best_ever), lineStyle: { color: th.muted, type: "dashed", width: 1.5 }, itemStyle: { color: th.muted } },
      { name: "Best last 90 days", type: "line", showSymbol: false, data: pts(pc.best_90d), lineStyle: { color: th.hr, width: 1.5 }, itemStyle: { color: th.hr } },
      { name: "This ride", type: "line", showSymbol: false, data: pts(pc.ride), lineStyle: { color: th.watts, width: 2.5 }, itemStyle: { color: th.watts },
        areaStyle: { color: th.watts, opacity: 0.08 } },
    ],
  });
}
