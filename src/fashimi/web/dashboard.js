// Operations dashboard: reads /admin/analytics and /admin/users.
const $ = (id) => document.getElementById(id);
let token = null, page = 1, query = "";
const BLUE = "#2450c8", ORANGE = "#c26a12";

async function api(method, path, body) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  if (body && !(body instanceof URLSearchParams)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const r = await fetch(path, { method, headers, body });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && token) { token = null; $("board").hidden = true; $("login").hidden = false; }
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong.");
  return data;
}
function cell(tag, text) { const n = document.createElement(tag); if (text instanceof Node) n.append(text); else n.textContent = text ?? ""; return n; }
function table(target, head, rows) {
  const row = (tag, cells) => { const tr = document.createElement("tr"); tr.append(...cells.map((c) => (c instanceof HTMLTableCellElement ? c : cell(tag, c)))); return tr; };
  $(target).replaceChildren(row("th", head), ...rows.map((r) => row("td", r)));
}
const day = (iso) => new Date(iso + "T00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

/** A line chart with a crosshair. `series` is [[key, name, colour], ...]. */
function lines(target, rows, series, height) {
  const box = $(target), width = Math.max(box.clientWidth, 260), pad = { l: 34, r: 8, t: 8, b: 24 };
  const top = Math.max(...rows.flatMap((r) => series.map(([k]) => r[k])), 1);
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((s) => top / s <= 4) || Math.ceil(top / 4);
  const max = Math.ceil(top / step) * step;
  const x = (i) => pad.l + (i / Math.max(rows.length - 1, 1)) * (width - pad.l - pad.r);
  const y = (v) => height - pad.b - (v / max) * (height - pad.t - pad.b);
  let svg = `<svg viewBox="0 0 ${width} ${height}" height="${height}" role="img" aria-label="${series.map((s) => s[1]).join(" and ")} per day">`;
  for (let v = 0; v <= max; v += step) svg += `<line x1="${pad.l}" x2="${width - pad.r}" y1="${y(v)}" y2="${y(v)}" stroke="#dfe6eb"/><text x="${pad.l - 8}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  const marks = width < 420 ? [0, rows.length - 1] : [0, 1, 2, 3, 4].map((n) => Math.round((n / 4) * (rows.length - 1)));
  marks.forEach((i, n) => { svg += `<text x="${x(i)}" y="${height - 4}" text-anchor="${n === 0 ? "start" : n === marks.length - 1 ? "end" : "middle"}">${day(rows[i].day)}</text>`; });
  for (const [key, , colour] of series) svg += `<polyline fill="none" stroke="${colour}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="${rows.map((r, i) => `${x(i)},${y(r[key])}`).join(" ")}"/>`;
  svg += `<g class="cross" visibility="hidden"><line y1="${pad.t}" y2="${height - pad.b}" stroke="#52617a"/>${series.map(([, , c]) => `<circle r="4.5" fill="${c}" stroke="#fff" stroke-width="2"/>`).join("")}</g></svg>`;
  box.innerHTML = svg; // only numbers and fixed names above
  if (series.length > 1) {
    const key = document.createElement("div"); key.className = "key";
    for (const [, name, colour] of series) { const s = cell("span", ""), i = document.createElement("i"); i.style.background = colour; s.append(i, name); key.append(s); }
    box.prepend(key);
  }
  const node = box.querySelector("svg"), cross = node.querySelector(".cross"), tip = $("tip");
  node.addEventListener("pointermove", (e) => {
    const r = node.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * width;
    const i = Math.min(rows.length - 1, Math.max(0, Math.round(((px - pad.l) / (width - pad.l - pad.r)) * (rows.length - 1))));
    cross.setAttribute("visibility", "visible"); cross.firstChild.setAttribute("x1", x(i)); cross.firstChild.setAttribute("x2", x(i));
    cross.querySelectorAll("circle").forEach((c, n) => { c.setAttribute("cx", x(i)); c.setAttribute("cy", y(rows[i][series[n][0]])); });
    tip.replaceChildren(cell("strong", day(rows[i].day)), ...series.map(([k, name]) => { const d = document.createElement("div"); d.append(cell("span", name), cell("b", rows[i][k])); return d; }));
    tip.hidden = false; tip.style.left = `${Math.min(e.clientX + 14, innerWidth - 190)}px`; tip.style.top = `${e.clientY - 20}px`;
  });
  node.addEventListener("pointerleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
}

let data;
function draw() {
  lines("people", data.daily, [["active", "Active users", BLUE], ["signups", "Sign-ups", ORANGE]], 230);
  for (const key of ["items", "try_ons", "messages"]) lines(key, data.daily, [[key, { items: "Garments", try_ons: "Looks", messages: "Messages" }[key], BLUE]], 150);
}
async function board() {
  const end = new Date(), start = new Date(end - Number($("range").value) * 864e5), iso = (d) => d.toISOString().slice(0, 10);
  data = await api("GET", `/admin/analytics?start=${iso(start)}&end=${iso(end)}`);
  $("login").hidden = true; $("board").hidden = false;
  const total = data.plans.reduce((n, p) => n + p.users, 0);
  $("headline").textContent = `${total} users: ${data.plans.map((p) => `${p.users} on ${p.plan}`).join(", ")}`;
  draw();
  table("retention", ["Joined in week of", "New users", "Same week", ...[1, 2, 3, 4, 5].map((w) => `Week ${w}`)], data.retention.map((r) => [day(r.cohort), r.size,
    ...r.retained_pct.map((p) => { const td = cell("td", p === null ? "" : `${p}%`); if (p !== null) { td.style.background = `color-mix(in oklab, ${BLUE} ${Math.min(p, 100) * 0.9}%, #edf2fb)`; if (p > 68) td.style.color = "#fff"; } return td; })]));
  table("pipeline", ["Job", "Runs", "Failed", "Retried", "Median", "95th percentile"], data.pipeline.length ? data.pipeline.map((p) => [
    { avatar: "Avatar", try_on: "Try-on", garment_preview: "Garment picture", persona: "Style persona" }[p.kind] || p.kind, p.jobs, p.failed, p.retried, `${p.p50_ms ?? "–"} ms`, `${p.p95_ms ?? "–"} ms`])
    : [["Nothing rendered yet", "", "", "", "", ""]]);
  await users();
}
async function users() {
  const list = await api("GET", `/admin/users?page=${page}&per_page=10&search=${encodeURIComponent(query)}`);
  table("users", ["Email", "Username", "Joined", "Scans", "Renders", "Plan"], list.rows.map((u) => {
    const plan = document.createElement("select"); plan.setAttribute("aria-label", `Plan of ${u.email}`);
    for (const p of ["basic", "plus", "pro"]) plan.add(new Option(p, p, false, p === u.plan));
    plan.addEventListener("change", async () => { try { await api("POST", `/admin/users/${u.id}/limits`, { plan: plan.value }); await users(); } catch (e) { alert(e.message); plan.value = u.plan; } });
    return [u.email, u.username, day(u.created_at.slice(0, 10)), `${u.item_scan_used} / ${u.item_scan_limit}`, `${u.try_on_used} / ${u.try_on_limit}`, plan];
  }));
  const last = Math.max(1, Math.ceil(list.total / 10)), turn = (text, to, off) => { const b = document.createElement("button"); b.className = "link"; b.textContent = text; b.disabled = off; b.onclick = () => { page = to; users(); }; return b; };
  $("pages").replaceChildren(turn("Previous", page - 1, page <= 1), ` Page ${page} of ${last} `, turn("Next", page + 1, page >= last));
}

async function signIn(form) {
  $("problem").textContent = "";
  try { token = (await api("POST", "/admin/token", new URLSearchParams(form))).access_token; await board(); } catch (e) { $("problem").textContent = e.message; }
}
$("login").addEventListener("submit", (e) => { e.preventDefault(); signIn(new FormData(e.target)); });
$("demo").addEventListener("click", () => signIn({ username: "admin@example.com", password: "dashboard-2026" }));
$("range").addEventListener("change", board);
$("find").addEventListener("submit", (e) => { e.preventDefault(); query = new FormData(e.target).get("q"); page = 1; users(); });
addEventListener("resize", () => { if (data) draw(); });
$("demo").hidden = !(await (await fetch("/health-check")).json()).dev_mailbox;
$("login").hidden = false;
