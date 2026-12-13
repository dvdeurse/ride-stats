// Rides list (with upload) and a reusable rides table.

import { api, CAT_LABEL, CATEGORIES, catChip, date, dur, esc, fmt, km, postJSON, SOURCE_LABEL, tip, TERMS, TSS_SOURCE } from "./util.js";

export const RESULT_CLASS = { added: "ok", duplicate: "warn", deleted: "warn", not_a_ride: "warn", error: "error" };
export const RESULT_LABEL = { added: "Added", duplicate: "Already there", deleted: "Deleted earlier", not_a_ride: "Skipped", error: "Failed" };

const pageState = { q: "", category: "", bike: "", since: "", until: "", sort: "date", desc: true, offset: 0, limit: 50 };

// ---------------------------------------------------------------- rides page

export async function ridesPage() {
  const { bikes } = await api("/api/bikes");
  const s = pageState;
  return `<h1>Rides</h1>${uploadZone()}
    <div class="card">
      <div class="row filters">
        <input type="search" id="ride-search" placeholder="Search rides by name" value="${esc(s.q)}">
        <select id="f-category"><option value="">All types</option>${CATEGORIES.map((c) =>
          `<option value="${c}" ${s.category === c ? "selected" : ""}>${CAT_LABEL[c]}</option>`).join("")}</select>
        <select id="f-bike"><option value="">All bikes</option>${bikes.filter((b) => b.rides).map((b) =>
          `<option value="${esc(b.id)}" ${s.bike === b.id ? "selected" : ""}>${esc(b.id)}</option>`).join("")}</select>
        <label class="muted small">From <input type="date" id="f-since" value="${s.since}"></label>
        <label class="muted small">Until <input type="date" id="f-until" value="${s.until}"></label>
      </div>
      <div id="rides-table" class="mt"><p class="muted">Loading…</p></div>
    </div>`;
}

export function ridesAfter() {
  const zone = document.getElementById("dropzone");
  const input = document.getElementById("file-input");
  const table = ridesTable("rides-table", pageState);
  document.getElementById("browse").addEventListener("click", () => input.click());
  input.addEventListener("change", () => { uploadFiles([...input.files], table); input.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    uploadFiles([...e.dataTransfer.files], table);
  });
  let t;
  document.getElementById("ride-search").addEventListener("input", (e) => {
    clearTimeout(t);
    t = setTimeout(() => { pageState.q = e.target.value; pageState.offset = 0; table.load(); }, 250);
  });
  const bind = (id, key, toValue = (v) => v) => document.getElementById(id).addEventListener("change", (e) => {
    pageState[key] = toValue(e.target.value);
    pageState.offset = 0;
    table.load();
  });
  bind("f-category", "category");
  bind("f-bike", "bike");
  bind("f-since", "since");
  bind("f-until", "until");
  return table.load();
}

function uploadZone() {
  return `<div class="card dropzone" id="dropzone">
    <input type="file" id="file-input" multiple accept=".fit,.gz,.gpx,.tcx" hidden>
    <p><strong>Drop FIT files here</strong> or <button class="linklike" id="browse">browse</button></p>
    <p class="muted">.fit, .fit.gz, .gpx or .tcx — several at once is fine. Rides that are already in the app are refused.</p>
    <ul id="upload-results" class="results"></ul>
  </div>`;
}

async function uploadFiles(fileList, table) {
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
      ${res.activity_id ? `<a href="#/ride/${res.activity_id}">${esc(file.name)}</a>` : esc(file.name)} <span class="muted">— ${esc(res.message)}</span>`;
  }
  if (added) table.load();
}

// ---------------------------------------------------------------- reusable table

/**
 * Sortable, paged rides table in element `slotId`. `state` holds filters (q, category, bike, since, until),
 * sort, desc, offset, limit. `opts.compact` hides the source/Strava/delete columns.
 */
export function ridesTable(slotId, state, opts = {}) {
  const sortHeader = (key, label, cls = "") => {
    const active = state.sort === key;
    return `<th class="${cls}"><button class="sort ${active ? "active" : ""}" data-sort="${key}">${label}${
      active ? (state.desc ? " ↓" : " ↑") : ""}</button></th>`;
  };

  async function load() {
    const slot = document.getElementById(slotId);
    if (!slot) return;
    const params = {};
    for (const k of ["q", "category", "bike", "since", "until", "sort", "desc", "offset", "limit"]) {
      if (state[k] !== "" && state[k] != null) params[k] = state[k];
    }
    const data = await api(`/api/rides?${new URLSearchParams(params)}`);
    if (!data.total) {
      const filtered = state.q || state.category || state.bike || state.since || state.until;
      slot.innerHTML = `<p class="empty">${filtered ? "No rides match these filters." : "No rides yet."}</p>`;
      return;
    }
    const full = !opts.compact;
    const rows = data.rides.map((r) => `<tr>
        <td class="nowrap">${date(r.start_date_local)}</td>
        <td><a href="#/ride/${r.id}">${esc(r.name || "Ride")}</a></td>
        <td>${catChip(r.category)}</td>
        <td class="num">${km(r.distance_m)}</td>
        <td class="num">${dur(r.moving_time_s)}</td>
        <td class="num">${r.elevation_gain_m == null ? "–" : fmt(r.elevation_gain_m)}</td>
        <td class="num">${r.np == null ? "–" : fmt(r.np)}</td>
        <td class="num" title="${TSS_SOURCE[r.tss_source] || ""}">${r.tss == null ? "–" : fmt(r.tss)}${
          r.tss_source && r.tss_source !== "power" ? `<sup class="muted">${r.tss_source === "hr" ? "hr" : "est"}</sup>` : ""}</td>
        <td class="num hide-sm">${r.avg_hr == null ? "–" : fmt(r.avg_hr)}</td>
        ${full ? `<td class="muted hide-sm">${SOURCE_LABEL[r.source] || ""}</td>
        <td class="nowrap">${r.strava_id
          ? `<a href="https://www.strava.com/activities/${r.strava_id}" target="_blank" rel="noopener" title="Open on Strava">Strava ↗</a>`
          : `<button class="linklike muted link-strava" data-id="${r.id}" title="Add the Strava link">+ link</button>`}</td>
        <td><button class="icon-btn del" data-id="${r.id}" data-name="${esc(r.name || "Ride")}" title="Delete ride" aria-label="Delete ride">✕</button></td>` : ""}
      </tr>`).join("");
    const last = Math.min(state.offset + state.limit, data.total);
    slot.innerHTML = `<div class="table-wrap"><table class="rides">
        <thead><tr>${sortHeader("date", "Date")}${sortHeader("name", "Name")}<th>Type</th>
          ${sortHeader("distance", "km", "num")}${sortHeader("time", "Time", "num")}${sortHeader("elevation", "Elev. m", "num")}
          ${sortHeader("np", tip("NP", TERMS.NP), "num")}
          ${sortHeader("tss", tip("TSS", TERMS.TSS), "num")}
          ${sortHeader("hr", "Avg HR", "num hide-sm")}
          ${full ? `<th class="hide-sm">Source</th><th>Strava</th><th></th>` : ""}</tr></thead>
        <tbody>${rows}</tbody></table></div>
      <div class="row pager">
        <span class="muted">${fmt(state.offset + 1)}–${fmt(last)} of ${fmt(data.total)}</span>
        <span style="flex:1"></span>
        <button class="btn" data-page="prev" ${state.offset ? "" : "disabled"}>Previous</button>
        <button class="btn" data-page="next" ${last < data.total ? "" : "disabled"}>Next</button>
      </div>`;

    slot.querySelectorAll("button.sort").forEach((b) => b.addEventListener("click", () => {
      const key = b.dataset.sort;
      state.desc = state.sort === key ? !state.desc : key !== "name";
      state.sort = key;
      state.offset = 0;
      load();
    }));
    slot.querySelector('[data-page="prev"]')?.addEventListener("click", () => { state.offset -= state.limit; load(); });
    slot.querySelector('[data-page="next"]')?.addEventListener("click", () => { state.offset += state.limit; load(); });
    slot.querySelectorAll("button.link-strava").forEach((b) => b.addEventListener("click", async () => {
      const link = prompt("Paste the Strava link of this ride (e.g. https://www.strava.com/activities/123456789):");
      if (!link) return;
      try {
        await postJSON(`/api/rides/${b.dataset.id}/strava`, { link }, "PUT");
        load();
      } catch (e) { alert(e.message); }
    }));
    slot.querySelectorAll("button.del").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`Delete “${b.dataset.name}”?\n\nIt will not come back from the watched folder or an archive import. ` +
                   `Upload the file again if you want it back.`)) return;
      await api(`/api/rides/${b.dataset.id}`, { method: "DELETE" });
      load();
    }));
  }
  return { load };
}
