// Shared helpers for all pages.

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const fmt = (n, digits = 0) => (n == null || Number.isNaN(n) ? "–"
  : Number(n).toLocaleString("en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits }));
export const km = (m, digits = 1) => (m == null ? "–" : (m / 1000).toLocaleString("en-GB", { maximumFractionDigits: digits }));
export const dur = (s) => {
  if (s == null) return "–";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h${String(m).padStart(2, "0")}` : `${m}m`;
};
export const clock = (s) => {
  if (s == null) return "–";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(sec).padStart(2, "0")}`;
};
export const durLabel = (s) => (s < 60 ? `${s} s` : s < 3600 ? `${s / 60} min` : `${s / 3600} h`);
export const date = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
export const longDate = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB",
  { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

export const CAT_LABEL = { road: "Road", gravel: "Gravel", indoor: "Indoor", mtb: "MTB", other: "Other" };
export const CATEGORIES = ["road", "gravel", "indoor", "mtb", "other"];
export const TSS_SOURCE = { power: "From power and FTP", hr: "From heart rate and LTHR (no power)",
                            estimated: "Estimated from duration — set your FTP / LTHR in Settings" };
export const SOURCE_LABEL = { upload: "Uploaded", folder: "Folder", archive: "Archive" };

/** Term with an explanation on hover. */
export const tip = (label, text) => `<abbr title="${esc(text)}">${label}</abbr>`;
export const TERMS = {
  NP: "Normalized Power: your power adjusted for surges — what the ride cost you, in watts",
  IF: "Intensity Factor: NP divided by FTP. 1.0 = threshold effort",
  TSS: "Training Stress Score: load of the ride. 100 = one hour at FTP",
  VI: "Variability Index: NP / average power. 1.0 = perfectly steady",
  EF: "Efficiency Factor: NP / average heart rate. Rising over weeks = fitter",
  DEC: "Aerobic decoupling: how much power per heartbeat dropped from the first to the second half. Under 5 % = good endurance",
  CTL: "Fitness (CTL): 42-day weighted average of daily TSS",
  ATL: "Fatigue (ATL): 7-day weighted average of daily TSS",
  TSB: "Form (TSB): yesterday's fitness minus fatigue. Positive = fresh, very negative = overreaching",
  FTP: "Functional Threshold Power: the power you can hold for about an hour",
  LTHR: "Lactate threshold heart rate: average HR of an all-out ~1 hour effort",
  CP: "Critical Power: the power you can sustain for a long time, from your 3–20 min bests",
  WP: "W′ (W prime): the energy you can spend above CP before you blow up, in kJ",
  VAM: "Vertical ascent speed: metres climbed per hour",
  KJ: "Mechanical work, in kilojoules (≈ kcal burned)",
};
export const t = (key, label = key) => tip(label, TERMS[key]);

export async function api(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || body.detail || `Request failed (${r.status})`);
  return body;
}
export const postJSON = (url, body, method = "POST") =>
  api(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function categoryChips(byCat) {
  return `<div class="chips">${Object.entries(byCat).filter(([, n]) => n)
    .map(([c, n]) => `<span class="chip"><i class="dot cat-${c}"></i>${CAT_LABEL[c]} <strong>${fmt(n)}</strong></span>`)
    .join("")}</div>`;
}

export const catChip = (c) => `<span class="chip small"><i class="dot cat-${c}"></i>${CAT_LABEL[c] || c}</span>`;

export const stat = (value, label, sub = "") =>
  `<div><strong>${value}</strong><span>${label}</span>${sub ? `<em>${sub}</em>` : ""}</div>`;

export const empty = (text) => `<p class="empty">${esc(text)}</p>`;
