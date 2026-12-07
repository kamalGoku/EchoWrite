/* EchoWrite — app window UI.
 *
 * Talks to Python (echowrite_menubar.py via echowrite_window.py) over the
 * "echowrite" WKScriptMessageHandler. Python owns all state that matters
 * (recording subprocess, settings, files); this file only renders it.
 */
"use strict";

// ---------- bridge ----------

const pending = new Map();
let seq = 0;
const handlers = {};

// Transport to Python: macOS WKWebView message handler, or (Windows) pywebview's
// js_api — which only exists after "pywebviewready", so queue until then.
const _outbox = [];
function postToHost(msg) {
  if (window.webkit?.messageHandlers?.echowrite) return window.webkit.messageHandlers.echowrite.postMessage(msg);
  if (window.pywebview?.api?.post) return window.pywebview.api.post(msg);
  _outbox.push(msg);
}
window.addEventListener("pywebviewready", () => { while (_outbox.length) window.pywebview.api.post(_outbox.shift()); });

window.echowrite = {
  call(cmd, args = {}) {
    return new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, { resolve, reject });
      postToHost(JSON.stringify({ id, cmd, args }));
    });
  },
  _reply(id, ok, payload) {
    const p = pending.get(id);
    if (!p) return;
    pending.delete(id);
    if (ok) return p.resolve(payload);
    const err = new Error(payload);
    err.fromBridge = true;
    p.reject(err);
  },
  _event(name, payload) {
    // Errors thrown here surface as an opaque "Script error." (the call
    // comes from evaluateJavaScript), so report the real message ourselves.
    (handlers[name] || []).forEach((fn) => {
      try {
        const r = fn(payload);
        if (r && r.catch) r.catch((e) => { if (!e.fromBridge) reportError(`event ${name}: ${e.message}\n${e.stack || ""}`); });
      } catch (e) { reportError(`event ${name}: ${e.message}\n${e.stack || ""}`); }
    });
  },
};
// Uncaught UI errors go to the EchoWrite log (~/.echowrite_menubar.log).
const reportError = (msg) => { try { echowrite.call("log", { msg: String(msg).slice(0, 2000) }); } catch (_) { /* bridge gone */ } };
window.addEventListener("error", (e) => reportError(`${e.message} @ ${e.filename}:${e.lineno}`));
window.addEventListener("unhandledrejection", (e) => {
  // Bridge errors were already shown as a toast by call(); log the rest.
  if (e.reason && e.reason.fromBridge) return;
  reportError(`unhandled: ${e.reason && (e.reason.message || e.reason)} ${e.reason && e.reason.stack || ""}`);
});

const call = (cmd, args) => echowrite.call(cmd, args).catch((e) => { toast(e.message, "err"); throw e; });
const on = (name, fn) => (handlers[name] = handlers[name] || []).push(fn);

// ---------- icons ----------

const I = {
  logo: '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/></svg>',
  list: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3.5" width="16" height="17" rx="3"/><path d="M8 8.5h8M8 12h8M8 15.5h5"/></svg>',
  live: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg>',
  stats: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M5 20V12M10 20V6M15 20v-9M20 20V9"/></svg>',
  gear: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>',
  back: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>',
  chev: '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg>',
  copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
  doc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>',
  spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 3l1.9 5.6L19.5 10.5l-5.6 1.9L12 18l-1.9-5.6L4.5 10.5l5.6-1.9z"/></svg>',
  play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/></svg>',
  pause: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1.2"/><rect x="14" y="5" width="4" height="14" rx="1.2"/></svg>',
  stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>',
  rew: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><text x="12" y="15.5" font-size="7.5" text-anchor="middle" fill="currentColor" stroke="none" font-weight="700">15</text></svg>',
  fwd: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/><text x="12" y="15.5" font-size="7.5" text-anchor="middle" fill="currentColor" stroke="none" font-weight="700">15</text></svg>',
  lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  checkCircle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l3 3 5-6"/></svg>',
  alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg>',
  info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5v.01"/></svg>',
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg>',
  speaker: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9.5h3.5L12 5v14l-4.5-4.5H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  words: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 6h16M4 10h16M4 14h10M4 18h7"/></svg>',
  disk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></svg>',
  people: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14.5a6.5 6.5 0 0 1 3.5 5.5"/></svg>',
  refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 0 0-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5L20 16M20 20v-4h-4"/></svg>',
  note: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M15 3v5h5M8 13h8M8 17h5"/><path d="M8 9h3"/></svg>',
  pencil: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/></svg>',
  download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
};

// ---------- helpers ----------

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function highlight(text, q) {
  text = String(text ?? "");
  if (!q) return esc(text);
  const lower = text.toLowerCase(), ql = q.toLowerCase();
  let out = "", i = 0;
  for (;;) {
    const j = lower.indexOf(ql, i);
    if (j < 0) break;
    out += esc(text.slice(i, j)) + "<mark>" + esc(text.slice(j, j + q.length)) + "</mark>";
    i = j + q.length;
  }
  return out + esc(text.slice(i));
}

const fmtClock = (d) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function fmtDur(s) {
  if (s == null) return "";
  s = Math.round(s);
  if (s < 60) return `${s} s`;
  const mins = Math.round(s / 60);          // round once, then split: no "1h 60m"
  const h = Math.floor(mins / 60), m = mins % 60;
  if (!h) return `${m} min`;
  return m ? `${h}h ${m}m` : `${h}h`;
}

function fmtTs(s) {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

function dayLabel(d) {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const that = new Date(d); that.setHours(0, 0, 0, 0);
  const diff = Math.round((today - that) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  const opts = { weekday: "long", day: "numeric", month: "short" };
  if (that.getFullYear() !== today.getFullYear()) opts.year = "numeric";
  return that.toLocaleDateString([], opts);
}

const fmtBytes = (b) => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${Math.round(b / 1e6)} MB` : `${Math.round(b / 1e3)} KB`;
const fmtNum = (n) => Number(n || 0).toLocaleString();
const titleFor = (it) => it.title || `Meeting at ${fmtClock(new Date(it.start))}`;

function talkShare(words) {
  const me = words?.ME || 0, others = words?.OTHERS || 0, tot = me + others;
  if (!tot) return null;
  return { me: Math.round((me / tot) * 100), others: 100 - Math.round((me / tot) * 100) };
}

// "You" / "Others" / "Note", or the recognised voice ("Alex", "Speaker 1").
function speakerLabel(ln) {
  if (ln.speaker === "OTHERS" && ln.name) return ln.name;
  return { ME: "You", OTHERS: "Others", NOTE: "Note" }[ln.speaker] || "";
}
const isNewVoice = (name) => /^Speaker \d+$/.test(name || "");

function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

function toast(text, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = (kind === "err" ? I.alert : I.checkCircle) + `<span>${esc(text)}</span>`;
  $("#toasts").appendChild(el);
  setTimeout(() => { el.style.transition = "opacity .3s"; el.style.opacity = "0"; }, 2600);
  setTimeout(() => el.remove(), 3000);
}

// ---------- upload / import status pill ----------
// A Fluent-style status pill, centered at the bottom, that belongs to the
// Recordings page ONLY — its host div is mounted by viewRecordings(), so it
// simply doesn't exist on Record / Stats / Settings / etc. Driven by the Python
// "import" events (processing / done / failed).
//
// Visibility is page-scoped, but the PROGRESS STATE is not: it lives here in
// `uploadState` and the simulation timer keeps advancing even while the pill is
// off-screen, so returning to Recordings shows the current progress. The Python
// import job itself is wholly independent of this — navigating away never stops
// it; we only mount/unmount the visual.
//
// Import has no real byte-progress (local transcode + on-device transcription,
// not a network upload), so the percentage is SIMULATED: it climbs smoothly
// through staged speeds and HOLDS below 100% until the real job reports
// completion, so 100% always means "actually done" (and never jumps 0 → 100).
const UPLOAD_STEPS = [     // [ceiling %, +% per 200 ms tick] — climb slows near the top
  [25, 2.4],   // upload
  [40, 1.5],   // validation
  [70, 1.1],   // media processing
  [95, 0.6],   // transcript preparation
  [99, 0.15],  // finalizing — creeps while the real job finishes
];
let uploadState = { phase: "idle", pct: 0, path: "" };  // survives navigation
let uploadSimTimer = null;
let uploadHideTimer = null;

const uploadPillHost = () => document.querySelector("#upload-pill");  // exists only on Recordings
const uploadLabel = (pct) =>
  pct < 50 ? `Uploading recording… ${Math.round(pct)}%`
           : `Preparing transcript… ${Math.round(pct)}%`;

function stopUploadSim() { if (uploadSimTimer) clearInterval(uploadSimTimer); uploadSimTimer = null; }

function startUploadSim() {
  if (uploadSimTimer) return;             // already climbing (queued + started events)
  uploadState = { phase: "processing", pct: 0, path: "" };
  paintUploadPill();
  uploadSimTimer = setInterval(() => {
    const seg = UPLOAD_STEPS.find(([ceil]) => uploadState.pct < ceil);
    if (seg) uploadState.pct = Math.min(uploadState.pct + seg[1], seg[0]);
    updateUploadPct();                    // advances state even when off-page (no-op paint)
  }, 200);
}

function finishUploadPill(ok, path = "") {
  stopUploadSim();
  if (ok) {
    uploadState.phase = "done"; uploadState.pct = 100;
    updateUploadPct();                                  // fill the bar to 100% if visible
    setTimeout(() => { paintUploadPill(); scheduleUploadHide(); }, 260);  // then the success check
  } else {
    uploadState = { phase: "failed", pct: uploadState.pct, path };
    paintUploadPill();
  }
}

function scheduleUploadHide() {            // keep success ~3 s, then fade and clear state
  clearTimeout(uploadHideTimer);
  uploadHideTimer = setTimeout(() => {
    uploadState = { phase: "idle", pct: 0, path: "" };
    const host = uploadPillHost();
    if (host) { host.classList.remove("show"); setTimeout(paintUploadPill, 320); }
  }, 3000);
}

// Cheap live update of the processing pill — only when it's mounted (Recordings).
function updateUploadPct() {
  const host = uploadPillHost();
  if (!host) return;
  const lbl = host.querySelector(".lbl");
  if (lbl) lbl.textContent = uploadLabel(uploadState.pct);
  const bar = host.querySelector(".ubar > i");
  if (bar) bar.style.width = `${uploadState.pct}%`;
}

// Full (re)build from the current state. A no-op when the host isn't mounted,
// which is exactly how the pill stays hidden off the Recordings page. Called on
// every state change AND whenever Recordings (re)mounts, so progress is restored.
function paintUploadPill() {
  const host = uploadPillHost();
  if (!host) return;
  const st = uploadState;
  if (st.phase === "idle") { host.className = "upload-pill-host"; host.innerHTML = ""; return; }
  let cls = "processing", body = "";
  if (st.phase === "processing") {
    body = `<span class="spinner"></span><span class="lbl"></span><span class="ubar"><i></i></span>`;
  } else if (st.phase === "done") {
    cls = "ok";
    body = `${I.checkCircle}<span class="lbl">Recording ready for transcription</span>`;
  } else { // failed
    cls = "err";
    const retry = st.path ? `<button class="pill-retry" data-upload-retry type="button">Retry</button>` : "";
    body = `${I.alert}<span class="lbl">Import failed</span>${retry}`;
  }
  host.className = `upload-pill-host show ${cls}`;
  host.innerHTML = `<div class="upload-pill" role="status" aria-live="polite">${body}</div>`;
  if (st.phase === "processing") updateUploadPct();   // set label + bar to current pct
  host.querySelector("[data-upload-retry]")
    ?.addEventListener("click", () => { call("retryImport").catch(() => {}); });
}

function confirmModal({ title, body, list = [], ok = "OK", danger = false }) {
  return new Promise((resolve) => {
    const root = $("#modal-root");
    root.innerHTML = `
      <div class="modal-back"><div class="modal card">
        <h3>${esc(title)}</h3><p>${esc(body)}</p>
        ${list.length ? `<ul>${list.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : ""}
        <div class="actions">
          <button class="btn" data-r="0">Cancel</button>
          <button class="btn ${danger ? "danger" : "primary"}" data-r="1">${esc(ok)}</button>
        </div></div></div>`;
    const done = (v) => { root.innerHTML = ""; document.removeEventListener("keydown", key); resolve(v); };
    const key = (e) => {
      if (e.key === "Escape") { e.preventDefault(); done(false); }
      // Enter answers the focused button (Cancel included), else confirms.
      if (e.key === "Enter") { e.preventDefault(); done(document.activeElement?.dataset?.r !== "0"); }
    };
    // Next tick: the Enter that *opened* this modal (e.g. saving an emptied
    // note) is still bubbling and must not answer it.
    setTimeout(() => { if (root.innerHTML) document.addEventListener("keydown", key); }, 0);
    root.querySelectorAll("[data-r]").forEach((b) => b.addEventListener("click", () => done(b.dataset.r === "1")));
    $(".modal-back", root).addEventListener("click", (e) => { if (e.target.classList.contains("modal-back")) done(false); });
  });
}

// ---------- state ----------

const S = {
  view: "recordings",
  config: null,                 // settings, devices, hotkeys, models
  rec: { status: "idle", elapsed: 0, paused: false },
  job: null,
  items: [],
  query: "",
  results: null,
  select: { on: false, ids: new Set(), anchor: null },
  detail: null,
  stats: null,
  live: [],
  notes: [],                    // this recording's notes [{t, text}]
  levels: [0, 0],
  lastSound: [0, 0],
};

// Platform wording: the same UI runs on macOS and Windows (config.platform).
const WIN = () => S.config?.platform === "windows";
const W = (mac, win) => (WIN() ? win : mac);
const HOST = () => W("Mac", "PC");
const TRASH = () => W("Trash", "Recycle Bin");
const CMD = (e) => e.metaKey || (WIN() && e.ctrlKey);

const VIEWS = [
  { id: "recordings", label: "Recordings", icon: I.list },
  { id: "live", label: "Record", icon: I.live },
  { id: "stats", label: "Stats", icon: I.stats },
  { id: "dictation", label: "Dictation", icon: I.mic },
  { id: "dictionary", label: "Dictionary", icon: I.doc },
  { id: "voices", label: "Voices", icon: I.people },
  { id: "settings", label: "Settings", icon: I.gear },
];

const isActive = () => ["starting", "recording", "stopping", "transcribing"].includes(S.rec.status);
const isCapturing = () => S.rec.status === "recording" || S.rec.status === "starting";

// ---------- chrome: nav, title, record control ----------

function renderNav() {
  $("#nav").innerHTML = VIEWS.map((v) => `
    <button data-nav="${v.id}" class="${S.view === v.id || (S.view === "detail" && v.id === "recordings") ? "active" : ""}">
      ${v.id === "live" && isCapturing() ? '<i class="dot"></i>' : ""}${v.icon}<span>${v.label}</span>
    </button>`).join("");
}

function setTitle(title, subtitle = "") {
  $("#title").textContent = title;
  $("#subtitle").textContent = subtitle;
}

let recCtlKey = "";
function renderRecControl() {
  const r = S.rec;
  const key = `${r.status}|${r.paused}`;
  const el = $("#rec-control");
  if (key !== recCtlKey) {
    recCtlKey = key;
    const hk = S.config?.hotkeys?.[0]?.keys || "";
    if (r.status === "idle") {
      el.innerHTML = `<button class="btn btn-record" data-action="start" title="Start recording ${esc(hk)}">
        <span class="rdot"></span>Record</button>`;
    } else if (r.status === "starting" || r.status === "recording") {
      el.innerHTML = `<div class="rec-pill ${r.paused ? "paused" : ""}">
        <i class="live-dot"></i>
        <span class="timer" id="rc-timer">${fmtTs(r.elapsed)}</span>
        ${r.status === "starting" ? '<span class="status">Starting…</span>' : `
        <div class="mini-meters" title="Input levels">
          <i class="me"><b id="rc-me"></b></i>${r.systemOnly ? "" : '<i class="others"><b id="rc-others"></b></i>'}
        </div>`}
        <button class="btn icon ghost" data-action="pause" title="${r.paused ? "Resume" : "Pause"}" ${r.status === "starting" ? "disabled" : ""}>${r.paused ? I.play : I.pause}</button>
        <button class="btn icon stop" data-action="stop" title="Stop and transcribe">${I.stop}</button>
      </div>`;
    } else {
      el.innerHTML = `<div class="rec-pill"><span class="spinner"></span>
        <span class="status" style="padding-right:10px">${r.status === "stopping" ? "Saving recording…" : "Transcribing…"}</span></div>`;
    }
  }
  const t = $("#rc-timer");
  if (t) t.textContent = fmtTs(r.elapsed);
  updateMeters();
}

const dbPct = (rms) => {
  if (!rms || rms <= 0) return 0;
  const db = 20 * Math.log10(rms);
  return Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
};

function updateMeters() {
  const [me, others] = S.levels;
  // In system-only mode the single channel is "OTHERS", shown on the first bar.
  const first = S.rec.systemOnly ? others : me;
  const a = $("#rc-me"), b = $("#rc-others");
  if (a) a.style.width = dbPct(first) + "%";
  if (b) b.style.width = dbPct(others) + "%";
  const now = Date.now();
  [["me", me, 0], ["others", others, 1]].forEach(([k, v, i]) => {
    const m = $(`#meter-${k}`);
    if (!m) return;
    $(".track b", m).style.width = dbPct(v) + "%";
    $(".db", m).textContent = v > 0 ? `${Math.round(20 * Math.log10(v))} dB` : "silent";
    const silent = isCapturing() && S.rec.status === "recording" && !S.rec.paused && now - S.lastSound[i] > 12000;
    m.classList.toggle("silent", silent);
  });
}

// ---------- router ----------

function go(view, opts = {}) {
  if (S.view === "detail" && view !== "detail") stopAudio();
  S.view = view;
  renderNav();
  const v = $("#view");
  v.className = "view" + (view === "detail" ? " flush" : "");
  v.scrollTop = 0;
  if (view === "recordings") return viewRecordings();
  if (view === "detail") return viewDetail(opts.id, opts.find);
  if (view === "live") return viewLive();
  if (view === "stats") return viewStats();
  if (SETTINGS_PAGES.includes(view)) return viewSettings(view);
}
const SETTINGS_PAGES = ["settings", "dictation", "dictionary", "voices"];
const rerenderSettings = () => { const y = $("#view").scrollTop; viewSettings(S.view); $("#view").scrollTop = y; };

// ---------- recordings list ----------

async function loadItems() {
  S.items = await call("list");
}

function statusChip(it) {
  if ((S.job && S.job.id === it.id) || (S.rec.status === "transcribing" && S.rec.stem === it.id)
      || (S.rec.background || []).includes(it.id)) {
    const p = (S.rec.progress || {})[it.id] || {};
    const pct = typeof p.pct === "number" ? ` ${p.pct}%` : "…";
    return `<span class="chip accent" data-prog="${esc(it.id)}" title="${esc(p.stage || "Transcribing")}"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>Transcribing${pct}</span>`;
  }
  if (it.transcriptPath) return `<span class="chip ok">${I.check}Transcript</span>`;
  if (it.audioPath) return `<span class="chip warn">Not transcribed</span>`;
  return "";
}

function modeChip(it) {
  if (it.imported) {
    const fd = it.imported.fileDate ? new Date(it.imported.fileDate) : null;
    const tip = `Imported from ${it.imported.source || "a file"}${fd ? ` (file dated ${fd.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })})` : ""}`;
    return `<span class="chip" title="${esc(tip)}">Imported</span>`;
  }
  return { call: '<span class="chip">Call</span>', system: '<span class="chip">System audio</span>', transcript: '<span class="chip">Transcript only</span>' }[it.mode] || "";
}

function shareHtml(words) {
  const sh = talkShare(words);
  if (!sh) return "";
  return `<span class="share" title="Share of words: you ${sh.me}% · others ${sh.others}%">
    <span class="bar"><i class="me" style="width:${sh.me}%"></i><i class="others" style="width:${sh.others}%"></i></span>You ${sh.me}%</span>`;
}

function voicesChips(it) {
  const names = it.voices || [];
  const shown = names.slice(0, 3).join(", ") + (names.length > 3 ? ` +${names.length - 3}` : "");
  return (names.length ? `<span class="chip voice" title="Recognized voices">${I.people}${esc(shown)}</span>` : "") +
    (it.newVoices ? `<span class="chip accent" title="Open the recording to name them">${it.newVoices} new voice${it.newVoices === 1 ? "" : "s"}</span>` : "");
}

function rowHtml(it, extra = "") {
  const d = new Date(it.start);
  const canTranscribe = it.audioPath && !it.transcriptPath && !(S.job && S.job.id === it.id);
  const selected = S.select.ids.has(it.id);
  return `<div class="card rec-row ${selected ? "selected" : ""}" data-open="${esc(it.id)}">
    ${S.select.on ? `<span class="selbox ${selected ? "on" : ""}">${selected ? I.check : ""}</span>` : ""}
    <div class="when"><b>${fmtClock(d)}</b><span>${fmtDur(it.duration)}</span></div>
    <div class="body">
      <div class="title ${it.title ? "" : "untitled"}">${esc(titleFor(it))}</div>
      <div class="meta">${statusChip(it)}${modeChip(it)}${it.noteCount ? `<span class="chip note">${I.note}${it.noteCount} note${it.noteCount === 1 ? "" : "s"}</span>` : ""}${voicesChips(it)}${shareHtml(it.words)}</div>
      ${extra || (it.preview ? `<div class="preview">${esc(it.preview)}</div>` : "")}
    </div>
    <div class="right">
      ${canTranscribe ? `<button class="btn" data-transcribe="${esc(it.id)}" ${S.job ? "disabled" : ""}>${I.spark}Transcribe</button>` : ""}
      ${I.chev}
    </div>
  </div>`;
}

async function viewRecordings() {
  setTitle("Recordings", "");
  const v = $("#view");
  if (!S.items.length) await loadItems();
  if (S.view !== "recordings") return;
  const total = S.items.length;
  setTitle("Recordings", total ? `${total} recording${total === 1 ? "" : "s"} · stored on this ${HOST()}` : "");
  v.innerHTML = `
    <div class="search-row">
      <div class="search">${I.search}
        <input id="q" placeholder="Search titles and transcripts…" value="${esc(S.query)}" autocomplete="off" spellcheck="false">
        <span class="kbd">${W("⌘F", "Ctrl+F")}</span>
      </div>
      <button class="btn" id="import-btn" title="Transcribe an audio or video file (mp3, m4a, mp4, mov, webm…)">Import</button>
      <button class="btn" id="select-btn" data-sel="toggle" title="Select recordings to delete (${W("⌘", "Ctrl")}-click a row)">Select</button>
    </div>
    <div id="jobstrip"></div>
    <div id="list"></div>`;
  renderJobStrip();
  $("#import-btn", v)?.addEventListener("click", async () => {
    // Progress now shows in the persistent upload pill (see the "import" event
    // handler), driven by the Python import job — no transient toast here.
    try { await call("importFiles"); }
    catch (e) { toast(String(e.message || e), "err"); }
  });
  const q = $("#q");
  q.addEventListener("input", debounce(async () => {
    S.query = q.value;
    S.results = S.query.trim() ? await call("search", { q: S.query }) : null;
    renderList();
  }, 160));
  if (S.query.trim() && !S.results) S.results = await call("search", { q: S.query });
  renderList();
  paintUploadPill();   // restore the import pill (if a job is in flight) on every entry
}

// Import / transcription progress above the list: an import isn't in the
// list until it's done, so without this nothing showed it was running.
function renderJobStrip() {
  const el = $("#jobstrip");
  if (!el) return;
  const rows = [];
  const title = (id) => { const it = (S.items || []).find((x) => x.id === id); return it ? titleFor(it) : id; };
  const j = S.job;
  if (j && j.kind === "transcribe" && (j.what === "import" || j.id)) {
    rows.push({ verb: j.what === "import" ? "Importing" : "Transcribing", name: j.what === "import" ? j.label : title(j.id),
                stage: j.stage || (j.what === "import" ? "Starting" : "Loading the model"), pct: j.pct, queued: j.queued });
  }
  for (const id of S.rec.background || []) {
    const p = (S.rec.progress || {})[id] || {};
    rows.push({ verb: "Transcribing", name: title(id), stage: p.stage || "Loading the model", pct: p.pct });
  }
  el.innerHTML = rows.map((r) => {
    const pct = typeof r.pct === "number" ? r.pct : null;
    return `<div class="jobstrip">
      <span class="spinner" style="width:12px;height:12px;border-width:2px"></span>
      <div class="js-main">
        <div class="js-line"><b>${r.verb}</b> ${esc(r.name || "")}
          <span class="js-stage">· ${pct !== null ? `${pct}%` : ""} ${esc(r.stage.replace(/^Transcribing\s*/, "") || "…")}</span>
          ${r.queued ? `<span class="js-q">+${r.queued} waiting</span>` : ""}</div>
        <div class="js-bar ${pct === null ? "indet" : ""}"><i style="width:${pct === null ? 30 : pct}%"></i></div>
      </div></div>`;
  }).join("");
}

function renderList() {
  const list = $("#list");
  if (!list) return;
  // Drop selections for recordings that no longer exist.
  const live = new Set(S.items.map((x) => x.id));
  [...S.select.ids].forEach((id) => { if (!live.has(id)) S.select.ids.delete(id); });
  list.classList.toggle("selecting", S.select.on);
  const sb = $("#select-btn");
  if (sb) sb.textContent = S.select.on ? "Done" : "Select";
  renderListInner(list);
  list.insertAdjacentHTML("beforeend", selbarHtml());
}

function renderListInner(list) {
  if (!S.items.length) {
    list.innerHTML = `<div class="empty"><div class="art">${I.live}</div>
      <h3>No recordings yet</h3>
      <p>Start a recording during your next call. Your voice and theirs are captured on separate channels and transcribed on this ${HOST()}.</p>
      <button class="btn primary lg" data-action="start">${I.mic}Start recording</button></div>`;
    return;
  }
  if (S.results) {
    const byId = Object.fromEntries(S.items.map((it) => [it.id, it]));
    if (!S.results.length) {
      list.innerHTML = `<div class="empty"><div class="art">${I.search}</div><h3>No matches</h3><p>Nothing in your titles or transcripts matches “${esc(S.query)}”.</p></div>`;
      return;
    }
    list.innerHTML = `<div class="group-label">${S.results.length} recording${S.results.length === 1 ? "" : "s"} match</div><div class="rec-list">` +
      S.results.map((r) => {
        const it = byId[r.id];
        if (!it) return "";
        const snips = r.snippets.map((ln) => `<div class="snippet"><span class="ts">${ln.t != null ? fmtTs(ln.t) : ""}</span>
          <span>${ln.speaker ? `<b>${esc(speakerLabel(ln))}:</b> ` : ""}${highlight(ln.text, S.query)}</span></div>`).join("");
        const more = r.hits > r.snippets.length ? `<div class="snippet muted">+${r.hits - r.snippets.length} more</div>` : "";
        return rowHtml(it, snips + more);
      }).join("") + "</div>";
    return;
  }
  let html = "", lastDay = "";
  const now = new Date();
  html += `<div class="now-divider"><span>Now · ${fmtClock(now)}</span></div>`;
  for (const it of S.items) {
    const day = dayLabel(new Date(it.start));
    if (day !== lastDay) {
      if (lastDay) html += "</div>";
      html += `<div class="group-label">${esc(day)}</div><div class="rec-list">`;
      lastDay = day;
    }
    html += rowHtml(it);
  }
  list.innerHTML = html + "</div>";
}

// ---------- detail ----------

let audioEl = null;
function stopAudio() {
  if (audioEl) { audioEl.pause(); audioEl.removeAttribute("src"); audioEl.load(); audioEl = null; }
}

function groupTurns(lines) {
  const turns = [];
  lines.forEach((ln, i) => {
    const spk = ln.speaker || null, name = ln.name || null;
    const last = turns[turns.length - 1];
    if (last && last.speaker === spk && last.name === name) last.lines.push({ ...ln, i });
    else turns.push({ speaker: spk, name, lines: [{ ...ln, i }] });
  });
  return turns;
}

async function viewDetail(id, find = "") {
  const v = $("#view");
  v.innerHTML = `<div class="empty"><span class="spinner"></span></div>`;
  const d = await call("detail", { id });
  if (S.view !== "detail") return;
  S.detail = d;
  const it = d.item;
  const start = new Date(it.start);
  setTitle("Recordings", "");
  const sh = talkShare(it.words);
  const turns = groupTurns(d.lines);
  const times = d.lines.map((l, i) => [l.t, i]).filter(([t]) => t != null);
  S.detail.times = times;

  const transcribeLabel = it.transcriptPath ? "Re-transcribe" : "Transcribe";
  v.innerHTML = `
    <div class="detail-head">
      <button class="btn icon ghost back" data-nav="recordings" title="Back to recordings">${I.back}</button>
      <div style="flex:1;min-width:0">
        <div class="detail-title" id="dtitle" contenteditable="plaintext-only" spellcheck="false"
             data-placeholder="${esc(titleFor({ ...it, title: "" }))}">${esc(it.title)}</div>
        <div class="detail-meta">
          <span>${esc(start.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" }))}</span>
          <span>·</span><span>${fmtClock(start)}</span>
          ${it.duration ? `<span>·</span><span>${fmtDur(it.duration)}</span>` : ""}
          ${it.words.total ? `<span>·</span><span>${fmtNum(it.words.total)} words</span>` : ""}
          ${it.noteCount ? `<span>·</span><span>${it.noteCount} note${it.noteCount === 1 ? "" : "s"}</span>` : ""}
          ${it.imported ? `<span>·</span><span>from ${esc(it.imported.source || "a file")}${it.imported.fileDate ? `, dated ${esc(new Date(it.imported.fileDate).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }))}` : ""}</span>` : ""}
          ${modeChip(it)} ${statusChip(it)}
        </div>
      </div>
    </div>
    <div class="toolbar">
      <button class="btn" data-d="copy" ${it.transcriptPath ? "" : "disabled"}>${I.copy}Copy transcript</button>
      <button class="btn" data-d="open" ${it.transcriptPath ? "" : "disabled"}>${I.doc}Open in editor</button>
      <button class="btn" data-d="reveal">${I.folder}${W("Show in Finder", "Show in File Explorer")}</button>
      ${it.audioPath ? `<button class="btn" data-d="transcribe" ${S.job ? "disabled" : ""}>${I.spark}${transcribeLabel}</button>` : ""}
      <span class="sp"></span>
      ${d.lines.length ? `<div class="findbar"><input id="find" placeholder="Find in transcript" value="${esc(find)}" spellcheck="false"><span class="count" id="findcount"></span></div>` : ""}
      <button class="btn danger" data-d="trash" title="Move to ${TRASH()}">${I.trash}</button>
    </div>
    ${sh && it.mode !== "system" ? `
    <div class="card talk-card">
      <div class="who"><i class="sw" style="background:var(--me)"></i>You <b>${sh.me}%</b></div>
      <div class="bigbar"><i style="width:${sh.me}%;background:var(--me)"></i><i style="width:${sh.others}%;background:var(--others)"></i></div>
      <div class="who"><b>${sh.others}%</b> Others<i class="sw" style="background:var(--others)"></i></div>
    </div>` : ""}
    ${voicesCardHtml(d)}
    <div class="transcript-wrap" id="twrap">
      ${d.lines.length ? `<div class="transcript" id="transcript">${turns.map((t) => `
        <div class="turn ${{ ME: "me", OTHERS: "others", NOTE: "note" }[t.speaker] || "none"}">
          <div class="who">${t.speaker ? `<span class="spk ${isNewVoice(t.name) ? "new" : ""}" title="${esc(speakerLabel(t))}">${esc(speakerLabel(t).toUpperCase())}</span>` : ""}
            ${t.lines[0].t != null ? `<span class="t">${fmtTs(t.lines[0].t)}</span>` : ""}</div>
          <div class="lines">${t.lines.map((l) => t.speaker === "NOTE"
            ? `<span class="seg" data-i="${l.i}" ${l.t != null && d.audioUrl ? `data-t="${l.t}"` : ""}><span class="ntext">${esc(l.text)}</span><button class="note-edit" data-edit-note="${l.i}" title="Fix this note (updates the transcript)">${I.pencil}</button></span>`
            : `<span class="seg" data-i="${l.i}" ${l.t != null && d.audioUrl ? `data-t="${l.t}"` : ""}>${esc(l.text)}</span>`).join(" ")}</div>
        </div>`).join("")}</div>`
      : `<div class="empty"><div class="art">${I.doc}</div><h3>No transcript yet</h3>
          <p>${it.audioPath ? "Transcribe this recording on-device. Long meetings can take a few minutes." : "This transcript file is empty."}</p>
          ${it.audioPath ? `<button class="btn primary lg" data-d="transcribe" ${S.job ? "disabled" : ""}>${I.spark}Transcribe now</button>` : ""}</div>`}
    </div>
    ${d.audioUrl ? `
    <div class="player">
      <audio id="audio" preload="metadata" src="${esc(d.audioUrl)}"></audio>
      <button class="btn icon ghost" data-p="rew" title="Back 15 seconds">${I.rew}</button>
      <button class="play" data-p="play" title="Play / pause (Space)">${I.play}</button>
      <button class="btn icon ghost" data-p="fwd" title="Forward 15 seconds">${I.fwd}</button>
      <span class="time" id="ptime">00:00 / ${fmtTs(it.duration)}</span>
      <input type="range" id="pseek" min="0" max="1000" value="0">
      <select class="rate" id="prate" title="Playback speed">
        <option value="1">1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option>
      </select>
      <label class="follow" title="Keep the spoken line in view"><span class="switch"><input type="checkbox" id="pfollow" checked><span></span></span>Follow</label>
    </div>` : ""}`;

  wireDetail(it);
  if (find) runFind(find, true);
}

// Voices recognised on the OTHERS channel. A new voice ("Speaker 1") gets a
// name field; naming it relabels the transcript and saves the voiceprint so
// the next meeting with that person is labelled automatically.
function voicesCardHtml(d) {
  const sp = d.speakers || [];
  if (!sp.length) return "";
  const fresh = sp.filter((s) => !s.known).length;
  return `<div class="card voices-card">
    <div class="vhead"><b>${I.people}Voices</b><span class="muted">${fresh
      ? `Who ${fresh === 1 ? "is this" : "are these"}? Name ${fresh === 1 ? "the new voice" : "new voices"} once — EchoWrite recognizes them in future meetings.`
      : "Recognized from saved voices. Wrong person? Rename to correct it."}</span></div>
    ${sp.map((s, i) => `<div class="voice ${s.known ? "" : "new"}" data-voice="${i}">
      <button class="btn icon ghost" data-voice-play="${i}" title="Play a sample" ${d.audioUrl && s.sample ? "" : "disabled"}>${I.play}</button>
      <div class="vname">${s.known
        ? `<b>${esc(s.label)}</b>`
        : `<input class="vinput" data-voice-input="${i}" placeholder="Name ${esc(s.label)}…" spellcheck="false" maxlength="40">`}
        <span class="muted">${s.known ? "" : `${esc(s.label)} · `}${fmtDur(s.seconds)} · ${fmtNum(s.words)} words</span></div>
      ${s.known
        ? `<button class="btn ghost" data-voice-rename="${i}" title="Not ${esc(s.label)}? Rename">${I.pencil}Rename</button>`
        : `<button class="btn primary" data-voice-save="${i}">Save</button>`}
    </div>`).join("")}
  </div>`;
}

async function saveVoice(i, name) {
  const s = S.detail?.speakers?.[i];
  if (!s || !name.trim()) return;
  const r = await call("nameVoice", { id: S.detail.item.id, label: s.label, name });
  const lines = `${r.lines} line${r.lines === 1 ? "" : "s"} relabelled`;
  if (r.saved) toast(`Saved ${name.trim()} · ${lines}`);
  else toast(`${lines}. Voice not saved: these lines sound like more than one person, so it would blur ${name.trim()}’s voiceprint.`, "err");
  go("detail", { id: S.detail.item.id });
}

function renameVoice(i) {
  const s = S.detail?.speakers?.[i];
  const row = $(`[data-voice="${i}"]`);
  if (!s || !row) return;
  $(".vname b", row).outerHTML = `<input class="vinput" data-voice-input="${i}" value="${esc(s.label)}" spellcheck="false" maxlength="40">`;
  $("[data-voice-rename]", row).outerHTML = `<button class="btn primary" data-voice-save="${i}">Save</button>`;
  const inp = $("input", row);
  inp.focus();
  inp.select();
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); if (inp.value.trim() !== s.label) saveVoice(i, inp.value); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); go("detail", { id: S.detail.item.id }); }
  });
}

let sampleEnd = null;   // stop playback at the end of a voice sample
function playSample(i) {
  const s = S.detail?.speakers?.[i];
  if (!audioEl || !s?.sample) return;
  audioEl.currentTime = s.sample[0];
  sampleEnd = s.sample[1];
  audioEl.play();
}

function wireDetail(it) {
  $$("[data-voice-input]").forEach((inp) => inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); saveVoice(Number(inp.dataset.voiceInput), inp.value); }
  }));

  const title = $("#dtitle");
  const original = it.title;
  title.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); title.blur(); }
    if (e.key === "Escape") { title.textContent = original; title.blur(); }
  });
  title.addEventListener("blur", async () => {
    const t = title.textContent.trim();
    if (t === (S.detail.item.title || "")) return;
    await call("rename", { id: it.id, title: t });
    S.detail.item.title = t;
    const li = S.items.find((x) => x.id === it.id);
    if (li) li.title = t || li.autoTitle;
    toast(t ? "Renamed" : "Title cleared");
  });

  const find = $("#find");
  if (find) {
    find.addEventListener("input", debounce(() => runFind(find.value, true), 120));
    find.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); stepFind(e.shiftKey ? -1 : 1); } });
  }

  audioEl = $("#audio");
  if (!audioEl) return;
  const seek = $("#pseek"), ptime = $("#ptime"), playBtn = $('[data-p="play"]');
  let dragging = false, activeIdx = -1;
  const dur = () => (isFinite(audioEl.duration) ? audioEl.duration : it.duration || 0);
  audioEl.addEventListener("play", () => (playBtn.innerHTML = I.pause));
  audioEl.addEventListener("pause", () => (playBtn.innerHTML = I.play));
  audioEl.addEventListener("error", () => toast("Couldn't play this audio file", "err"));
  audioEl.addEventListener("timeupdate", () => {
    const t = audioEl.currentTime;
    if (sampleEnd != null && t >= sampleEnd) { sampleEnd = null; audioEl.pause(); }
    if (!dragging && dur()) seek.value = String(Math.round((t / dur()) * 1000));
    ptime.textContent = `${fmtTs(t)} / ${fmtTs(dur())}`;
    const idx = activeLine(t);
    if (idx !== activeIdx) {
      $$(".seg.active").forEach((s) => s.classList.remove("active"));
      activeIdx = idx;
      const seg = idx >= 0 ? $(`.seg[data-i="${idx}"]`) : null;
      if (seg) {
        seg.classList.add("active");
        if ($("#pfollow").checked && !audioEl.paused) seg.scrollIntoView({ block: "center", behavior: "smooth" });
      }
    }
  });
  audioEl.addEventListener("seeking", () => { if (sampleEnd != null && (audioEl.currentTime > sampleEnd || audioEl.currentTime < sampleEnd - 60)) sampleEnd = null; });
  seek.addEventListener("input", () => { dragging = true; ptime.textContent = `${fmtTs((seek.value / 1000) * dur())} / ${fmtTs(dur())}`; });
  seek.addEventListener("change", () => { audioEl.currentTime = (seek.value / 1000) * dur(); dragging = false; });
  $("#prate").addEventListener("change", (e) => (audioEl.playbackRate = Number(e.target.value)));
}

function activeLine(t) {
  const times = S.detail?.times || [];
  let lo = 0, hi = times.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid][0] <= t + 0.15) { ans = times[mid][1]; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

let findMarks = [], findPos = -1;
function runFind(q, scroll) {
  const lines = S.detail?.lines || [];
  $$(".seg").forEach((s) => {
    const target = $(".ntext", s) || s;   // notes keep their edit button
    target.innerHTML = highlight(lines[s.dataset.i].text, q.trim() ? q : "");
  });
  findMarks = $$("#transcript mark");
  findPos = -1;
  const c = $("#findcount");
  if (c) c.textContent = q.trim() ? `${findMarks.length} found` : "";
  if (scroll && findMarks.length) stepFind(1);
}
function stepFind(dir) {
  if (!findMarks.length) return;
  findMarks.forEach((m) => (m.style.outline = ""));
  findPos = (findPos + dir + findMarks.length) % findMarks.length;
  const m = findMarks[findPos];
  m.style.outline = "2px solid var(--warn)";
  m.scrollIntoView({ block: "center", behavior: "smooth" });
  $("#findcount").textContent = `${findPos + 1} of ${findMarks.length}`;
}

async function detailAction(kind) {
  const it = S.detail?.item;
  if (!it) return;
  if (kind === "copy") { await call("copyTranscript", { id: it.id }); toast("Transcript copied"); }
  if (kind === "open") call("openTranscript", { id: it.id });
  if (kind === "reveal") call("reveal", { id: it.id });
  if (kind === "transcribe") {
    const target = it.audioPath.replace(/\.wav$/i, ".transcript.txt");
    const engine = S.config?.settings?.engine === "whisper" ? "Whisper" : "Parakeet";
    if (it.transcriptPath) {
      const overwrites = target === it.transcriptPath;
      const ok = await confirmModal({
        title: "Transcribe again?",
        body: overwrites
          ? `The current transcript is replaced by a new ${engine} transcript.`
          : `A new ${engine} transcript is written next to the audio. Your existing transcript file is kept.`,
        list: [target.split("/").pop()],
        ok: "Transcribe",
      });
      if (!ok) return;
    }
    await call("transcribe", { id: it.id });
    toast("Transcription started");
    go("detail", { id: it.id });
  }
  if (kind === "trash") {
    audioEl?.pause();                           // pause only: Cancel must leave the player working
    if (await trashRecordings([it.id])) { stopAudio(); go("recordings"); }
  }
}

// ---------- delete (one or many) ----------

// Confirm, then move every file of each recording to the macOS Trash.
// Returns true if anything was trashed.
async function trashRecordings(ids) {
  if (!ids.length) return false;
  const pv = await call("trashPreview", { ids });
  const byId = Object.fromEntries(S.items.map((x) => [x.id, x]));
  const names = ids.map((id) => (byId[id] ? titleFor(byId[id]) : id));
  const many = ids.length > 1;
  const list = many
    ? [...names.slice(0, 8), ...(names.length > 8 ? [`…and ${names.length - 8} more`] : [])]
    : pv.files.map((f) => f.split("/").pop());
  if (pv.busy.length) list.push(`${pv.busy.length} still being recorded or transcribed will be skipped`);
  const ok = await confirmModal({
    title: many ? `Move ${ids.length} recordings to the ${TRASH()}?` : `Move to ${TRASH()}?`,
    body: `${pv.files.length} file${pv.files.length === 1 ? "" : "s"} (${fmtBytes(pv.bytes)}) go to the ${W("macOS Trash", "Recycle Bin")} — you can restore them from there.`,
    list,
    ok: `Move to ${TRASH()}`,
    danger: true,
  });
  if (!ok) return false;
  const res = await call("trash", { ids });
  const gone = new Set(res.trashed);
  S.items = S.items.filter((x) => !gone.has(x.id));
  if (S.results) S.results = S.results.filter((r) => !gone.has(r.id));
  gone.forEach((id) => S.select.ids.delete(id));
  if (res.errors.length) {
    const first = res.errors[0];
    toast(`${res.trashed.length ? `${res.trashed.length} moved to ${TRASH()}, ` : ""}${res.errors.length} couldn't be deleted — ${first.error}`, "err");
  } else {
    toast(res.trashed.length > 1 ? `Moved ${res.trashed.length} recordings to ${TRASH()}` : `Moved to ${TRASH()}`);
  }
  return res.trashed.length > 0;
}

// ---------- multi-select in the recordings list ----------

function setSelectMode(on) {
  S.select.on = on;
  if (!on) { S.select.ids.clear(); S.select.anchor = null; }
  renderList();
}

function toggleSelect(id, range) {
  const sel = S.select;
  if (!sel.on) sel.on = true;
  const visible = $$("#list [data-open]").map((r) => r.dataset.open);
  if (range && sel.anchor && visible.includes(sel.anchor)) {
    const [a, b] = [visible.indexOf(sel.anchor), visible.indexOf(id)].sort((x, y) => x - y);
    visible.slice(a, b + 1).forEach((v) => sel.ids.add(v));
  } else {
    sel.ids.has(id) ? sel.ids.delete(id) : sel.ids.add(id);
    sel.anchor = id;
  }
  renderList();
}

function selectAllVisible() {
  S.select.on = true;
  $$("#list [data-open]").forEach((r) => S.select.ids.add(r.dataset.open));
  renderList();
}

async function deleteSelected() {
  const ids = [...S.select.ids];
  if (await trashRecordings(ids)) {
    if (!S.select.ids.size) S.select.on = false;
    setTitle("Recordings", `${S.items.length} recordings · stored on this ${HOST()}`);
  }
  renderList();
}

function selbarHtml() {
  if (!S.select.on) return "";
  const byId = Object.fromEntries(S.items.map((x) => [x.id, x]));
  const n = S.select.ids.size;
  const bytes = [...S.select.ids].reduce((t, id) => t + (byId[id]?.sizeBytes || 0), 0);
  return `<div class="selbar">
    <span><b>${n}</b> selected${n ? ` · ${fmtBytes(bytes)}` : ""}</span>
    <span class="muted">${W("⌘-click or ⇧-click rows · ⌘A selects all", "Ctrl-click or Shift-click rows · Ctrl+A selects all")}</span>
    <span class="sp"></span>
    <button class="btn" data-sel="all">Select all</button>
    <button class="btn danger" data-sel="delete" ${n ? "" : "disabled"}>${I.trash}Move to ${TRASH()}</button>
    <button class="btn ghost" data-sel="cancel">Done</button>
  </div>`;
}

// ---------- live / record ----------

function viewLive() {
  const r = S.rec, cfg = S.config || {};
  const st = cfg.settings || {};
  const v = $("#view");
  if (r.status === "idle") {
    setTitle("Record", `Capture a call on this ${HOST()}`);
    const dev = cfg.devices || {};
    const micOk = st.system_only || dev.micPresent;
    const sysOk = dev.systemPresent;
    const items = [
      !st.system_only && { ok: micOk, label: "Your microphone", value: micOk ? dev.micName : `${dev.micName || "None"} — not connected` },
      { ok: sysOk, label: "System audio capture", value: sysOk ? dev.systemName : "Needs macOS 14.2 or later" },
    ].filter(Boolean);
    v.innerHTML = `
      <div class="card ready">
        <div class="art">${I.logo}</div>
        <h2>Ready to record</h2>
        <p>${st.system_only ? `System-audio-only mode: captures what your ${HOST()} plays (podcasts, lectures).` : "Your voice goes to the left channel, everyone else to the right — so the transcript knows who said what."}</p>
        <div class="segmented" id="mode">
          <button data-mode="call" class="${st.system_only ? "" : "on"}">${"Call"}</button>
          <button data-mode="system" class="${st.system_only ? "on" : ""}">System audio only</button>
        </div>
        <div style="margin-top:20px">
          <button class="btn btn-record lg" data-action="start" ${sysOk && micOk ? "" : "disabled"}><span class="rdot"></span>Start recording</button>
          ${WIN() && !cfg.hotkeys?.length ? "" : `<div class="muted" style="margin-top:10px;font-size:12px">or press <span class="kbd">${esc(cfg.hotkeys?.[0]?.keys || "")}</span> anywhere</div>`}
        </div>
        <div class="checklist">
          ${items.map((x) => `<div class="item ${x.ok ? "ok" : "bad"}">${x.ok ? I.checkCircle : I.alert}<span>${esc(x.label)}</span><span class="v" title="${esc(x.value)}">${esc(x.value)}</span></div>`).join("")}
          <div class="item">${I.clock}<span>Auto-stop after silence</span><span class="v">${st.auto_stop_minutes ? `${st.auto_stop_minutes} min` : "Off"}</span></div>
          <div class="item">${I.spark}<span>Live transcript preview</span><span class="v">${st.live ? "On" : "Off"}</span></div>
        </div>
        ${!sysOk || !micOk ? `<p style="margin:16px 0 0"><button class="btn" data-nav="settings">${I.gear}Choose devices in Settings</button></p>` : ""}
      </div>`;
    $$("#mode button").forEach((b) => b.addEventListener("click", async () => {
      await call("setSetting", { key: "system_only", value: b.dataset.mode === "system" });
    }));
    return;
  }

  setTitle("Record", r.status === "transcribing" ? "Transcribing on-device…" : r.status === "stopping" ? "Saving…" : r.systemOnly ? "System audio only" : "Call recording");
  const capturing = isCapturing();
  resetTypewriter();   // re-render shows every line in full
  // Phase changes re-render this view; don't lose a half-typed note.
  const noteDraft = $("#note-input")?.value || "";
  const noteFocused = document.activeElement?.id === "note-input";
  if (capturing && (r.noteCount || 0) > S.notes.length) {
    call("notes").then((n) => { S.notes = n.map(withCid); if (S.view === "live") viewLive(); });
  }
  v.innerHTML = `
    <div class="live-grid">
      <div class="live-side">
        <div class="card live-hero ${r.paused ? "paused" : ""}">
          ${capturing ? `<span class="state"><i></i>${r.paused ? "Paused" : r.status === "starting" ? "Starting…" : "Recording"}</span>`
                      : `<span class="state"><span class="spinner"></span>${r.status === "stopping" ? "Saving recording" : "Transcribing"}</span>`}
          <div class="big-timer" id="big-timer">${fmtTs(r.elapsed)}</div>
          <div class="muted" style="font-size:12px">${r.autoStop ? `Auto-stops after ${r.autoStop} min of silence` : "&nbsp;"}</div>
          ${capturing ? `<div class="actions">
            <button class="btn" data-action="pause" ${r.status === "starting" ? "disabled" : ""}>${r.paused ? I.play + "Resume" : I.pause + "Pause"}</button>
            <button class="btn btn-record" data-action="stop">${I.stop}Stop</button></div>` : ""}
        </div>
        ${capturing ? `<div class="card meters">
          ${r.systemOnly ? "" : `<div class="meter me" id="meter-me"><div class="lbl"><b>${I.mic}You</b><span class="db">–</span></div><div class="track"><b></b></div><div class="hint">No sound from your mic — check mute and the selected device.</div></div>`}
          <div class="meter others" id="meter-others"><div class="lbl"><b>${I.speaker}${r.systemOnly ? "System audio" : "Others"}</b><span class="db">–</span></div><div class="track"><b></b></div><div class="hint">${W("No system audio yet — is anything playing? (System Audio Recording permission?)", "No system audio yet — is anything playing?")}</div></div>
        </div>` : ""}
        ${notesCardHtml(capturing)}
      </div>
      <div class="card live-feed">
        <div class="head">${I.spark}Live transcript <span class="chip">${r.live ? "Rough preview" : "Off"}</span></div>
        <div class="lines" id="live-lines">${r.live ? liveLinesHtml() : `<div class="empty" style="padding:40px 10px"><p>Live preview is off for this recording. Turn it on in Settings to see a rough transcript while you record. The final transcript is produced either way.</p></div>`}</div>
      </div>
    </div>`;
  if (r.live && S.live.length) { const l = $("#live-lines"); l.scrollTop = l.scrollHeight; }
  updateMeters();
  wireNotes();
  const ni = $("#note-input");
  if (ni) { ni.value = noteDraft; if (noteFocused) ni.focus(); }
}

// ---------- notes (typed during a recording) ----------

// Notes carry a client-side id (cid) so edits/deletes find their list item
// and live-feed line even after earlier notes were deleted.
let noteCid = 0;
const withCid = (n) => (n.cid ? n : { ...n, cid: ++noteCid });
const noteHtml = (n, editable) => `<div class="note-item" data-cid="${n.cid}"><span class="nt">${fmtTs(n.t)}</span>
  <span class="ntext">${esc(n.text)}</span>${editable ? `<button class="note-edit" data-live-note="${n.cid}" title="Fix this note">${I.pencil}</button>` : ""}</div>`;

// Inline editor shared by the Record view and the transcript view. Resolves
// to the new text, "" to delete (after confirming), or null if cancelled.
function editInline(host, text) {
  return new Promise((resolve) => {
    const prev = host.innerHTML;
    host.innerHTML = `<span class="note-editor"><input value="${esc(text)}" spellcheck="true">
      <span class="muted">Enter to save · Esc to cancel</span></span>`;
    const input = $("input", host);
    input.focus();
    input.setSelectionRange(text.length, text.length);
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const v = input.value.trim();
      if (!save || v === text) { host.innerHTML = prev; return resolve(null); }
      if (!v) {
        const ok = await confirmModal({ title: "Delete this note?", body: text, ok: "Delete", danger: true });
        if (!ok) { host.innerHTML = prev; return resolve(null); }
      }
      resolve(v);
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); finish(true); }
      if (e.key === "Escape") { e.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => finish(true));
  });
}

async function editLiveNote(cid) {
  const i = S.notes.findIndex((n) => n.cid === cid);
  const item = $(`.note-item[data-cid="${cid}"]`);
  if (i < 0 || !item) return;
  const text = await editInline($(".ntext", item), S.notes[i].text);
  if (text === null) return;
  try {
    await call("editLiveNote", { index: i, text });
  } catch (_) { return viewLive(); }
  const feed = $(`#live-lines .live-line.note[data-cid="${cid}"]`);
  if (text) {
    S.notes[i].text = text;
    $(".ntext", item).textContent = text;
    if (feed) feed.lastElementChild.textContent = text;
    toast("Note updated");
  } else {
    S.notes.splice(i, 1);
    item.remove();
    feed?.remove();
    const cnt = $(".notes-head .muted");
    if (cnt) cnt.textContent = `${S.notes.length} added`;
    toast("Note deleted");
  }
}

async function editTranscriptNote(i) {
  const d = S.detail;
  const line = d?.lines[i];
  const seg = $(`.seg[data-i="${i}"]`);
  if (!line || !seg) return;
  const text = await editInline($(".ntext", seg), line.text);
  if (text === null) return;
  try {
    await call("editNote", { id: d.item.id, t: line.t, old: line.text, text });
  } catch (e) {
    $(".ntext", seg).textContent = line.text;   // put the note back; the editor is gone
    toast(`Couldn't save the note: ${e.message || e}`, "err");
    return;
  }
  if (!text) { toast("Note deleted"); return go("detail", { id: d.item.id }); }
  line.text = text;
  $(".ntext", seg).textContent = text;
  toast("Note updated in the transcript");
}

function notesCardHtml(capturing) {
  if (!capturing && !S.notes.length) return "";
  return `<div class="card notes-card">
    <div class="notes-head">${I.note}<b>Notes</b><span class="muted">${S.notes.length ? `${S.notes.length} added` : "added to the transcript at this moment"}</span></div>
    ${capturing ? `<div class="note-compose">
      <textarea id="note-input" rows="2" placeholder="Type a note, press Enter to add it…" spellcheck="true"></textarea>
      <button class="btn primary" id="note-add" title="Add note (Enter)">${I.check}</button>
    </div>
    <div class="note-hint muted">Stamped at the current recording time · <span class="kbd">${esc(S.config?.hotkeys?.find((h) => h.label.startsWith("Add a note"))?.keys || "")}</span> jumps here from any app</div>` : ""}
    <div class="note-list" id="note-list">${S.notes.slice().reverse().map((n) => noteHtml(n, capturing)).join("")}</div>
  </div>`;
}

function wireNotes() {
  const input = $("#note-input");
  if (!input) return;
  const add = async () => {
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    try {
      const note = withCid(await call("addNote", { text }));
      S.notes.push(note);
      $("#note-list")?.insertAdjacentHTML("afterbegin", noteHtml(note, true));
      const cnt = $(".notes-head .muted");
      if (cnt) cnt.textContent = `${S.notes.length} added`;
      const box = $("#live-lines");
      if (box && S.rec.live) {
        $("#live-wait")?.remove();
        box.insertAdjacentHTML("beforeend", `<div class="live-line note" data-cid="${note.cid}"><span class="spk">NOTE</span><span>${esc(note.text)}</span></div>`);
        box.scrollTop = box.scrollHeight;
      }
    } catch (_) { input.value = text; }   // call() already showed the error
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); add(); }
  });
  $("#note-add").addEventListener("click", add);
}

function focusNote() {
  const input = $("#note-input");
  if (input) { input.focus(); input.scrollIntoView({ block: "nearest" }); }
}

function liveLinesHtml() {
  if (!S.live.length) return `<div class="muted" id="live-wait" style="padding:6px 0">Listening… lines appear every few seconds.</div>`;
  return S.live.map(liveLineHtml).join("");
}
const liveSpk = (l) => (l.speaker === "ME" ? "YOU" : l.name ? l.name.toUpperCase() : "OTHERS");
// Others' chips are clickable while recording: name (or fix) that voice.
const liveChip = (l) => l.speaker === "OTHERS" && l.id != null
  ? `<span class="spk nameable" data-live-voice="${l.id}" title="Who is this? Click to name the voice">${esc(liveSpk(l))}</span>`
  : `<span class="spk">${esc(liveSpk(l))}</span>`;
const liveLineHtml = (l) => `<div class="live-line ${l.speaker === "ME" ? "me" : "others"}" ${l.id != null ? `data-uid="${l.id}"` : ""}>${l.speaker ? liveChip(l) : ""}<span>${esc(l.text)}</span></div>`;

// ---------- stats ----------

const statsTabs = () => `<div class="segmented" id="statsTab" style="margin:0 0 16px">
  <button data-tab="dictation" class="${S.statsTab === "dictation" ? "on" : ""}">Dictation</button>
  <button data-tab="meetings" class="${S.statsTab === "meetings" ? "on" : ""}">Meetings</button>
  <button data-tab="history" class="${S.statsTab === "history" ? "on" : ""}">History</button></div>`;
function wireStatsTabs(v) {
  $$("#statsTab button", v).forEach((b) => b.addEventListener("click", () => { S.statsTab = b.dataset.tab; viewStats(); }));
}

async function viewStats() {
  setTitle("Stats", `Everything here was computed on this ${HOST()}`);
  S.statsTab = S.statsTab || "dictation";
  if (S.statsTab === "dictation") return viewDictationStats();
  if (S.statsTab === "history") return viewHistory();
  const v = $("#view");
  const s = (S.stats = await call("stats"));
  if (S.view !== "stats" || S.statsTab !== "meetings") return;
  const share = talkShare({ ME: s.wordsMe, OTHERS: s.wordsOthers }) || { me: 0, others: 0 };
  const maxH = Math.max(0.5, ...s.weekly.map((w) => w.hours));
  const W = 560, H = 170, pad = 26, bw = (W - pad) / s.weekly.length;
  const bars = s.weekly.map((w, i) => {
    const h = (w.hours / maxH) * (H - 34);
    const x = pad + i * bw + bw * 0.2, y = H - 20 - h;
    const d = new Date(w.week + "T00:00:00");
    const lbl = d.toLocaleDateString([], { day: "numeric", month: "short" });
    return `<g><rect class="bar ${i === s.weekly.length - 1 ? "cur" : ""}" x="${x}" y="${y}" width="${bw * 0.6}" height="${Math.max(h, w.hours ? 2 : 0)}" rx="5">
      <title>Week of ${lbl}: ${w.hours.toFixed(1)} h · ${w.count} recording${w.count === 1 ? "" : "s"}</title></rect>
      <text x="${x + bw * 0.3}" y="${H - 4}" text-anchor="middle">${lbl}</text>
      ${w.hours ? `<text x="${x + bw * 0.3}" y="${y - 5}" text-anchor="middle">${w.hours.toFixed(1)}</text>` : ""}</g>`;
  }).join("");
  const grid = [0, 0.5, 1].map((f) => {
    const y = H - 20 - f * (H - 34);
    return `<line class="grid" x1="${pad}" x2="${W}" y1="${y}" y2="${y}"/><text x="0" y="${y + 3}">${(f * maxH).toFixed(1)}h</text>`;
  }).join("");
  const C = 2 * Math.PI * 44, meLen = (share.me / 100) * C;

  v.innerHTML = statsTabs() + `
    <div class="tiles">
      <div class="card tile hero"><div class="k">${I.list}Recordings</div><div class="v">${fmtNum(s.count)}</div><div class="s">${s.untranscribed ? `${s.untranscribed} not transcribed yet` : "All transcribed"}</div></div>
      <div class="card tile"><div class="k">${I.clock}Time recorded</div><div class="v">${s.hours.toFixed(1)}<small>h</small></div><div class="s">avg ${Math.round(s.avgMinutes)} min per recording</div></div>
      <div class="card tile"><div class="k">${I.words}Words transcribed</div><div class="v">${s.words >= 1e6 ? (s.words / 1e6).toFixed(1) + "<small>M</small>" : s.words >= 1e4 ? Math.round(s.words / 1e3) + "<small>k</small>" : fmtNum(s.words)}</div><div class="s">${fmtNum(s.wordsMe)} by you</div></div>
      <div class="card tile"><div class="k">${I.people}Your talk share</div><div class="v">${share.me}<small>%</small></div><div class="s">of words in calls</div></div>
    </div>
    <div class="two-col">
      <div class="card panel chart">
        <h3>Hours recorded per week</h3><div class="sub">Last ${s.weekly.length} weeks</div>
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
          <defs><linearGradient id="gradBar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6a4ff0"/><stop offset="1" stop-color="#3b6cf0"/></linearGradient></defs>
          ${grid}${bars}
        </svg>
      </div>
      <div class="card panel">
        <h3>Who talks</h3><div class="sub">All calls, by words spoken</div>
        <div class="donut-wrap">
          <svg viewBox="0 0 120 120">
            <circle cx="60" cy="60" r="44" fill="none" stroke="var(--others)" stroke-width="16"/>
            <circle cx="60" cy="60" r="44" fill="none" stroke="var(--me)" stroke-width="16" stroke-dasharray="${meLen} ${C}" transform="rotate(-90 60 60)" stroke-linecap="butt"/>
            <text x="60" y="58" text-anchor="middle" font-size="19" font-weight="700" fill="var(--text)">${share.me}%</text>
            <text x="60" y="74" text-anchor="middle" font-size="10" fill="var(--muted)">you</text>
          </svg>
          <div class="legend">
            <div class="row"><i class="sw" style="background:var(--me)"></i>You<b>&nbsp;${fmtNum(s.wordsMe)}</b></div>
            <div class="row"><i class="sw" style="background:var(--others)"></i>Others<b>&nbsp;${fmtNum(s.wordsOthers)}</b></div>
          </div>
        </div>
      </div>
    </div>
    <div class="two-col">
      <div class="card privacy-card">
        <div class="art">${I.lock}</div>
        <div><h3>100% on-device</h3>
        <p>${fmtNum(s.count)} recordings and ${s.hours.toFixed(1)} hours of audio, transcribed by ${esc(S.config?.engineLabel || "local models")} on this ${HOST()}. Zero cloud API calls, zero uploads.</p></div>
      </div>
      <div class="card panel">
        <h3>${I.disk.replace("<svg", '<svg width="15" height="15" style="vertical-align:-2px;margin-right:6px"')}Storage</h3>
        <div class="sub">48 kHz 16-bit audio uses ~0.7 GB per hour</div>
        <div style="font-size:24px;font-weight:500;letter-spacing:-.5px">${fmtBytes(s.storageBytes)}</div>
        <div class="muted" style="font-size:12px;margin:2px 0 12px">${fmtBytes(s.audioBytes)} audio · ${fmtBytes(Math.max(0, s.storageBytes - s.audioBytes))} transcripts</div>
        <button class="btn" data-action="openFolder">${I.folder}Open recordings folder</button>
      </div>
    </div>`;
  wireStatsTabs(v);
}

async function viewDictationStats(opts = {}) {
  const v = $("#view");
  const animate = opts.animate !== false;          // a live refresh after a dictation doesn't replay it
  const d = await call("dictationStats");
  if (S.view !== "stats" || S.statsTab !== "dictation") return;
  if (!d.count) {
    v.innerHTML = statsTabs() + `<div class="card panel"><h3>No dictations yet</h3>
      <div class="sub">Hold ${esc(S.config?.dictation?.shortcut || "fn")} in any app, speak, and let go. Your words, speed, streaks and favourite apps show up here — counted on this ${HOST()}, without storing what you said.</div></div>`;
    return wireStatsTabs(v);
  }
  const big = (n) => n >= 1e6 ? (n / 1e6).toFixed(1) + "<small>M</small>" : n >= 1e4 ? Math.round(n / 1e3) + "<small>k</small>" : fmtNum(n);
  const dur = (m) => m >= 60 ? `${(m / 60).toFixed(1)}<small>h</small>` : `${Math.round(m)}<small>min</small>`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const maxDay = Math.max(1, ...d.heatmap.flat().map((c) => c.words));
  const now = new Date(), todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const cells = d.heatmap.flat();
  const heat = d.heatmap.map((wk, wi) => `<div class="hm-col" style="--c:${wi}">${wk.map((c, k) => {
    const lv = c.words ? Math.min(4, 1 + Math.floor((c.words / maxDay) * 3.999)) : 0;
    const future = c.date > todayIso;
    return `<i class="hm l${lv}${future ? " fut" : ""}${c.date === todayIso ? " today" : ""}" data-day="${wi * 7 + k}"${future ? "" : ` tabindex="0" role="button" aria-label="${c.date}: ${fmtNum(c.words)} words"`}></i>`;
  }).join("")}</div>`).join("");
  const maxH = Math.max(1, ...d.hours);
  const W = 560, H = 120, bw = W / 24;
  const hourBars = d.hours.map((w, h) => {
    const bh = (w / maxH) * (H - 22);
    return `<g><rect class="bar" style="--h:${h}" x="${h * bw + bw * 0.15}" y="${H - 16 - bh}" width="${bw * 0.7}" height="${Math.max(bh, w ? 2 : 0)}" rx="3"><title>${h}:00 — ${fmtNum(w)} words</title></rect>
      ${h % 3 === 0 ? `<text x="${h * bw + bw / 2}" y="${H - 3}" text-anchor="middle">${h}</text>` : ""}</g>`;
  }).join("");
  const peak = d.hours.indexOf(Math.max(...d.hours));
  const maxApp = Math.max(1, ...d.apps.map((a) => a.words));
  const apps = d.apps.map((a, i) => `<div class="app-row" style="--i:${i}"><span class="nm">${esc(a.name)}</span>
    <span class="track"><span style="width:${(a.words / maxApp) * 100}%"></span></span><b>${fmtNum(a.words)}</b></div>`).join("");
  const speedX = d.wpm && d.typingWpm ? (d.wpm / d.typingWpm).toFixed(1) : null;

  v.innerHTML = statsTabs() + `<div class="dstats${animate ? " stats-anim" : ""}">
    <div class="tiles">
      <div class="card tile hero" style="--i:0"><div class="k">${I.words}Words dictated</div><div class="v">${big(d.words)}</div><div class="s">${fmtNum(d.wordsToday)} today · ${fmtNum(d.wordsWeek)} this week</div></div>
      <div class="card tile" style="--i:1"><div class="k">${I.clock}Average speed</div><div class="v">${d.wpm}<small>WPM</small></div><div class="s">${speedX ? `${speedX}× typing (${d.typingWpm} WPM)` : "Keep dictating"}</div></div>
      <div class="card tile" style="--i:2"><div class="k">${I.list}Daily streak</div><div class="v">${d.dailyStreak}<small>${d.dailyStreak === 1 ? "day" : "days"}</small></div><div class="s">longest ${plural(d.longestStreak, "day")} · ${plural(d.weeklyStreak, "week")} in a row</div></div>
      <div class="card tile" style="--i:3"><div class="k">${I.clock}Time saved</div><div class="v">${dur(d.savedMinutes)}</div><div class="s">vs typing at ${d.typingWpm} WPM</div></div>
    </div>
    <div class="two-col">
      <div class="card panel">
        <h3>Activity</h3><div class="sub">Words per day, last ${d.heatmap.length} weeks · since ${new Date(d.since + "T00:00:00").toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })}</div>
        <div class="heatmap"><div class="hm-days"><span>Mon</span><span></span><span>Wed</span><span></span><span>Fri</span><span></span><span></span></div>${heat}<div class="hm-tip" id="hmTip" role="tooltip"></div></div>
        <div class="hm-legend">Less <i class="hm l0"></i><i class="hm l1"></i><i class="hm l2"></i><i class="hm l3"></i><i class="hm l4"></i> More</div>
      </div>
      <div class="card panel">
        <h3>Where you dictate</h3><div class="sub">${plural(d.appsUsed, "app")} · most used: <b>${esc(d.apps[0]?.name || "—")}</b></div>
        <div class="apps">${apps}</div>
      </div>
    </div>
    <div class="two-col">
      <div class="card panel chart">
        <h3>When you dictate</h3><div class="sub">Words by hour of day · peak around ${peak}:00</div>
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
          <defs><linearGradient id="gradBar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6a4ff0"/><stop offset="1" stop-color="#3b6cf0"/></linearGradient></defs>
          ${hourBars}
        </svg>
      </div>
      <div class="card panel">
        <h3>Speed on this ${HOST()}</h3><div class="sub">From releasing the key to text in your app</div>
        <div style="font-size:24px;font-weight:500;letter-spacing:-.5px">${(d.latencyMedianMs / 1000).toFixed(2)} s <span class="muted" style="font-size:13px">median</span></div>
        <div class="muted" style="font-size:12px;margin:2px 0 12px">${(d.latencyP90Ms / 1000).toFixed(2)} s at p90 · ${fmtNum(d.count)} dictations · ${d.handsFreeShare}% hands-free · ${dur(d.speechMinutes).replace(/<[^>]+>/g, " ")}spoken${d.enhancedCount ? ` · Enhance on ${fmtNum(d.enhancedCount)} (median +${(d.enhanceMedianMs / 1000).toFixed(2)} s)` : ""}</div>
        <div class="muted" style="font-size:12px">Only counts are kept (words, length, app, time) — never what you said. <a href="#" id="clearDictStats">Reset stats</a></div>
      </div>
    </div></div>`;
  wireStatsTabs(v);
  wireDayCard(v, cells, todayIso);
  $("#clearDictStats", v)?.addEventListener("click", async (e) => {
    e.preventDefault();
    if (!confirm("Reset all dictation stats? This can't be undone.")) return;
    await call("clearDictationStats");
    viewDictationStats();
  });
}

// Dictation history (opt-in): each dictation's audio, what was heard, the text
// without AI cleanup and what was pasted — kept on this computer for N days.
async function viewHistory() {
  const v = $("#view");
  const h = await call("dictationHistory");
  if (S.view !== "stats" || S.statsTab !== "history") return;
  const opts = [[0, "Off"], [1, "1 day"], [7, "7 days"], [30, "30 days"]];
  const sel = `<select id="histDays">${opts.map(([d, l]) => `<option value="${d}" ${Number(h.days) === d ? "selected" : ""}>${l}</option>`).join("")}</select>`;
  if (!h.days && !h.items.length) {
    v.innerHTML = statsTabs() + `<div class="card panel"><h3>Dictation history is off</h3>
      <div class="sub" style="margin-bottom:12px">Turn it on to keep each dictation — its audio, what was heard, the text without AI cleanup and what was pasted — on this ${HOST()} only, deleted automatically after the period you pick. Useful to re-copy something, or to see what the cleanup changed.</div>
      <label style="display:flex;gap:10px;align-items:center">Keep for ${sel}</label></div>`;
  } else {
    const when = (t) => new Date(t * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const rows = h.items.map((e) => `<div class="card hist" data-id="${esc(e.id)}">
        <div class="hist-head"><b>${esc(when(e.t))}</b><span class="muted">${esc(e.app || "")} · ${fmtNum(e.words || 0)} words${e.enhanced ? " · AI-cleaned" : ""}</span>
          <span class="hist-acts"><button class="btn" data-h="copy">${I.copy}Copy</button>${e.enhanced && e.plain && e.plain !== e.pasted ? `<button class="btn" data-h="plain">Copy without AI</button>` : ""}<button class="btn" data-h="case" title="Save as a test case: what it should have pasted, for checking future changes">Test case</button><button class="btn" data-h="del" title="Delete">✕</button></span></div>
        <div class="hist-text">${esc(e.pasted || "")}</div>
        ${e.enhanced && e.plain && e.plain !== e.pasted ? `<div class="hist-sub"><span class="muted">Without AI:</span> ${esc(e.plain)}</div>` : ""}
        ${e.heard && e.heard !== e.plain ? `<div class="hist-sub"><span class="muted">Heard:</span> ${esc(e.heard)}</div>` : ""}
        ${e.audioUrl ? `<audio controls preload="none" src="${esc(e.audioUrl)}"></audio>` : ""}
      </div>`).join("");
    v.innerHTML = statsTabs() + `<div class="hist-bar"><span class="muted">${fmtNum(h.items.length)} kept on this ${HOST()} · keep for</span> ${sel}
      ${h.items.length ? `<button class="btn" id="histClear">Delete all</button>` : ""}</div>
      ${rows || `<div class="card panel"><div class="sub">Nothing yet — your next dictations show up here.</div></div>`}`;
    $$(".hist", v).forEach((row) => row.addEventListener("click", async (ev) => {
      const b = ev.target.closest("button[data-h]");
      if (!b) return;
      const e = h.items.find((x) => x.id === row.dataset.id);
      if (b.dataset.h === "copy") { await call("copyText", { text: e.pasted || "" }); toast("Copied"); }
      if (b.dataset.h === "plain") { await call("copyText", { text: e.plain || "" }); toast("Copied the text without AI cleanup"); }
      if (b.dataset.h === "del") { await call("deleteHistory", { id: e.id }); viewHistory(); }
      if (b.dataset.h === "case") {
        const expect = prompt("What should it have pasted? (Saved with the audio as a test case on this " + HOST() + ")", e.pasted || "");
        if (expect === null) return;
        const n = await call("saveTestCase", { id: e.id, expect });
        toast(`Saved as test case (${n} in total)`);
      }
    }));
    $("#histClear", v)?.addEventListener("click", async () => {
      if (!confirm("Delete all kept dictations?")) return;
      await call("deleteHistory", { all: true }); viewHistory();
    });
  }
  $("#histDays", v)?.addEventListener("change", async (ev) => {
    const days = Number(ev.target.value);
    if (!days && !confirm("Turn history off? Everything kept so far is deleted.")) { ev.target.value = String(h.days); return; }
    await call("setSetting", { key: "dictation_history_days", value: days });
    viewHistory();
  });
  wireStatsTabs(v);
}

// The day card on the activity grid: shows on hover / focus; a click pins it
// (click it again, elsewhere, or press Esc to let go).
function wireDayCard(v, cells, todayIso) {
  const grid = $(".heatmap", v), tip = $("#hmTip", v);
  if (!grid || !tip) return;
  let pinned = null;
  const span = (sec) => sec >= 3600 ? `${(sec / 3600).toFixed(1)} h` : sec >= 60 ? `${Math.round(sec / 60)} min` : `${Math.round(sec)} s`;
  const show = (el) => {
    const c = cells[Number(el.dataset.day)];
    if (!c) return;
    const dt = new Date(c.date + "T00:00:00");
    const wpm = c.speechS >= 1 ? Math.round(c.words / (c.speechS / 60)) : 0;
    const row = (k, val) => `<div class="r"><span>${k}</span><b>${val}</b></div>`;
    tip.innerHTML = `<h4>${dt.toLocaleDateString([], { weekday: "short", day: "numeric", month: "long", year: "numeric" })}${c.date === todayIso ? ` <span class="chip">Today</span>` : ""}</h4>` +
      (!c.words && !c.count ? `<div class="muted">No dictations</div>` : row("Words", fmtNum(c.words))
        + (c.count == null ? "" : row("Dictations", fmtNum(c.count)) + row("Time speaking", span(c.speechS || 0))
          + (wpm ? row("Speed", `${wpm} WPM`) : "") + row("Apps used", fmtNum(c.apps || 0)) + row("Top app", esc(c.topApp || "—"))));
    const g = grid.getBoundingClientRect(), r = el.getBoundingClientRect();
    tip.classList.add("on");
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    const x = Math.max(0, Math.min(r.left - g.left + r.width / 2 - tw / 2, g.width - tw));
    const above = r.top - g.top - th - 8;
    tip.style.left = `${x}px`;
    tip.style.top = `${r.top - th - 8 > 70 ? above : r.bottom - g.top + 8}px`;   // flip below near the top
    $$("i.hm.sel", grid).forEach((x) => x.classList.remove("sel"));
    el.classList.add("sel");
  };
  const hide = () => { tip.classList.remove("on", "pinned"); $$("i.hm.sel", grid).forEach((x) => x.classList.remove("sel")); };
  const cellOf = (e) => e.target.closest && e.target.closest("i.hm[data-day]:not(.fut)");
  grid.addEventListener("mouseover", (e) => { const el = cellOf(e); if (el && !pinned) show(el); });
  grid.addEventListener("mouseleave", () => { if (!pinned) hide(); });
  grid.addEventListener("focusin", (e) => { const el = cellOf(e); if (el && !pinned) show(el); });
  grid.addEventListener("click", (e) => {
    const el = cellOf(e);
    if (!el) return;
    e.stopPropagation();
    if (pinned === el) { pinned = null; hide(); return; }
    pinned = el; show(el); tip.classList.add("pinned");
  });
  grid.addEventListener("keydown", (e) => { const el = cellOf(e); if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); el.click(); } });
  const away = (e) => {
    if (!document.body.contains(grid)) { document.removeEventListener("click", away); document.removeEventListener("keydown", onEsc); return; }
    if (pinned && !tip.contains(e.target)) { pinned = null; hide(); }
  };
  const onEsc = (e) => { if (e.key === "Escape" && pinned) { pinned = null; hide(); } };
  document.addEventListener("click", away);
  document.addEventListener("keydown", onEsc);
}

// ---------- settings ----------

function viewSettings(page = "settings") {
  setTitle({ settings: "Settings", dictation: "Dictation", dictionary: "Dictionary", voices: "Voices" }[page] || "Settings",
    { dictation: "Speak anywhere, text appears where the cursor is",
      dictionary: "Names, replacements and snippets for dictation",
      voices: "People recognized on the “Others” channel" }[page] || "");
  const cfg = S.config;
  const v = $("#view");
  if (!cfg) { v.innerHTML = ""; return; }
  const st = cfg.settings, dev = cfg.devices;
  const opt = (list, cur, labelFn = (x) => x) => {
    const names = list.map((d) => d.name);
    const extra = cur && !names.includes(cur) ? `<option selected value="${esc(cur)}">${esc(cur)} (not connected)</option>` : "";
    return (cur ? "" : `<option value="" selected disabled>Choose a device…</option>`) + extra +
      list.map((d) => `<option value="${esc(d.name)}" ${d.name === cur ? "selected" : ""}>${esc(labelFn(d))}</option>`).join("");
  };
  const models = cfg.models[st.engine] || [];
  const curModel = models.find((m) => m.id === st.model);
  const row = (title, sub, ctl) => `<div class="srow"><div class="txt"><b>${title}</b><span>${sub}</span></div><div class="ctl">${ctl}</div></div>`;
  const sw = (key, on) => `<label class="switch"><input type="checkbox" data-setting="${key}" ${on ? "checked" : ""}><span></span></label>`;
  const busy = isActive();
  const dict = cfg.dictation || { status: "off", gestures: [], dictionary: { words: [], replacements: {}, snippets: {} } };

  v.innerHTML = `<div class="settings">
    ${page === "settings" ? `<div class="section-title">Audio devices</div>
    <div class="section-sub">Your mic becomes the “You” channel; system audio (what your ${HOST()} plays — the other people on the call) becomes “Others”.</div>
    <div class="card rows">
      ${row("Microphone", "The headset or mic you speak into.",
        `<select data-device="mic" ${busy ? "disabled" : ""}>${opt(dev.mic, dev.micName, (d) => `${d.name}  (${d.ch} ch)`)}</select><button class="btn icon" data-action="refreshDevices" title="Refresh devices">${I.refresh}</button>`)}
      ${row("System audio", WIN()
          ? "What this PC plays — the other people on the call — recorded straight from Windows. Works with any headset or speakers; nothing to set up."
          : dev.systemPresent
            ? "What this Mac plays — the other people on the call — recorded straight from macOS. Works with any headset or speakers; macOS asks once for System Audio Recording permission."
            : "Recording what this Mac plays needs macOS 14.2 or later.",
        `<span class="muted">${esc(dev.systemName || "")}</span>`)}
    </div>

    <div class="section-title">Recording</div>
    <div class="section-sub">Changes apply to the next recording.</div>
    <div class="card rows">
      ${row("System audio only", `Record only what your ${HOST()} plays — no mic. For podcasts, lectures, webinars.`, sw("system_only", st.system_only))}
      ${row("Speaker echo removal", "On speakers (no headset) your mic also hears the other side. EchoWrite removes their voice from your channel in the transcript and live preview; the recording keeps the raw mic.",
        `<select data-setting="echo_cancel" style="min-width:150px">${[["auto", "Automatic"], ["on", "Always"], ["off", "Off"]].map(([v, l]) => `<option value="${v}" ${(st.echo_cancel || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select>`)}
      ${row("Live transcript preview", "Types out a rough transcript while you record (Record view). The final transcript is made after you stop.", sw("live", st.live))}
      ${row("Floating live window", "Also show the live transcript in a small window that stays on top of other apps during calls.", sw("float_live_window", st.float_live_window))}
      ${row("Detect calls", W("When Zoom, Teams, FaceTime, Slack, Webex or a browser call starts using your microphone, EchoWrite offers to record it (reads only which app holds the mic, never its audio).", "When Zoom, Teams, Slack, Webex, Discord or a browser call starts using your microphone, EchoWrite offers to record it (reads only which app holds the mic, never its audio)."), sw("detect_meetings", st.detect_meetings !== false))}
      ${st.detect_meetings === false ? "" : row("Record calls automatically", "Starts recording when a call app opens the microphone and stops 15 s after it lets go.", sw("auto_record_meetings", !!st.auto_record_meetings))}
      ${row("Auto-stop after silence", "Stops and saves when no audio is heard on any channel. The silent tail is trimmed.",
        `<select data-setting="auto_stop_minutes" style="min-width:150px">${[0, 5, 10, 15, 30, 60].map((m) => `<option value="${m}" ${Number(st.auto_stop_minutes) === m ? "selected" : ""}>${m ? `${m} minutes` : "Off"}</option>`).join("")}</select>`)}
    </div>

    <div class="section-title">Transcription</div>
    <div class="section-sub">Runs locally. Models download once and are cached on this ${HOST()}.</div>
    <div class="card rows">
      ${row("Engine", st.engine === "parakeet" ? W("Parakeet (MLX, Apple Silicon) — fastest and most accurate for English.", "Parakeet (on this PC's processor) — fastest and most accurate for English.") : `faster-whisper on CPU — works on any ${HOST()}, many languages.`,
        !cfg.models.parakeet ? `<span class="muted">Whisper</span>` : `<div class="segmented" id="engine"><button data-engine="parakeet" class="${st.engine === "parakeet" ? "on" : ""}">Parakeet</button><button data-engine="whisper" class="${st.engine === "whisper" ? "on" : ""}">Whisper</button></div>`)}
      ${row("Model", curModel ? esc(curModel.note) : "",
        `<select data-setting="model">${models.map((m) => `<option value="${esc(m.id)}" ${m.id === st.model ? "selected" : ""}>${esc(m.label)}${m.cached ? "" : " — not downloaded"}</option>`).join("")}</select>
         ${curModel && !curModel.cached ? (cfg.download ? `<span class="chip accent"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>Downloading…</span>` : `<button class="btn" data-action="downloadModel">${I.download}Download</button>`) : ""}`)}
    </div>

    ` : ""}${page === "voices" ? `
    <div class="section-sub">Tells apart the people on the “Others” channel by voice. Name a new voice once in its recording; it’s recognized in later meetings. Voiceprints stay on this ${HOST()}.</div>
    <div class="card rows">
      ${row("Recognize voices", cfg.voices.modelReady ? "Label others by name after each transcription." : "Needs the voice model (TitaNet, ~100 MB, one-time download).",
        `${cfg.voices.modelReady ? "" : cfg.voices.downloading ? `<span class="chip accent"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>Downloading…</span>` : `<button class="btn" data-action="downloadVoiceModel">${I.download}Download</button>`}${sw("voices", st.voices)}`)}
      ${cfg.voices.saved.length ? cfg.voices.saved.map((vc) => row(esc(vc.name), `${vc.meetings} meeting${vc.meetings === 1 ? "" : "s"} · ${fmtDur(vc.seconds)} of speech`,
        `<button class="btn ghost" data-forget-voice="${esc(vc.name)}">${I.trash}Forget</button>`)).join("")
        : row("Saved voices", "None yet. They appear here after you name a voice in a recording.", "")}
    </div>

    ` : ""}${page === "dictation" ? `
    <div class="section-sub">Hold ${esc(dict.shortcut || "fn")} anywhere, speak, let go — your words are typed where the cursor is. Transcribed on this ${HOST()} with Parakeet; audio and text never leave it.${W(" Needs Accessibility permission for EchoWrite (System Settings → Privacy &amp; Security → Accessibility).", "")}</div>
    <div class="card rows">
      ${row("Dictation", dictStatus(dict),
        `${dict.status === "error" ? `<button class="btn" data-action="restartDictation">${I.refresh}Retry</button>` : ""}${sw("dictation", st.dictation)}`)}
      ${row("Shortcuts", S.shortcutRec === "recording"
          ? W("Press the key or keys to add — e.g. Left ⌥, Left ⌃ + Left ⌥, ⌥ Space or F5 — then let go. Esc cancels.",
              "Press the key or keys to add — e.g. Right Ctrl, Left Ctrl + Left Alt, Alt + Space or F8 — then let go. Esc cancels.")
          : W("Any of these starts dictation: hold to talk, double-tap for hands-free. Add one per keyboard — e.g. fn on the MacBook and Left ⌥ on a Logitech, whose fn macOS can't see. Modifiers (left or right), combinations, modifier + key, or an F-key.",
              "Any of these starts dictation: hold to talk, double-tap for hands-free. Modifiers (left or right), combinations, modifier + key, or an F-key."),
        S.shortcutRec === "recording"
          ? `<span class="chip accent"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>Press your shortcut…</span><button class="btn ghost" id="shortcutCancel">Cancel</button>`
          : `<span class="shortcuts">${(dict.shortcuts || ["fn"]).map((k, i, all) => `<span class="kbd sc">${esc(k)}${all.length > 1 ? `<button class="sc-x" data-remove-shortcut="${i}" title="Remove ${esc(k)}">×</button>` : ""}</span>`).join("")}</span>
             ${(dict.shortcuts || []).length < 4 ? `<button class="btn" id="shortcutAdd" ${dict.status === "ready" ? "" : 'disabled title="Turn on Dictation first"'}>Add shortcut</button>` : ""}`)}
      ${row("Microphone", "Used only while you hold the dictation key.",
        `<select data-setting="dictation_mic"><option value="" ${st.dictation_mic ? "" : "selected"}>${W("macOS", "Windows")} default input</option>${dev.mic.map((d) => `<option value="${esc(d.name)}" ${d.name === st.dictation_mic ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select>`)}
      ${row("Sounds", "A soft tick when dictation starts and stops.", sw("dictation_sounds", st.dictation_sounds))}
      ${row("Mute audio while dictating", W("Silences your Mac’s output while you speak. Leave off during calls you are recording.", "Silences your PC’s speakers while you speak. Leave off during calls you are recording."), sw("dictation_mute_audio", st.dictation_mute_audio))}
      ${row("“Press enter” command", "Ending a dictation with “press enter” sends it (chat apps).", sw("dictation_press_enter", st.dictation_press_enter))}
      ${row("Remove filler words", "Drops um, uh and you know. Off = verbatim (your dictionary and voice commands still apply).", sw("dictation_fillers", st.dictation_fillers !== false))}
      ${row("Match the text around the cursor", "Reads only the text just before and after the cursor when pasting, to fit the first letter’s case, the spaces and the final period. Never stored; never from password fields.", sw("dictation_context", st.dictation_context !== false))}
      ${row("Style per app", "Casual drops the final period of short messages; very casual also starts sentences in lowercase (never “I” or names). Formal keeps the text as cleaned.",
        `<div style="display:grid;grid-template-columns:auto auto;gap:6px 10px;align-items:center;justify-items:end">${[["personal", "Personal chats"], ["work", "Work chats"], ["email", "Email"], ["other", "Everything else"]].map(([c, label]) =>
          `<span class="muted" style="font-size:12px">${label}</span><select data-style="${c}">${[["formal", "Formal"], ["casual", "Casual"], ["very_casual", "Very casual"]].map(([v, l]) =>
            `<option value="${v}" ${((st.dictation_styles || {})[c] || (c === "personal" || c === "work" ? "casual" : "formal")) === v ? "selected" : ""}>${l}</option>`).join("")}</select>`).join("")}</div>`)}
      ${cfg.enhanceSupported === false ? row("Enhance", W("Cleans each dictation with a local AI model (Qwen2.5 7B). Needs a Mac with Apple Silicon for now — dictation here uses the fast rule-based cleanup.", "Cleans each dictation with a local AI model. Needs llama-cpp-python — run install.cmd again; dictation here uses the fast rule-based cleanup."), `<span class="muted">${W("Apple Silicon only", "Not installed")}</span>`) : row("Enhance", (dict.enhanceDownloading ? W("Downloading Qwen2.5 7B (~4.3 GB, one time)… ", "Downloading Qwen2.5 1.5B (~1 GB, one time)… ") : "") +
        W("Cleans each dictation with a local AI model (Qwen2.5 7B): applies self-corrections (“3, no actually 4” → 4), writes numbers as digits, spells names from your dictionary, fixes punctuation, stutters and small grammar slips. Adds ~0.3–0.6 s and ~4.5 GB memory. Off = the fast rule-based cleanup.",
          "Cleans each dictation with a local AI model (Qwen2.5 1.5B, on this PC's processor): applies self-corrections (“3, no actually 4” → 4), writes numbers as digits, spells names from your dictionary, fixes punctuation, stutters and small grammar slips. Adds about a second and ~1.5 GB memory. Off = the fast rule-based cleanup."),
        `${dict.enhanceDownloading ? `<span class="chip accent"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>Downloading…</span>`
          : st.dictation_enhance && !dict.enhanceReady ? `<button class="btn" data-action="downloadEnhanceModel">${I.download}Download</button>` : ""}${sw("dictation_enhance", st.dictation_enhance)}`)}
      ${row("Keep dictation history", "Keeps each dictation's audio and text on this " + HOST() + " for the period you pick (Stats → History). Off keeps nothing and deletes what was kept.",
        `<select data-setting="dictation_history_days">${[[0, "Off"], [1, "1 day"], [7, "7 days"], [30, "30 days"]].map(([d, l]) => `<option value="${d}" ${Number(st.dictation_history_days || 0) === d ? "selected" : ""}>${l}</option>`).join("")}</select>`)}
      ${row("Keep stats", "Counts per dictation (words, length, app, time — never the text) for Stats → Dictation.", sw("dictation_stats", st.dictation_stats))}
    </div>
    <div class="card hotkeys" style="margin-top:10px">
      ${dict.gestures.map((g) => `<div class="hk"><span>${esc(g.label)}</span><span class="kbd">${esc(g.keys)}</span></div>`).join("")}
    </div>
    ` : ""}${page === "dictionary" ? `
    <div class="section-sub">Everything here is saved as you go and used in every dictation on this ${HOST()}.</div>
    <div class="card dict-card">
      <div class="dict-head"><b>Words</b><span class="muted">Names and terms you say — the speech model listens for them and spells them exactly like this.</span></div>
      <form class="dict-add" id="wordAdd"><input class="input" id="wordIn" placeholder="Add a name or word… (Enter; several: Zoya, Siobhan, iOS)" autocomplete="off" spellcheck="false"><button class="btn" type="submit">Add</button></form>
      <div class="chips" id="wordChips">${(dict.dictionary.words || []).map((w) => `<span class="chip word">${esc(w)}<button type="button" data-del-word="${esc(w)}" title="Remove">×</button></span>`).join("") || `<span class="muted">No words yet.</span>`}</div>
    </div>
    <div class="card dict-card">
      <div class="dict-head"><b>Replacements</b><span class="muted">When the model keeps writing one thing for another (“clawed” for “Claude”).</span></div>
      <form class="dict-add pair" id="replAdd"><input class="input" id="replFrom" placeholder="It writes…" autocomplete="off" spellcheck="false"><span class="arrow">→</span><input class="input" id="replTo" placeholder="You want…" autocomplete="off" spellcheck="false"><button class="btn" type="submit">Add</button></form>
      <div class="pairs">${Object.entries(dict.dictionary.replacements || {}).map(([k, x]) => `<div class="pair-row"><span>${esc(k)}</span><span class="arrow">→</span><b>${esc(x)}</b><button type="button" class="x" data-del-repl="${esc(k)}" title="Remove">×</button></div>`).join("") || `<span class="muted">None yet.</span>`}</div>
    </div>
    <div class="card dict-card">
      <div class="dict-head"><b>Snippets</b><span class="muted">Say a phrase, get longer text (an email address, a signature, a link).</span></div>
      <form class="dict-add pair" id="snipAdd"><input class="input" id="snipFrom" placeholder="You say… (“my email”)" autocomplete="off" spellcheck="false"><span class="arrow">→</span><textarea class="input" id="snipTo" rows="1" placeholder="It types… (you@example.com)" spellcheck="false"></textarea><button class="btn" type="submit">Add</button></form>
      <div class="pairs">${Object.entries(dict.dictionary.snippets || {}).map(([k, x]) => `<div class="pair-row"><span>${esc(k)}</span><span class="arrow">→</span><b class="snip">${esc(x)}</b><button type="button" class="x" data-del-snip="${esc(k)}" title="Remove">×</button></div>`).join("") || `<span class="muted">None yet.</span>`}</div>
    </div>

    ` : ""}${page === "settings" ? `${cfg.hotkeys.length ? `<div class="section-title">Keyboard shortcuts</div>
    <div class="section-sub">Work system-wide, even when EchoWrite is in the background.</div>
    <div class="card hotkeys">
      ${cfg.hotkeys.map((h) => `<div class="hk ${h.ok ? "" : "fail"}"><span>${esc(h.label)}${h.ok ? "" : ' <span class="chip warn">In use by another app</span>'}</span><span class="kbd">${esc(h.keys)}</span></div>`).join("")}
    </div>` : ""}

    <div class="section-title">General</div>
    <div class="card rows">
      ${row("Open at login", `Start EchoWrite in the ${W("menu bar", "system tray")} when you log in.`, sw("open_at_login", cfg.loginItem))}
      ${row("Show this window on launch", `Otherwise EchoWrite starts quietly in the ${W("menu bar", "system tray")}.`, sw("open_window_on_launch", st.open_window_on_launch))}
      ${row("Recordings folder", esc(cfg.recordingsDir), `<button class="btn" data-action="openFolder">${I.folder}Open</button>`)}
      ${row("Updates", updateText(cfg), updateControls())}
      ${row("Diagnostics", "Recorder output is written to a log file.", `<button class="btn" data-action="showLog">${I.doc}Show log</button>`)}
    </div>
    <div class="muted" style="margin:18px 2px 0;font-size:12px">EchoWrite ${esc(cfg.version)} · recording + transcription run entirely on this ${HOST()}.</div>
  ` : ""}</div>`;

  $$("[data-device]", v).forEach((s) => s.addEventListener("change", () => call("setDevice", { kind: s.dataset.device, name: s.value })));
  $$("[data-setting]", v).forEach((el) => el.addEventListener("change", () => {
    if (el.dataset.setting === "dictation_history_days" && !Number(el.value) && !confirm("Turn history off? Everything kept so far is deleted.")) {
      el.value = String(S.config?.settings?.dictation_history_days || 0); return;
    }
    const value = el.type === "checkbox" ? el.checked : ["auto_stop_minutes", "dictation_history_days"].includes(el.dataset.setting) ? Number(el.value) : el.value;
    call("setSetting", { key: el.dataset.setting, value });
  }));
  $$("#engine button", v).forEach((b) => b.addEventListener("click", () => call("setSetting", { key: "engine", value: b.dataset.engine })));
  $$("[data-style]", v).forEach((el) => el.addEventListener("change", () => {
    const styles = {};
    $$("[data-style]", v).forEach((x) => { styles[x.dataset.style] = x.value; });
    call("setSetting", { key: "dictation_styles", value: styles });
  }));
  $("#shortcutAdd", v)?.addEventListener("click", async () => {
    try { await call("recordShortcut"); } catch (e) { toast(String(e.message || e), "err"); }
  });
  $$("[data-remove-shortcut]", v).forEach((b) => b.addEventListener("click", async () => {
    await call("removeShortcut", { index: Number(b.dataset.removeShortcut) });
  }));
  $("#shortcutCancel", v)?.addEventListener("click", () => call("cancelShortcut"));

  // Dictionary: every add / remove saves the whole dictionary at once.
  const D = () => ({ words: [...(dict.dictionary.words || [])], replacements: { ...(dict.dictionary.replacements || {}) },
                     snippets: { ...(dict.dictionary.snippets || {}) } });
  const saveDict = async (d, msg) => {
    try { await call("saveDictionary", d); if (msg) toast(msg); } catch (e) { toast(String(e.message || e), "err"); }
  };
  $("#wordAdd", v)?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const d = D(), have = new Set(d.words.map((w) => w.toLowerCase()));
    const add = $("#wordIn").value.split(/[\n,;]+/).map((w) => w.trim().replace(/\s+/g, " ")).filter((w) => w && !have.has(w.toLowerCase()));
    if (!add.length) { $("#wordIn").value = ""; return; }
    d.words.push(...add);
    S.focusAfter = "#wordIn";
    saveDict(d, add.length === 1 ? `Added “${add[0]}”` : `Added ${add.length} words`);
  });
  $$("[data-del-word]", v).forEach((b) => b.addEventListener("click", () => {
    const d = D(); d.words = d.words.filter((w) => w !== b.dataset.delWord); saveDict(d);
  }));
  const pairAdd = (form, from, to, key, label) => $(form, v)?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const k = $(from).value.trim(), x = $(to).value.trim();
    if (!k || !x) { toast(`Fill in both sides of the ${label}`, "err"); return; }
    const d = D(); d[key][k] = x; S.focusAfter = from; saveDict(d, `Added ${label} “${k}”`);
  });
  pairAdd("#replAdd", "#replFrom", "#replTo", "replacements", "replacement");
  pairAdd("#snipAdd", "#snipFrom", "#snipTo", "snippets", "snippet");
  $$("[data-del-repl]", v).forEach((b) => b.addEventListener("click", () => { const d = D(); delete d.replacements[b.dataset.delRepl]; saveDict(d); }));
  $$("[data-del-snip]", v).forEach((b) => b.addEventListener("click", () => { const d = D(); delete d.snippets[b.dataset.delSnip]; saveDict(d); }));
  $("#snipTo", v)?.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#snipAdd").requestSubmit(); } });
  if (S.focusAfter && $(S.focusAfter, v)) { $(S.focusAfter, v).focus(); S.focusAfter = null; }
}

function updateText(cfg) {
  const u = S.update || {};
  const ver = `Version ${esc(cfg.version)}${cfg.build ? ` · ${esc(cfg.build)}` : ""}.`;
  if (u.state === "checking") return `${ver} Checking GitHub…`;
  if (u.state === "installing") return u.restart ? "Updating — EchoWrite will rebuild and restart in about a minute. Then switch it off and on under Accessibility." : "Installing the update…";
  if (u.state === "error") return `${ver} <span style="color:var(--warn)">${esc(u.error || "Update check failed")}</span>`;
  if (u.state === "current") return `${ver} You're up to date.`;
  if (u.state === "available") {
    const list = (u.commits || []).slice(0, 5).map((c) => `<br>• ${esc(c.subject)} <span class="muted">(${esc(c.when)})</span>`).join("");
    const more = u.count > 5 ? `<br>…and ${u.count - 5} more` : "";
    const note = u.plan?.rebuild ? "<br><i>The app will be rebuilt and restart; re-allow Accessibility afterwards.</i>" : "";
    const dirty = u.dirty ? `<br><span style="color:var(--warn)">This copy has local edits — commit or discard them before updating.</span>` : "";
    return `${ver} <b>${u.count} update${u.count === 1 ? "" : "s"} available:</b>${list}${more}${note}${dirty}`;
  }
  return `${ver} Checks GitHub only when you ask.`;
}

function updateControls() {
  const u = S.update || {};
  if (u.state === "checking" || u.state === "installing")
    return `<span class="chip accent"><span class="spinner" style="width:9px;height:9px;border-width:1.5px"></span>${u.state === "checking" ? "Checking…" : "Updating…"}</span>`;
  const check = `<button class="btn" data-action="checkUpdates">${I.refresh}Check for updates</button>`;
  if (u.state === "available" && !u.dirty) return `<button class="btn primary" data-action="applyUpdate">${I.download}Update now</button>${check}`;
  return check;
}

function dictStatus(d) {
  if (d.status === "ready") return `On — hold ${esc(d.shortcut || "fn")} to dictate.`;
  if (d.status === "starting") return "Starting… (loading the model)";
  if (d.status === "error") return `<span style="color:var(--warn)">${esc(d.error || "Stopped")}</span>`;
  return "Off. Turn on to dictate into any app.";
}
const dictLines = (o) => Object.entries(o || {}).map(([k, v]) => `${k} = ${String(v).replace(/\n/g, "\\n")}`).join("\n");
function parseDict(text) {
  const out = {};
  for (const line of text.split("\n")) {
    const i = line.indexOf("=");
    if (i < 1) continue;
    const k = line.slice(0, i).trim(), val = line.slice(i + 1).trim().replace(/\\n/g, "\n");
    if (k) out[k] = val;
  }
  return out;
}

// ---------- global actions ----------

async function action(name) {
  if (name === "start") return call("start");
  if (name === "stop") return call("stop");
  if (name === "pause") return call("pause");
  if (name === "openFolder") return call("openFolder");
  if (name === "showLog") return call("showLog");
  if (name === "restartDictation") return call("restartDictation");
  if (name === "checkUpdates") return call("checkUpdates");
  if (name === "applyUpdate") {
    const ok = await confirmModal({ title: "Install the update?", ok: "Update now",
      body: WIN() ? (S.update?.plan?.rebuild ? "EchoWrite will restart on the new version (a few seconds)." : "Takes a few seconds; dictation restarts on the new version.") : S.update?.plan?.rebuild ? "EchoWrite will rebuild and restart (about a minute). Afterwards, switch it off and on under System Settings → Accessibility." : "Takes a few seconds; dictation restarts on the new version." });
    if (ok) return call("applyUpdate");
    return;
  }
  if (name === "downloadEnhanceModel") { await call("downloadEnhanceModel"); toast("Downloading the Enhance model…"); }
  if (name === "refreshDevices") { await call("refreshDevices"); toast("Devices refreshed"); }
  if (name === "downloadModel") { await call("downloadModel"); toast("Downloading model…"); }
  if (name === "downloadVoiceModel") { await call("downloadVoiceModel"); toast("Downloading voice model…"); }
}

async function forgetVoice(name) {
  const ok = await confirmModal({ title: `Forget ${name}’s voice?`, body: "Future recordings won’t recognize them. Existing transcripts keep the name.", ok: "Forget", danger: true });
  if (!ok) return;
  await call("forgetVoice", { name });
  toast(`Forgot ${name}`);
}

document.addEventListener("click", (e) => {
  if (e.target.closest(".note-editor")) return;   // typing in a note editor
  const t = e.target.closest("[data-live-voice],[data-sel],[data-live-note],[data-edit-note],[data-voice-play],[data-voice-save],[data-voice-rename],[data-forget-voice],[data-nav],[data-action],[data-open],[data-transcribe],[data-d],[data-p],.seg[data-t]");
  if (!t) return;
  if (t.dataset.liveVoice) return nameLiveVoice(t);
  if (t.dataset.voicePlay) return playSample(Number(t.dataset.voicePlay));
  if (t.dataset.voiceSave) return saveVoice(Number(t.dataset.voiceSave), $(`[data-voice-input="${t.dataset.voiceSave}"]`)?.value || "");
  if (t.dataset.voiceRename) return renameVoice(Number(t.dataset.voiceRename));
  if (t.dataset.forgetVoice) return forgetVoice(t.dataset.forgetVoice);
  if (t.dataset.sel) {
    if (t.dataset.sel === "toggle" || t.dataset.sel === "cancel") return setSelectMode(t.dataset.sel === "toggle" && !S.select.on);
    if (t.dataset.sel === "all") return selectAllVisible();
    if (t.dataset.sel === "delete") return deleteSelected();
  }
  if (t.dataset.open && (S.select.on || CMD(e) || e.shiftKey)) {
    window.getSelection().removeAllRanges();   // shift-click would select text
    return toggleSelect(t.dataset.open, e.shiftKey);
  }
  if (t.dataset.liveNote) return editLiveNote(Number(t.dataset.liveNote));
  if (t.dataset.editNote) { e.stopPropagation(); return editTranscriptNote(Number(t.dataset.editNote)); }
  if (t.dataset.nav) return go(t.dataset.nav);
  if (t.dataset.action) return action(t.dataset.action);
  if (t.dataset.transcribe) {
    e.stopPropagation();
    return call("transcribe", { id: t.dataset.transcribe }).then(() => toast("Transcription started"));
  }
  if (t.dataset.open) return go("detail", { id: t.dataset.open, find: S.results ? S.query : "" });
  if (t.dataset.d) return detailAction(t.dataset.d);
  if (t.dataset.p && audioEl) {
    sampleEnd = null;
    if (t.dataset.p === "play") audioEl.paused ? audioEl.play() : audioEl.pause();
    if (t.dataset.p === "rew") audioEl.currentTime = Math.max(0, audioEl.currentTime - 15);
    if (t.dataset.p === "fwd") audioEl.currentTime = audioEl.currentTime + 15;
    return;
  }
  if (t.classList.contains("seg") && audioEl && !window.getSelection().toString()) {
    sampleEnd = null;
    audioEl.currentTime = Number(t.dataset.t);
    audioEl.play();
  }
});

document.addEventListener("keydown", (e) => {
  const typing = e.target.closest("input, select, textarea, [contenteditable]");
  if (e.key === " " && !typing && audioEl) { e.preventDefault(); audioEl.paused ? audioEl.play() : audioEl.pause(); }
  if (e.key === "Escape" && !typing && S.view === "detail") go("recordings");
  if (S.view === "recordings" && !typing && !$("#modal-root").innerHTML) {
    if (CMD(e) && e.key === "a") { e.preventDefault(); return selectAllVisible(); }
    if (e.key === "Escape" && S.select.on) return setSelectMode(false);
    if ((e.key === "Backspace" || e.key === "Delete") && S.select.ids.size) { e.preventDefault(); return deleteSelected(); }
  }
  if (CMD(e) && e.key === "f") { e.preventDefault(); focusSearch(); }
  if (CMD(e) && ["1", "2", "3", "4"].includes(e.key)) { e.preventDefault(); go(VIEWS[Number(e.key) - 1].id); }
});

function focusSearch() {
  if (S.view === "detail" && $("#find")) return $("#find").focus();
  if (S.view !== "recordings") go("recordings");
  setTimeout(() => $("#q")?.focus(), 30);
}

// ---------- python events ----------

on("rec", (p) => {
  const prev = S.rec.status;
  S.rec = p.rec;
  S.job = p.job;
  renderJobStrip();
  for (const el of document.querySelectorAll("[data-prog]")) {     // the % on "Transcribing" chips
    const pr = (S.rec.progress || {})[el.dataset.prog];
    if (!pr) continue;
    el.title = pr.stage || "Transcribing";
    el.lastChild.textContent = `Transcribing${typeof pr.pct === "number" ? ` ${pr.pct}%` : "…"}`;
  }
  if (prev === "idle" && p.rec.status !== "idle") { S.live = []; S.notes = []; S.lastSound = [Date.now(), Date.now()]; }
  const changed = prev !== p.rec.status;
  renderRecControl();
  if (changed) {
    renderNav();
    if (S.view === "live") viewLive();
    if (prev === "idle" && S.view !== "live" && S.view !== "detail") go("live");
  }
  const bt = $("#big-timer");
  if (bt) bt.textContent = fmtTs(p.rec.elapsed);
});

on("import", (p) => {
  if (p.state === "processing") startUploadSim();
  else finishUploadPill(p.state === "done", p.path);
});

on("levels", (lv) => {
  S.levels = lv;
  const now = Date.now();
  lv.forEach((v, i) => { if (v > 0.002) S.lastSound[i] = now; });
  updateMeters();
});

// Live transcript, word by word. Each speaker has at most one *draft* line:
// interim results ("interim" events, ~every 0.8 s) re-target it. Parakeet
// re-transcribes the whole utterance each time, so earlier words can change
// ("hi" -> "Hi,"). The new words are aligned to the shown ones (LCS on
// normalized words): matched words stay put, a changed word is swapped in
// place with a soft cross-fade, and only genuinely new words fade in, one
// after another. Nothing on screen is ever erased and re-typed. A final
// ("live" event) settles the draft into a permanent, full-colour line.
const REVEAL_WINDOW_MS = 650;  // pending words are revealed within this
const REVEAL_MIN_MS = 28, REVEAL_MAX_MS = 110;
const drafts = {};             // speaker key -> line
const revealing = new Set();   // lines with words still to fade in
let revealTimer = null;

function resetTypewriter() {
  for (const k of Object.keys(drafts)) delete drafts[k];
  revealing.clear();
  clearTimeout(revealTimer);
  revealTimer = null;
}

function liveLineEl(l) {
  const speaker = l.speaker;
  const box = $("#live-lines");
  if (!box) return null;
  $("#live-wait")?.remove();
  const div = document.createElement("div");
  div.className = `live-line ${speaker === "ME" ? "me" : "others"} draft`;
  if (l.id != null) div.dataset.uid = l.id;
  div.innerHTML = (speaker ? liveChip(l) : "") + `<span class="tw"></span>`;
  box.appendChild(div);
  return { div, span: $(".tw", div), spk: $(".spk", div), words: [], pending: [], final: false };
}

// A recognised voice can arrive with a later draft or only with the final.
function setLiveSpeaker(line, l) {
  if (line.spk && l.speaker === "OTHERS" && !line.spk.querySelector("input")) line.spk.textContent = liveSpk(l);
}

const normWord = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}']/gu, "");

function wordEl(text) {
  const el = document.createElement("span");
  el.className = "w pending";
  el.textContent = text + " ";
  return el;
}

function retarget(line, text) {
  const B = text.split(/\s+/).filter(Boolean);
  const A = line.words;
  // LCS over normalized words (an utterance is <= ~40 words).
  const n = A.length, m = B.length;
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      L[i][j] = A[i].norm === normWord(B[j]) && A[i].norm ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [], dropped = [];
  let i = 0, j = 0;
  const gapA = [], gapB = [];
  const flushGap = () => {
    // Inside a gap, pair removed and inserted words up as in-place swaps.
    const k = Math.min(gapA.length, gapB.length);
    for (let x = 0; x < k; x++) {
      const w = gapA[x];
      w.text = gapB[x]; w.norm = normWord(gapB[x]);
      w.el.textContent = gapB[x] + " ";
      if (!w.el.classList.contains("pending")) {
        w.el.classList.remove("swap"); void w.el.offsetWidth; w.el.classList.add("swap");
      }
      out.push(w);
    }
    for (let x = k; x < gapB.length; x++) out.push({ text: gapB[x], norm: normWord(gapB[x]), el: wordEl(gapB[x]), fresh: true });
    for (let x = k; x < gapA.length; x++) dropped.push(gapA[x]);
    gapA.length = 0; gapB.length = 0;
  };
  while (i < n || j < m) {
    if (i < n && j < m && A[i].norm && A[i].norm === normWord(B[j])) {
      flushGap();
      const w = A[i];
      if (w.text !== B[j]) { w.text = B[j]; w.el.textContent = B[j] + " "; }   // case / punctuation
      out.push(w); i++; j++;
    } else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) { gapB.push(B[j]); j++; }
    else { gapA.push(A[i]); i++; }
  }
  flushGap();
  for (const w of dropped) w.el.remove();
  // Re-order the DOM to match (appendChild moves existing nodes in place).
  for (const w of out) line.span.appendChild(w.el);
  line.words = out;
  line.pending = out.filter((w) => w.el.classList.contains("pending"));
  for (const w of out) delete w.fresh;
  if (line.pending.length) revealing.add(line); else revealing.delete(line);
  if (!line.pending.length && line.final) settle(line);
  if (!revealTimer) revealStep();
}

function settle(line) {
  line.div.classList.remove("draft");
  revealing.delete(line);
}

function revealStep() {
  const box = $("#live-lines");
  const nearBottom = box && box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  let wait = REVEAL_MAX_MS;
  for (const line of [...revealing]) {
    // A hidden window doesn't animate; show everything so nothing is lost.
    const take = document.hidden ? line.pending.length : 1;
    for (const w of line.pending.splice(0, take)) w.el.classList.remove("pending");
    if (!line.pending.length) {
      revealing.delete(line);
      if (line.final) settle(line);
    } else {
      wait = Math.min(wait, Math.max(REVEAL_MIN_MS, REVEAL_WINDOW_MS / line.pending.length));
    }
  }
  if (box && nearBottom) box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
  revealTimer = revealing.size ? setTimeout(revealStep, wait) : null;
}

on("interim", (l) => {
  if (!S.rec.live || !$("#live-lines")) return;
  const key = l.speaker || "_";
  let line = drafts[key];
  if (!l.text) {                      // utterance turned out to be noise
    if (line) { line.div.remove(); revealing.delete(line); delete drafts[key]; }
    return;
  }
  if (!line && !(line = drafts[key] = liveLineEl(l))) return;
  if (l.name) setLiveSpeaker(line, l);
  if (l.id != null && line.div.dataset.uid !== String(l.id)) {
    // A new utterance re-used this speaker's draft line before it settled.
    line.div.dataset.uid = l.id;
    if (line.spk) line.spk.dataset.liveVoice = l.id;
  }
  retarget(line, l.text);
});

// The recorder renamed a live line's voice (the user named it, or an earlier
// line now matches a voice the user just named).
on("liveVoice", ({ id, name }) => {
  for (const l of S.live) if (l.id === id) l.name = name;
  const chip = $(`.live-line[data-uid="${id}"] .spk`);
  if (chip && !chip.querySelector("input")) chip.textContent = name.toUpperCase();
});

async function nameLiveVoice(chip) {
  if (chip.querySelector("input")) return;
  const id = Number(chip.dataset.liveVoice);
  const current = (S.live.find((l) => l.id === id) || {}).name || "";
  const saved = (S.config?.voices?.saved || []).map((v) => v.name);
  const prev = chip.textContent;
  chip.innerHTML = `<input class="live-voice-input" list="live-voice-names" value="${esc(current)}" placeholder="Who is this?" spellcheck="false" maxlength="40">
    <datalist id="live-voice-names">${saved.map((n) => `<option value="${esc(n)}">`).join("")}</datalist>`;
  const input = $("input", chip);
  input.focus();
  input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const v = input.value.trim();
    chip.textContent = prev;
    if (!save || !v || v === current) return;
    const name = await call("nameLiveVoice", { id, name: v });
    chip.textContent = name.toUpperCase();
    for (const l of S.live) if (l.id === id) l.name = name;
    toast(`Got it — ${name}. Saved as their voice when the meeting ends.`);
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
  });
  input.addEventListener("blur", () => finish(false));
  input.addEventListener("click", (e) => e.stopPropagation());
}

on("live", (l) => {
  S.live.push(l);
  if (S.live.length > 500) S.live.shift();
  if (!S.rec.live || !$("#live-lines")) return;
  const key = l.speaker || "_";
  const line = drafts[key] || liveLineEl(l);
  if (!line) return;
  setLiveSpeaker(line, l);
  delete drafts[key];                 // the next utterance gets a fresh line
  line.final = true;
  retarget(line, l.text);
});

on("library", async () => {
  await loadItems();
  if (S.query.trim()) S.results = await call("search", { q: S.query });
  if (S.view === "recordings") { renderList(); setTitle("Recordings", `${S.items.length} recordings · stored on this ${HOST()}`); }
  if (S.view === "detail" && S.detail) {
    const fresh = S.items.find((x) => x.id === S.detail.item.id);
    if (!fresh) go("recordings");
    else if (fresh.transcriptPath !== S.detail.item.transcriptPath || fresh.lineCount !== S.detail.item.lineCount) go("detail", { id: fresh.id });
    else { S.detail.item = { ...S.detail.item, ...fresh, title: S.detail.item.title }; }
  }
  if (S.view === "stats" && S.statsTab !== "dictation") viewStats();   // dictation stats don't depend on recordings
});

on("update", (u) => {
  S.update = u;
  if (SETTINGS_PAGES.includes(S.view)) rerenderSettings();
});

on("reload", () => location.reload());

on("shortcut", (ev) => {
  S.shortcutRec = ev.state === "recording" ? "recording" : null;
  if (ev.state === "saved") toast(`Added shortcut: ${ev.label}`);
  if (ev.state === "rejected") toast(ev.reason || "That shortcut can't be used", "err");
  if (SETTINGS_PAGES.includes(S.view)) rerenderSettings();
});

on("dictated", () => {
  if (S.view === "stats" && S.statsTab === "dictation") viewDictationStats({ animate: false });
});

on("config", (cfg) => {
  S.config = cfg;
  recCtlKey = "";
  renderRecControl();
  if (SETTINGS_PAGES.includes(S.view)) rerenderSettings();
  if (S.view === "live" && S.rec.status === "idle") viewLive();
});

on("finished", async (f) => {
  // Recording done and transcribed: if the user is watching the Record view,
  // take them straight to the new transcript.
  if (S.view === "live") { await loadItems(); go("detail", { id: f.id }); }
});

on("toast", (t) => toast(t.text, t.kind || "ok"));
on("navigate", async (n) => {
  if (n.view === "live" && S.view === "live" && $("#note-input")) return focusNote();
  await go(n.view, n);
  if (n.focusNote) setTimeout(focusNote, 30);
});
on("focusSearch", focusSearch);

// ---------- boot ----------

(async function boot() {
  $("#logo").innerHTML = I.logo;
  $("#privacy-pill").innerHTML = `${I.lock}<span>On-device</span>`;
  renderNav();
  const init = await call("ready");
  S.config = init.config;
  S.rec = init.rec;
  if (WIN()) $("#privacy-pill").title = "Recording and transcription run entirely on this PC. No network calls.";
  S.job = init.job;
  renderRecControl();
  renderNav();
  go(isActive() ? "live" : "recordings");
})();
