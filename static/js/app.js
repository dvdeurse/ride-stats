// Single-page app with hash routing. Pages are filled in phase by phase.

const view = document.getElementById("view");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n ?? 0).toLocaleString("en-GB");
const km = (m) => (m == null ? "–" : (m / 1000).toLocaleString("en-GB", { maximumFractionDigits: 1 }));
const dur = (s) => {
  if (s == null) return "–";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h${String(m).padStart(2, "0")}` : `${m}m`;
};
const date = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
const CAT_LABEL = { road: "Road", gravel: "Gravel", indoor: "Indoor", mtb: "MTB", other: "Other" };
const TSS_SOURCE = { power: "From power and FTP", hr: "From heart rate and LTHR (no power)",
                     estimated: "Estimated from duration — set your FTP / LTHR in Settings" };
const tip = (label, text) => `<abbr title="${esc(text)}">${label}</abbr>`;
const SOURCE_LABEL = { upload: "Uploaded", folder: "Folder", archive: "Archive" };

async function api(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || body.detail || `Request failed (${r.status})`);
  return body;
}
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

function categoryChips(s) {
  return `<div class="chips">${Object.entries(s.by_category).filter(([, n]) => n)
    .map(([c, n]) => `<span class="chip"><i class="dot cat-${c}"></i>${CAT_LABEL[c]} <strong>${fmt(n)}</strong></span>`)
    .join("")}</div>`;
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

// ---------------------------------------------------------------- rides page

const ridesState = { q: "", sort: "date", desc: true, offset: 0, limit: 50 };

const RESULT_CLASS = { added: "ok", duplicate: "warn", deleted: "warn", not_a_ride: "warn", error: "error" };
const RESULT_LABEL = { added: "Added", duplicate: "Already there", deleted: "Deleted earlier", not_a_ride: "Skipped", error: "Failed" };

function uploadZone() {
  return `<div class="card dropzone" id="dropzone">
    <input type="file" id="file-input" multiple accept=".fit,.gz,.gpx,.tcx" hidden>
    <p><strong>Drop FIT files here</strong> or <button class="linklike" id="browse">browse</button></p>
    <p class="muted">.fit, .fit.gz, .gpx or .tcx — several at once is fine. Rides that are already in the app are refused.</p>
    <ul id="upload-results" class="results"></ul>
  </div>`;
}

async function uploadFiles(fileList) {
  const list = document.getElementById("upload-results");
  let added = 0;
  for (const file of fileList) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="muted">${esc(file.name)} — uploading…</span>`;
    list.prepend(li);
    let res;
    try {
      res = await api(`/api/rides/upload?filename=${encodeURIComponent(file.name)}`, {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
      });
    } catch (e) {
      res = { status: "error", message: e.message };
    }
    if (res.status === "added") added++;
    li.innerHTML = `<span class="badge ${RESULT_CLASS[res.status]}">${RESULT_LABEL[res.status]}</span>
      ${esc(file.name)} <span class="muted">— ${esc(res.message)}</span>`;
  }
  if (added) loadRides();
}

function sortHeader(key, label, cls = "") {
  const active = ridesState.sort === key;
  return `<th class="${cls}"><button class="sort ${active ? "active" : ""}" data-sort="${key}">${label}${
    active ? (ridesState.desc ? " ↓" : " ↑") : ""}</button></th>`;
}

async function loadRides() {
  const slot = document.getElementById("rides-table");
  if (!slot) return;
  const { q, sort, desc, offset, limit } = ridesState;
  const data = await api(`/api/rides?${new URLSearchParams({ q, sort, desc, offset, limit })}`);
  if (!data.total) {
    slot.innerHTML = `<p class="muted">${q ? "No rides match your search." : "No rides yet."}</p>`;
    return;
  }
  const rows = data.rides.map((r) => `<tr>
      <td class="nowrap">${date(r.start_date_local)}</td>
      <td>${esc(r.name || "Ride")}</td>
      <td><span class="chip small"><i class="dot cat-${r.category}"></i>${CAT_LABEL[r.category]}</span></td>
      <td class="num">${km(r.distance_m)}</td>
      <td class="num">${dur(r.moving_time_s)}</td>
      <td class="num">${r.elevation_gain_m == null ? "–" : fmt(Math.round(r.elevation_gain_m))}</td>
      <td class="num">${r.np == null ? "–" : Math.round(r.np)}</td>
      <td class="num" title="${TSS_SOURCE[r.tss_source] || ""}">${r.tss == null ? "–" : Math.round(r.tss)}${
        r.tss_source && r.tss_source !== "power" ? `<sup class="muted">${r.tss_source === "hr" ? "hr" : "est"}</sup>` : ""}</td>
      <td class="num hide-sm">${r.avg_hr == null ? "–" : Math.round(r.avg_hr)}</td>
      <td class="muted hide-sm">${SOURCE_LABEL[r.source] || ""}</td>
      <td class="nowrap">${r.strava_id
        ? `<a href="https://www.strava.com/activities/${r.strava_id}" target="_blank" rel="noopener" title="Open on Strava">Strava ↗</a>`
        : `<button class="linklike muted link-strava" data-id="${r.id}" title="Add the Strava link">+ link</button>`}</td>
      <td><button class="icon-btn del" data-id="${r.id}" data-name="${esc(r.name || "Ride")}" title="Delete ride" aria-label="Delete ride">✕</button></td>
    </tr>`).join("");
  const last = Math.min(offset + limit, data.total);
  slot.innerHTML = `<div class="table-wrap"><table class="rides">
      <thead><tr>${sortHeader("date", "Date")}${sortHeader("name", "Name")}<th>Type</th>
        ${sortHeader("distance", "km", "num")}${sortHeader("time", "Time", "num")}${sortHeader("elevation", "Elev. m", "num")}
        ${sortHeader("np", tip("NP", "Normalized Power: your power adjusted for surges, in watts"), "num")}
        ${sortHeader("tss", tip("TSS", "Training Stress Score: load of the ride. 100 = one hour at FTP"), "num")}
        ${sortHeader("hr", "Avg HR", "num hide-sm")}
        <th class="hide-sm">Source</th><th>Strava</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    <div class="row pager">
      <span class="muted">${fmt(offset + 1)}–${fmt(last)} of ${fmt(data.total)}</span>
      <span style="flex:1"></span>
      <button class="btn" id="prev" ${offset ? "" : "disabled"}>Previous</button>
      <button class="btn" id="next" ${last < data.total ? "" : "disabled"}>Next</button>
    </div>`;

  slot.querySelectorAll("button.sort").forEach((b) => b.addEventListener("click", () => {
    const key = b.dataset.sort;
    ridesState.desc = ridesState.sort === key ? !ridesState.desc : key !== "name";
    ridesState.sort = key;
    ridesState.offset = 0;
    loadRides();
  }));
  slot.querySelector("#prev")?.addEventListener("click", () => { ridesState.offset -= limit; loadRides(); });
  slot.querySelector("#next")?.addEventListener("click", () => { ridesState.offset += limit; loadRides(); });
  slot.querySelectorAll("button.link-strava").forEach((b) => b.addEventListener("click", async () => {
    const link = prompt("Paste the Strava link of this ride (e.g. https://www.strava.com/activities/123456789):");
    if (!link) return;
    try {
      await api(`/api/rides/${b.dataset.id}/strava`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ link }),
      });
      loadRides();
    } catch (e) { alert(e.message); }
  }));
  slot.querySelectorAll("button.del").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Delete “${b.dataset.name}”?\n\nIt will not come back from the watched folder or an archive import. ` +
                 `Upload the file again if you want it back.`)) return;
    await api(`/api/rides/${b.dataset.id}`, { method: "DELETE" });
    loadRides();
  }));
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
      <td class="nowrap">${esc(h.effective_from)}</td>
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
    const { days } = await api("/api/load?days=1");
    const today = days[0];
    const form = today ? today.ctl - today.atl : null;
    const loadCard = today ? `<div class="card"><h2>Today</h2><div class="stats">
        <div><strong>${Math.round(today.ctl)}</strong><span>${tip("Fitness (CTL)", "42-day average of daily TSS")}</span></div>
        <div><strong>${Math.round(today.atl)}</strong><span>${tip("Fatigue (ATL)", "7-day average of daily TSS")}</span></div>
        <div><strong>${form > 0 ? "+" : ""}${Math.round(form)}</strong><span>${tip("Form (TSB)", "Fitness minus fatigue: positive = fresh")}</span></div>
      </div>${s.has_ftp ? "" : `<p class="notice warn">No FTP set yet: load is estimated from ride duration.
        <a href="#/settings">Set your FTP</a> for real numbers.</p>`}</div>` : "";
    return `<h1>Overview</h1>${loadCard}
      <div class="card"><p><strong>${fmt(s.rides)}</strong> rides.</p>${categoryChips(s)}
      <p class="muted">Charts, power curve and totals arrive in the next phases.</p></div>`;
  },

  async periods() {
    return `<h1>Year &amp; Month</h1><div class="card muted">Coming in a later phase.</div>`;
  },

  async activities() {
    return `<h1>Rides</h1>${uploadZone()}
      <div class="card">
        <div class="row"><input type="search" id="ride-search" placeholder="Search rides by name" value="${esc(ridesState.q)}"></div>
        <div id="rides-table" class="mt"><p class="muted">Loading…</p></div>
      </div>`;
  },

  async settings() {
    const s = await getStatus();
    return `<h1>Settings</h1>
      ${await trainingCard()}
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

pages.activities.after = () => {
  const zone = document.getElementById("dropzone");
  const input = document.getElementById("file-input");
  document.getElementById("browse").addEventListener("click", () => input.click());
  input.addEventListener("change", () => { uploadFiles([...input.files]); input.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    uploadFiles([...e.dataTransfer.files]);
  });
  let t;
  document.getElementById("ride-search").addEventListener("input", (e) => {
    clearTimeout(t);
    t = setTimeout(() => { ridesState.q = e.target.value; ridesState.offset = 0; loadRides(); }, 250);
  });
  return loadRides();
};

pages.settings.after = async () => {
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

const ROUTES = { "": "overview", periods: "periods", activities: "activities", settings: "settings" };

async function render() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const name = ROUTES[path.split("/")[0]] ?? "overview";
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === name));
  clearTimeout(pollTimer);
  try {
    view.innerHTML = await pages[name](new URLSearchParams(query));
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
});

window.addEventListener("hashchange", render);
render();
