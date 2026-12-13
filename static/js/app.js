// Single-page app with hash routing. Shared helpers live in util.js, charts in charts.js.

const view = document.getElementById("view");

import { dispose } from "./charts.js";
import { estimatesAfter, estimatesCard, historyAfter, historyCard } from "./estimates.js";
import { overviewAfter, overviewPage } from "./overview.js";
import { periodsAfter, periodsPage } from "./periods.js";
import { ridePage, rideAfter } from "./ride.js";
import { RESULT_CLASS, RESULT_LABEL, ridesAfter, ridesPage } from "./rides.js";
import { api, CAT_LABEL, categoryChips as chips, date, dur, esc, fmt, km, SOURCE_LABEL, tip, TSS_SOURCE } from "./util.js";

const categoryChips = (s) => chips(s.by_category);
const getStatus = () => api("/api/status");

function addRidesPrompt(s) {
  return `<div class="card">
    <h2>Add your rides</h2>
    <ul class="ways">
      <li><strong>Upload FIT files</strong> on the <a href="#/activities">Rides</a> page (drag &amp; drop works).</li>
      <li><strong>Drop files in the watched folder</strong> <code>${esc(s.watch_dir)}</code> — it is checked every minute.</li>
      <li><strong>Import a bulk archive</strong> (e.g. a Strava export zip) in <a href="#/settings">Settings</a>.</li>
    </ul>
    <p class="muted">Only rides are kept — road, gravel, indoor, MTB and e-bike. The same ride is never added twice.</p>
  </div>`;
}

// ---------------------------------------------------------------- import (archive) card

function importCard(run) {
  if (!run) return "";
  const pct = run.total ? Math.round((100 * run.processed) / run.total) : 0;
  const running = run.status === "running";
  const head = running
    ? `Importing… ${fmt(run.processed)} / ${fmt(run.total)} activities`
    : run.status === "done" ? "Last archive import finished" : "Last archive import failed";
  const errors = run.errors.length
    ? `<details><summary>${fmt(run.failed)} rides could not be read</summary><ul class="errors">${
        run.errors.slice(0, 50).map((e) => `<li>${esc(e)}</li>`).join("")}</ul></details>` : "";
  return `<div class="card">
    <h3>${head}</h3>
    ${running ? `<div class="progress"><div style="width:${pct}%"></div></div>` : ""}
    <p class="muted">${esc(run.source)}${run.finished_at ? ` · ${esc(run.finished_at)} UTC` : ""}</p>
    <div class="stats">
      <div><strong>${fmt(run.imported)}</strong><span>rides imported</span></div>
      <div><strong>${fmt(run.skipped_known)}</strong><span>already imported</span></div>
      <div><strong>${fmt(run.skipped_duplicate)}</strong><span>duplicates / deleted</span></div>
      <div><strong>${fmt(run.skipped_other)}</strong><span>other sports skipped</span></div>
      <div><strong>${fmt(run.skipped_bike)}</strong><span>skipped bikes</span></div>
      <div><strong>${fmt(run.linked)}</strong><span>existing rides linked to Strava</span></div>
      <div><strong>${fmt(run.failed)}</strong><span>failed</span></div>
    </div>
    ${run.message ? `<div class="notice ${run.status === "failed" ? "error" : "warn"}">${esc(run.message)}</div>` : ""}
    ${errors}
  </div>`;
}

let pollTimer = null;

function pollImport(runId) {
  clearTimeout(pollTimer);
  const tick = async () => {
    const slot = document.getElementById("import-slot");
    if (!slot) return; // navigated away
    const run = await api(`/api/import/${runId}`);
    slot.innerHTML = importCard(run);
    if (run.status === "running") pollTimer = setTimeout(tick, 1000);
    else render(); // refresh counts and re-enable the form
  };
  tick();
}

// ---------------------------------------------------------------- folder card

async function folderCard() {
  const f = await api("/api/folder");
  const rows = f.recent.map((r) => `<li><span class="badge ${RESULT_CLASS[r.result]}">${RESULT_LABEL[r.result]}</span>
      ${esc(r.file)} <span class="muted">— ${esc(r.detail || "")}</span></li>`).join("");
  return `<div class="card">
    <h2>Watched folder</h2>
    <p>Ride files you put in <code>${esc(f.path)}</code> (or a subfolder) are added automatically,
      every ${Math.round(f.interval_s / 60) || 1} min. Files stay where they are.</p>
    <div class="row"><button class="btn" id="scan-now">Scan now</button><span class="muted" id="scan-result"></span></div>
    ${rows ? `<h3 class="mt">Recently seen</h3><ul class="results">${rows}</ul>` : ""}
  </div>`;
}

// ---------------------------------------------------------------- bikes card

const KIND_LABEL = {
  auto: "Automatic (ride type / device profile)",
  road: "Always road",
  gravel: "Always gravel",
  gravel_by_dirt: "Gravel or road, by unpaved distance",
  mtb: "Always MTB",
  other: "Always other",
  skip: "Skip — don't import rides on this bike",
};

async function bikesCard() {
  const { bikes, kinds } = await api("/api/bikes");
  if (!bikes.length) return "";
  const rows = bikes.map((b) => {
    const counts = ["road", "gravel", "indoor", "mtb", "other"].filter((c) => b[c])
      .map((c) => `<span class="chip small"><i class="dot cat-${c}"></i>${CAT_LABEL[c]} ${fmt(b[c])}</span>`).join(" ");
    return `<tr class="${b.ride_kind === "skip" ? "muted" : ""}">
      <td><strong>${esc(b.id)}</strong>${b.brand_name ? `<br><span class="muted">${esc([b.brand_name, b.model_name].filter(Boolean).join(" "))}</span>` : ""}</td>
      <td class="num">${fmt(b.rides)}</td>
      <td>${counts}</td>
      <td><select class="bike-kind" data-id="${esc(b.id)}" data-rides="${b.rides}">${kinds.map((k) =>
        `<option value="${k}" ${k === b.ride_kind ? "selected" : ""}>${KIND_LABEL[k]}</option>`).join("")}</select></td>
    </tr>`;
  }).join("");
  return `<div class="card">
    <h2>Bikes</h2>
    <p class="muted">How rides on each bike are categorised. “By unpaved distance” makes a ride gravel when at least 8 %
      is unpaved (or it was recorded with a gravel profile / tagged offroad), otherwise road.</p>
    <div class="table-wrap"><table class="rides">
      <thead><tr><th>Bike</th><th class="num">Rides</th><th>Categories</th><th>Rides on this bike are…</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
  </div>`;
}

// ---------------------------------------------------------------- training settings card

async function trainingCard() {
  const d = await api("/api/athlete-settings");
  const rc = d.recompute;
  const rows = d.history.map((h) => `<tr>
      <td class="nowrap">${esc(h.effective_from)}${h.source === "estimate" ? ` <span class="badge muted" title="Filled in from the estimates">est.</span>` : ""}</td>
      <td class="num">${h.ftp ?? "–"}</td><td class="num">${h.lthr ?? "–"}</td><td class="num">${h.max_hr ?? "–"}</td>
      <td class="num">${h.rest_hr ?? "–"}</td><td class="num">${h.weight ?? "–"}</td>
      <td class="hide-sm">${h.hr_zone_model === "pct_max_hr" ? "% max HR" : h.hr_zone_model ? "Friel (LTHR)" : "–"}</td>
      <td><button class="icon-btn del del-setting" data-id="${h.id}" title="Delete" aria-label="Delete">✕</button></td></tr>`).join("");
  const status = rc.running
    ? `<p class="muted" id="recompute-status">Recalculating… ${fmt(rc.done)} / ${fmt(rc.total)} rides</p>`
    : rc.error ? `<p class="notice error">${esc(rc.error)}</p>`
    : rc.result ? `<p class="muted" id="recompute-status">Recalculated ${fmt(rc.result.rides)} rides in ${rc.result.seconds} s.</p>` : "";
  const today = new Date().toISOString().slice(0, 10);
  return `<div class="card">
    <h2>Training settings</h2>
    <p class="muted">Used for IF, TSS and zones. Each value applies from its date onwards (and to older rides until an
      earlier value exists). Leave a field empty to keep the previous value.</p>
    ${rows ? `<div class="table-wrap"><table class="rides"><thead><tr><th>From</th><th class="num">${tip("FTP", "Functional Threshold Power (W)")}</th>
      <th class="num">${tip("LTHR", "Lactate threshold heart rate (bpm)")}</th><th class="num">Max HR</th><th class="num">Rest HR</th>
      <th class="num">Weight</th><th class="hide-sm">HR zones</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
      : `<p class="notice warn">No FTP yet — TSS is estimated from duration until you add one.</p>`}
    <form id="settings-form" class="form-grid">
      <label>From <input type="date" name="effective_from" value="${today}" required></label>
      <label>FTP (W) <input type="number" name="ftp" min="50" max="600"></label>
      <label>LTHR (bpm) <input type="number" name="lthr" min="80" max="220"></label>
      <label>Max HR <input type="number" name="max_hr" min="100" max="230"></label>
      <label>Rest HR <input type="number" name="rest_hr" min="25" max="120"></label>
      <label>Weight (kg) <input type="number" name="weight" min="30" max="200" step="0.1"></label>
      <label>HR zones <select name="hr_zone_model"><option value="">(keep)</option>
        <option value="friel_lthr">Friel, on LTHR</option><option value="pct_max_hr">% of max HR</option></select></label>
      <button class="btn btn-primary">Save</button>
    </form>
    <div id="settings-error"></div>
    <div class="row mt"><button class="btn" id="recompute">Recalculate all metrics</button>${status}</div>
  </div>`;
}

function watchRecompute() {
  const tick = async () => {
    const el = document.getElementById("recompute-status");
    if (!el && !document.getElementById("recompute")) return;
    const st = await api("/api/metrics/status");
    if (st.running) {
      if (el) el.textContent = `Recalculating… ${fmt(st.done)} / ${fmt(st.total)} rides`;
      pollTimer = setTimeout(tick, 1000);
    } else render();
  };
  pollTimer = setTimeout(tick, 800);
}

// ---------------------------------------------------------------- pages

const pages = {
  async overview() {
    const s = await getStatus();
    if (!s.rides) return `<h1>Overview</h1>${addRidesPrompt(s)}`;
    return overviewPage(s, await estimatesCard());
  },

  periods: periodsPage,

  activities: ridesPage,

  async settings() {
    const s = await getStatus();
    return `<h1>Settings</h1>
      ${await trainingCard()}
      ${historyCard()}
      ${await folderCard()}
      ${await bikesCard()}
      <div class="card">
        <h2>Import a bulk archive</h2>
        <p class="muted">Path to an archive <code>.zip</code> (or unpacked folder) with an <code>activities.csv</code>,
          such as the Strava bulk export. Importing again later only adds new rides; duplicates are skipped.</p>
        <form id="import-form" class="row">
          <input id="import-path" type="text" placeholder="/Users/you/Downloads/export_12345678.zip"
                 value="${esc(s.default_export_path)}" ${s.import_running ? "disabled" : ""}>
          <label class="check"><input id="import-force" type="checkbox"> Re-import existing rides</label>
          <button class="btn btn-primary" ${s.import_running ? "disabled" : ""}>Import</button>
        </form>
        <div id="import-error"></div>
        ${s.rides ? `<p>${fmt(s.rides)} rides in the database.</p>${categoryChips(s)}` : ""}
      </div>
      <div id="import-slot">${importCard(s.last_import)}</div>`;
  },
};

pages.activities.after = ridesAfter;

pages.settings.after = async () => {
  historyAfter(render);
  const sf = document.getElementById("settings-form");
  sf.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = {};
    for (const [k, v] of new FormData(sf)) body[k] = v === "" ? null : (k === "effective_from" || k === "hr_zone_model" ? v : Number(v));
    try {
      await api("/api/athlete-settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await render();
      watchRecompute();
    } catch (e) {
      document.getElementById("settings-error").innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  });
  document.querySelectorAll("button.del-setting").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Delete this row? Metrics are recalculated.")) return;
    await api(`/api/athlete-settings/${b.dataset.id}`, { method: "DELETE" });
    await render();
    watchRecompute();
  }));
  document.getElementById("recompute").addEventListener("click", async () => {
    await api("/api/metrics/recompute", { method: "POST" });
    await render();
    watchRecompute();
  });
  if ((await api("/api/metrics/status")).running) watchRecompute();

  document.querySelectorAll("select.bike-kind").forEach((sel) => {
    const previous = sel.value;
    sel.addEventListener("change", async () => {
      if (sel.value === "skip" && +sel.dataset.rides &&
          !confirm(`Delete the ${sel.dataset.rides} rides on “${sel.dataset.id}”? Future imports will skip this bike too.`)) {
        sel.value = previous;
        return;
      }
      await api("/api/bikes", { method: "PUT", headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ id: sel.dataset.id, kind: sel.value }) });
      render();
    });
  });

  document.getElementById("scan-now").addEventListener("click", async (e) => {
    e.target.disabled = true;
    const counts = await api("/api/folder/scan", { method: "POST" });
    const parts = Object.entries(counts).map(([k, n]) => `${n} ${(RESULT_LABEL[k] || k).toLowerCase()}`);
    document.getElementById("scan-result").textContent = parts.length ? parts.join(", ") : "No new files.";
    setTimeout(render, 1500);
  });

  const form = document.getElementById("import-form");
  const s = await getStatus();
  if (s.import_running && s.last_import) pollImport(s.last_import.id);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const err = document.getElementById("import-error");
    err.innerHTML = "";
    try {
      const body = await api("/api/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: document.getElementById("import-path").value,
                               force: document.getElementById("import-force").checked }),
      });
      form.querySelectorAll("input, button").forEach((el) => (el.disabled = true));
      pollImport(body.run_id);
    } catch (e) {
      err.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  });
};

// ---------------------------------------------------------------- router

const ROUTES = { "": "overview", periods: "periods", activities: "activities", settings: "settings", ride: "ride" };
const NAV_OF = { ride: "activities" };

pages.overview.after = () => { estimatesAfter(render); return overviewAfter(); };
pages.periods.after = periodsAfter;
pages.ride = (_params, id) => ridePage(id);
pages.ride.after = rideAfter;

let lastPage = null, lastArg = null;

async function render() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [first, arg] = path.split("/");
  const name = ROUTES[first] ?? "overview";
  const nav = NAV_OF[name] ?? name;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === nav));
  clearTimeout(pollTimer);
  dispose();
  if (name !== lastPage || arg !== lastArg) view.innerHTML = `<p class="muted loading">Loading…</p>`;
  lastPage = name; lastArg = arg;
  try {
    const html = await pages[name](new URLSearchParams(query), arg);
    dispose();
    view.innerHTML = html;
    if (name === "ride") scrollTo(0, 0);
    await pages[name].after?.();
  } catch (e) {
    view.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
  }
}

document.getElementById("theme-toggle").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme
    ? root.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("theme", root.dataset.theme);
  render(); // charts read their colours from the theme
});

window.addEventListener("hashchange", render);
render();
