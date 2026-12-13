// ECharts / Leaflet helpers: theming and clean-up between pages.

import { clock, css, dur, durLabel, fmt } from "./util.js";

const live = new Set();   // chart instances and maps of the current page

export function dispose() {
  for (const x of live) {
    if (x.dispose) x.dispose(); else x.remove?.();
  }
  live.clear();
}

addEventListener("resize", () => {
  for (const x of live) {
    if (x.resize) x.resize(); else x.invalidateSize?.();
  }
});

export function theme() {
  return {
    text: css("--text"), muted: css("--muted"), border: css("--border"), surface: css("--surface"),
    accent: css("--accent"), watts: css("--c-watts"), hr: css("--c-hr"), cadence: css("--c-cadence"),
    speed: css("--c-speed"), altitude: css("--c-altitude"), temp: css("--c-temp"),
    ctl: css("--c-ctl"), atl: css("--c-atl"), tsb: css("--c-tsb"),
    cat: Object.fromEntries(["road", "gravel", "indoor", "mtb", "other"].map((c) => [c, css(`--cat-${c}`)])),
    zones: [1, 2, 3, 4, 5, 6, 7].map((i) => css(`--z${i}`)),
  };
}

/** Create a chart in element `el` (id or node) with the app's look. */
export function chart(el, option) {
  const node = typeof el === "string" ? document.getElementById(el) : el;
  if (!node || !window.echarts) return null;
  const th = theme();
  const c = echarts.init(node, null, { renderer: "canvas" });
  c.setOption({
    backgroundColor: "transparent",
    textStyle: { color: th.text, fontFamily: getComputedStyle(document.body).fontFamily },
    animationDuration: 300,
    ...option,
  });
  live.add(c);
  return c;
}

/** Axis styling shared by all charts. */
export function axis(extra = {}) {
  const th = theme();
  return {
    axisLine: { lineStyle: { color: th.border } },
    axisTick: { show: false },
    axisLabel: { color: th.muted },
    splitLine: { lineStyle: { color: th.border, type: "dashed" } },
    nameTextStyle: { color: th.muted },
    ...extra,
  };
}

export function tooltip(extra = {}) {
  const th = theme();
  return {
    backgroundColor: th.surface, borderColor: th.border, textStyle: { color: th.text, fontSize: 12 },
    confine: true, ...extra,
  };
}

/** Power-curve style x-axis: log scale with labels at round durations. */
export function durationAxis() {
  return axis({
    type: "log", logBase: 10, min: 1, max: 18000,
    axisLabel: {
      color: theme().muted,
      customValues: [1, 5, 15, 60, 300, 1200, 3600, 18000],
      formatter: (v) => durLabel(v),
    },
    axisTick: { show: false, customValues: [1, 5, 15, 60, 300, 1200, 3600, 18000] },
    splitLine: { show: true, lineStyle: { color: theme().border, type: "dashed" } },
  });
}

export function leafletMap(el, track, { interactive = true } = {}) {
  const node = typeof el === "string" ? document.getElementById(el) : el;
  if (!node || !window.L) return null;
  const map = L.map(node, { scrollWheelZoom: false, zoomControl: interactive, attributionControl: true });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  live.add(map);
  if (track?.length) {
    const line = L.polyline(track, { color: css("--accent"), weight: 4, opacity: 0.9 }).addTo(map);
    map.fitBounds(line.getBounds(), { padding: [16, 16] });
    L.circleMarker(track[0], { radius: 6, color: "#fff", weight: 2, fillColor: "#1f9d55", fillOpacity: 1 }).addTo(map);
    L.circleMarker(track[track.length - 1], { radius: 6, color: "#fff", weight: 2, fillColor: "#d64545", fillOpacity: 1 }).addTo(map);
  } else {
    map.setView([20, 0], 2);
  }
  return map;
}

/** Horizontal bars: time per zone. zones = [{name, seconds, sub?}] */
export function zonesChart(id, zones, th = theme()) {
  const total = zones.reduce((a, z) => a + z.seconds, 0) || 1;
  chart(id, {
    grid: { left: 150, right: 70, top: 4, bottom: 4 },
    tooltip: tooltip({ trigger: "item", formatter: (p) => `${zones[p.dataIndex].name}<br>${zones[p.dataIndex].sub ? zones[p.dataIndex].sub + "<br>" : ""}
      <strong>${zones[p.dataIndex].seconds >= 36000 ? dur(zones[p.dataIndex].seconds) : clock(zones[p.dataIndex].seconds)}</strong> (${fmt(100 * zones[p.dataIndex].seconds / total)} %)` }),
    xAxis: { type: "value", show: false, max: Math.max(...zones.map((z) => z.seconds)) * 1.05 },
    yAxis: axis({ type: "category", inverse: true, data: zones.map((z) => z.name), splitLine: { show: false },
                  axisLine: { show: false }, axisLabel: { color: th.text } }),
    series: [{
      type: "bar", barWidth: "65%",
      data: zones.map((z, i) => ({ value: z.seconds, itemStyle: { color: th.zones[Math.min(i, 6)], borderRadius: [0, 4, 4, 0] } })),
      label: { show: true, position: "right", color: th.muted, formatter: (p) => `${dur(p.value)} · ${fmt(100 * p.value / total)}%` },
    }],
  });
}

/** Decode a Google encoded polyline into [[lat, lng], …]. */
export function decodePolyline(str) {
  const out = [];
  let i = 0, lat = 0, lng = 0;
  while (i < str.length) {
    for (let k = 0; k < 2; k++) {
      let shift = 0, result = 0, b;
      do { b = str.charCodeAt(i++) - 63; result |= (b & 0x1f) << shift; shift += 5; } while (b >= 0x20);
      const d = result & 1 ? ~(result >> 1) : result >> 1;
      if (k === 0) lat += d; else lng += d;
    }
    out.push([lat / 1e5, lng / 1e5]);
  }
  return out;
}

/** All outdoor rides as faint lines: busy roads glow. */
export function heatmapLayer(map, tracks, color) {
  const renderer = L.canvas({ padding: 0.5 });
  const group = L.featureGroup();
  for (const enc of tracks) {
    L.polyline(decodePolyline(enc), { renderer, color, weight: 2, opacity: 0.35, interactive: false }).addTo(group);
  }
  return group.addTo(map);
}
