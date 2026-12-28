// Shared state, the API client, and the "Behind the app" panel.
import { el, icon } from "./dom.js";

const $ = (id) => document.getElementById(id);
export const state = { token: null, info: null, health: { models: {} }, jobs: [], calls: [], session: null, pending: null, temperature: 17 };
const pictures = new Map();
let signOut = () => {};
export const onSignOut = (run) => { signOut = run; };

export async function api(method, path, body, { quiet = false } = {}) {
  const started = performance.now(), headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
  let payload = body;
  if (body && !(body instanceof FormData) && !(body instanceof URLSearchParams)) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const response = await fetch(path, { method, headers, body: payload });
  if (!quiet) {
    state.calls.unshift({ method, path: path.split("?")[0], status: response.status, ms: Math.round(performance.now() - started) });
    state.calls.length = Math.min(state.calls.length, 12); drawCalls();
  }
  const data = response.headers.get("content-type")?.includes("json") ? await response.json() : null;
  if (!response.ok) {
    if (response.status === 401 && state.token) signOut();
    const detail = data?.detail;
    throw new Error(Array.isArray(detail) ? detail.map((d) => d.msg.replace("Value error, ", "")).join(". ") : detail || "Something went wrong. Try again.");
  }
  return data;
}

/** Runs an action, keeps its button busy, and shows any error. */
export function act(work) {
  return async (event) => {
    event?.preventDefault?.();
    const button = event?.submitter || (event?.currentTarget?.tagName === "BUTTON" ? event.currentTarget : null);
    if (button) button.disabled = true;
    try { return await work(event); } catch (error) { toast(error.message, true); } finally { if (button) button.disabled = false; }
  };
}

let timer;
export function toast(text, bad = false) {
  document.querySelector(".toast")?.remove();
  const box = el("div", { class: bad ? "toast bad" : "toast", role: bad ? "alert" : "status" }, text);
  $("screen").append(box); clearTimeout(timer); timer = setTimeout(() => box.remove(), bad ? 7000 : 3200);
}

/** A panel that slides over the app. Returns a function that closes it. */
export function sheet(title, ...content) {
  const close = () => { cover.remove(); before?.focus?.(); };
  const before = document.activeElement;
  const cover = el("div", { class: "sheet", onclick: (e) => { if (e.target === cover) close(); }, onkeydown: (e) => { if (e.key === "Escape") close(); } },
    el("div", { role: "dialog", "aria-label": title, tabIndex: -1 }, el("div", { class: "between", style: "margin-bottom:6px" }, el("h2", { style: "margin:0" }, title), el("button", { class: "round", "aria-label": "Close", onclick: close }, icon("close"))), content));
  $("screen").append(cover); cover.firstChild.focus();
  return close;
}

/** Pictures need the access token, so they are fetched and shown as object URLs. */
export function img(path, alt) {
  const node = el("img", { alt });
  if (!pictures.has(path)) {
    pictures.set(path, fetch(path, { headers: { Authorization: `Bearer ${state.token}` } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error("No picture")))).then((b) => URL.createObjectURL(b)));
    pictures.get(path).catch(() => pictures.delete(path));
  }
  pictures.get(path).then((url) => { node.src = url; }).catch(() => node.replaceWith(icon("hanger")));
  return node;
}
export function clearPictures(path) {
  for (const [key, value] of pictures) if (!path || key.startsWith(path)) { value.then(URL.revokeObjectURL).catch(() => {}); pictures.delete(key); }
}
export const pictureUrl = (path) => pictures.get(path);

export async function waitFor(check, every = 700) {
  const token = state.token;
  for (;;) {
    const found = await check();
    if (found) return found;
    await new Promise((r) => setTimeout(r, every));
    if (state.token !== token) throw new Error("You signed out.");
  }
}

// --- Behind the app --------------------------------------------------------------------------------

const KINDS = { avatar: "Avatar", try_on: "Try-on", garment_preview: "Garment picture", persona: "Style persona" };
const time = (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

export function engine() {
  $("jobs").replaceChildren(...(state.jobs.length ? state.jobs.slice(0, 4).map((j) => {
    const stages = j.stages || [];
    return el("div", { class: "job" }, el("header", {}, el("span", {}, KINDS[j.kind] || j.kind), el("span", {}, j.status === "done" ? time(j.total_ms) : j.status === "failed" ? "Failed" : j.status === "queued" ? "Waiting" : "Running")),
      stages.length ? el("div", { class: "strip", "aria-hidden": "true" }, stages.map((s) => el("i", { style: `flex:${Math.max(s.ms, 1)}` }))) : null,
      el("ul", {}, stages.map((s) => el("li", {}, el("span", {}, s.detail ? `${s.name} (${s.detail})` : s.name), el("span", {}, time(s.ms))))));
  }) : [el("p", {}, "Scan a garment or try an outfit on. Each background job shows its steps and times here.")]));
  drawCalls();
}
function drawCalls() {
  $("calls").replaceChildren(...state.calls.map((c) => el("li", { class: c.status >= 400 ? "bad" : null }, el("code", {}, `${c.method} ${c.path}`), el("span", {}, `${c.status}, ${c.ms} ms`))));
}

const SIGNALS = { relevance: "Request", taste: "Taste", formality: "Occasion", weather: "Weather", colour: "Colours", novelty: "Variety" };
export function showScores(breakdown) {
  $("scores").hidden = !breakdown || !Object.keys(breakdown).length;
  if (breakdown) $("signals").replaceChildren(...Object.entries(breakdown).map(([k, v]) => el("div", { class: "signal" }, el("span", {}, SIGNALS[k] || k), el("div", {}, el("i", { style: `width:${Math.round(100 * v)}%` })), el("span", {}, Math.round(100 * v)))));
}

let polling = 0;
export async function pollJobs() {
  const turn = ++polling;
  while (state.token && turn === polling) {
    if (!document.hidden) try { state.jobs = await api("GET", "/avatar/jobs?limit=4", null, { quiet: true }); engine(); } catch { /* the next round tries again */ }
    const busy = state.pending && !state.pending.done || state.jobs.some((j) => ["queued", "running"].includes(j.status));
    await new Promise((r) => setTimeout(r, busy ? 700 : 2500));
  }
}
