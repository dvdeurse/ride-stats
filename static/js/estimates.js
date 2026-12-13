// Estimates of FTP / CP / W', max HR and LTHR: card on the Overview, history chart in Settings.

import { axis, chart, theme, tooltip } from "./charts.js";
import { api, date, durLabel, esc, fmt, postJSON, stat, t } from "./util.js";

const CONF = { high: ["High confidence", "ok"], medium: ["Medium confidence", "warn"], low: ["Low confidence", "error"] };
const FIELD = { ftp: ["FTP", "W"], lthr: ["LTHR", "bpm"], max_hr: ["max HR", "bpm"] };

const badge = (c) => (c ? `<span class="badge ${CONF[c][1]}" title="${CONF[c][0]}">${CONF[c][0].split(" ")[0]}</span>` : "");
const rideLink = (r) => `<a href="#/ride/${r.id}">${esc(r.name)}</a> <span class="muted small">${date(r.date)}</span>`;

export async function estimatesCard() {
  const e = await api("/api/estimates");
  if (!e.eftp && !e.max_hr && !e.lthr) return "";
  const today = new Date().toISOString().slice(0, 10);
  const suggestions = e.suggestions.map((s) => {
    const [label, unit] = FIELD[s.field];
    return `<div class="suggestion"><span>Estimated ${label} is <strong>${s.value} ${unit}</strong>${s.current
      ? ` — you have ${s.current} ${unit} set` : " — you have none set yet"}.</span>
      <button class="btn btn-primary small-btn apply-estimate" data-field="${s.field}" data-value="${s.value}" data-date="${today}">
        Use ${s.value} ${unit} from today</button></div>`;
  }).join("");
  const effortRows = (e.eftp?.efforts || []).map((x) => `<tr><td>${durLabel(x.duration_s)}</td>
      <td class="num"><strong>${fmt(x.watts)} W</strong></td><td>${rideLink(x.ride)}</td></tr>`).join("");
  const hrRows = [
    ...(e.max_hr?.rides || []).map((x, i) => `<tr><td>${i === 0 ? "Max HR" : ""}</td><td class="num">${fmt(x.bpm)} bpm</td><td>${rideLink(x.ride)}</td></tr>`),
    ...(e.lthr?.efforts || []).map((x) => `<tr><td>Best ${durLabel(x.duration_s)} HR</td><td class="num">${fmt(x.bpm)} bpm</td><td>${rideLink(x.ride)}</td></tr>`),
  ].join("");
  return `<div class="card" id="estimates-card">
    <h2>Estimates <span class="muted small">from your rides of the last 90 days</span></h2>
    <div class="stats big">
      ${e.eftp ? stat(`${fmt(e.eftp.value)} W`, `${t("FTP", "eFTP")} ${badge(e.eftp.confidence)}`, esc(e.eftp.reason)) : ""}
      ${e.cp ? stat(`${fmt(e.cp.value)} W`, t("CP")) : ""}
      ${e.w_prime ? stat(`${fmt(e.w_prime.value / 1000, 1)} kJ`, t("WP", "W′")) : ""}
      ${e.ftp_20min ? stat(`${fmt(e.ftp_20min.value)} W`, "95 % of best 20 min") : ""}
      ${e.max_hr ? stat(`${fmt(e.max_hr.value)} bpm`, `Max HR ${badge(e.max_hr.confidence)}`, esc(e.max_hr.reason)) : ""}
      ${e.lthr ? stat(`${fmt(e.lthr.value)} bpm`, `${t("LTHR")} ${badge(e.lthr.confidence)}`, esc(e.lthr.reason)) : ""}
    </div>
    ${suggestions}
    <details class="mt"><summary>What these are based on</summary>
      <p class="muted small">CP and W′ come from a fit of work against time on your best 3–20 min efforts (work = CP × t + W′).
        Max HR is the second-highest ride maximum of the last two years, so a one-off spike doesn’t count.
        LTHR is 95 % of your best 20 min heart rate, or your best hour if that is higher.</p>
      ${effortRows ? `<table class="rides compact records"><tbody>${effortRows}</tbody></table>` : ""}
      ${hrRows ? `<table class="rides compact records mt"><tbody>${hrRows}</tbody></table>` : ""}
    </details>
  </div>`;
}

export function estimatesAfter(onDone) {
  document.querySelectorAll("button.apply-estimate").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    b.textContent = "Saving…";
    await postJSON("/api/athlete-settings", { effective_from: b.dataset.date, [b.dataset.field]: +b.dataset.value });
    b.textContent = "Saved — recalculating…";
    await waitForRecompute();
    onDone?.();
  }));
}

export async function waitForRecompute() {
  for (let i = 0; i < 600; i++) {
    const st = await api("/api/metrics/status");
    if (!st.running) return st;
    await new Promise((r) => setTimeout(r, 1000));
  }
}

// ---------------------------------------------------------------- settings: history

export function historyCard() {
  return `<div class="card">
    <h2>Estimate history</h2>
    <p class="muted">Your estimated FTP and heart-rate values over time (each point: the 90 days before that date),
      with the values in your training settings as steps. Faint points have low confidence.</p>
    <div id="est-chart" class="chart" style="height:320px"></div>
    <div class="row mt"><button class="btn" id="apply-history">Fill in past values from estimates</button>
      <span class="muted small" id="apply-result">Adds FTP, LTHR and max HR from the estimates for the period before your
        first own value, so older rides get real TSS and zones. Your own entries are kept.</span></div>
  </div>`;
}

export async function historyAfter(onDone) {
  const h = await api("/api/estimates/history");
  const th = theme();
  const pts = (kind) => (h.series[kind] || []).map(([d, v, c]) => ({ value: [d, v], itemStyle: { opacity: c === "low" ? 0.25 : 1 } }));
  const steps = (field) => {
    const rows = h.settings.filter((s) => s[field] != null);
    if (!rows.length) return [];
    const out = rows.map((s) => [s.effective_from, s[field]]);
    out.push([new Date().toISOString().slice(0, 10), rows[rows.length - 1][field]]);
    return out;
  };
  if (!Object.keys(h.series).length) {
    document.getElementById("est-chart").innerHTML = `<p class="empty">No estimates yet: they need rides with power or heart rate.</p>`;
  } else {
    chart("est-chart", {
      grid: [{ left: 48, right: 16, top: 30, height: "38%" }, { left: 48, right: 16, top: "60%", bottom: 30 }],
      legend: { top: 0, textStyle: { color: th.muted } },
      tooltip: tooltip({ trigger: "axis", formatter: (ps) => `<strong>${date(ps[0].value[0])}</strong>` +
        ps.map((p) => `<br>${p.marker}${p.seriesName}: <strong>${fmt(p.value[1])}</strong>`).join("") }),
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      xAxis: [axis({ type: "time", gridIndex: 0, axisLabel: { show: false } }), axis({ type: "time", gridIndex: 1 })],
      yAxis: [axis({ type: "value", gridIndex: 0, name: "W", scale: true }), axis({ type: "value", gridIndex: 1, name: "bpm", scale: true })],
      series: [
        { name: "eFTP", type: "line", data: pts("eftp"), showSymbol: true, symbolSize: 3, lineStyle: { color: th.watts, width: 1 }, itemStyle: { color: th.watts } },
        { name: "FTP set", type: "line", step: "end", data: steps("ftp"), showSymbol: false, lineStyle: { color: th.text, width: 2 }, itemStyle: { color: th.text } },
        { name: "LTHR", type: "line", xAxisIndex: 1, yAxisIndex: 1, data: pts("lthr"), symbolSize: 3, lineStyle: { color: th.hr, width: 1 }, itemStyle: { color: th.hr } },
        { name: "Max HR", type: "line", xAxisIndex: 1, yAxisIndex: 1, data: pts("max_hr"), symbolSize: 3, lineStyle: { color: th.cadence, width: 1, type: "dashed" }, itemStyle: { color: th.cadence } },
        { name: "LTHR set", type: "line", step: "end", xAxisIndex: 1, yAxisIndex: 1, data: steps("lthr"), showSymbol: false, lineStyle: { color: th.text, width: 2 }, itemStyle: { color: th.text } },
      ],
    });
  }
  document.getElementById("apply-history").addEventListener("click", async (ev) => {
    if (!confirm("Fill in FTP, LTHR and max HR for the past from the estimates? Your own entries are kept; " +
                 "earlier estimate rows are replaced. All metrics are recalculated.")) return;
    ev.target.disabled = true;
    const r = await api("/api/estimates/apply-history", { method: "POST" });
    document.getElementById("apply-result").textContent = `${r.rows} rows added — recalculating…`;
    await waitForRecompute();
    onDone?.();
  });
}
