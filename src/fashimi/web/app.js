// The demo client. It follows the screens of the mobile app and only calls the public API.
// No framework and no build step.
import { el, icon, load, save } from "./dom.js";
import { api, act, clearPictures, engine, img, onSignOut, pollJobs, state, toast, waitFor } from "./core.js";
import { onboarding, openStep } from "./onboarding.js";
import { closet, item, scan, tryOnPicker } from "./closet.js";
import { chat } from "./chat.js";
import { look, looks, outfits } from "./looks.js";

const screen = document.getElementById("screen");
const TABS = [["home", "Home", "home"], ["chat", "AI", "sparkle"], ["closet", "Closet", "hanger"]];
const PAGES = { home, chat, closet, item, scan, tryOnPicker, look, looks, outfits, onboarding, profile, archive };
let trail = [], ticker;

/** Moves to a page. `reset` starts a new history, which the tabs use. */
export function go(name, props = {}, { reset = false, replace = false } = {}) {
  if (reset) trail = [];
  if (replace) trail.pop();
  trail.push([name, props]);
  draw();
}
export function back() { trail.pop(); if (!trail.length) trail = [["home", {}]]; draw(); }
export const redraw = () => draw(true);

let drawing = 0;
async function draw(keepScroll = false) {
  const turn = ++drawing, [name, props] = trail.at(-1), top = screen.querySelector(".view")?.scrollTop || 0;
  clearInterval(ticker);
  document.getElementById("scores").hidden = true;
  try {
    const parts = await PAGES[name](props);
    if (turn !== drawing) return;
    const tab = TABS.find(([id]) => id === name);
    screen.replaceChildren(...[parts].flat(), ...(tab ? [nav(name)] : []));
    if (keepScroll && screen.querySelector(".view")) screen.querySelector(".view").scrollTop = top;
    readyBanner();
    screen.dispatchEvent(new Event("drawn"));
  } catch (error) { if (state.token) toast(error.message, true); }
}

const nav = (now) => el("nav", { class: "nav", "aria-label": "Main" }, TABS.map(([id, label, glyph]) =>
  el("button", { "aria-current": id === now ? "page" : null, onclick: () => go(id, {}, { reset: true }) }, icon(glyph), label)));

/** The app's black pill: it follows a render while the user does something else. */
function readyBanner() {
  screen.querySelector(".ready")?.remove();
  const pending = state.pending, name = trail.at(-1)?.[0];
  if (!pending || name === "look" || !TABS.some(([id]) => id === name)) return;
  const what = pending.kind === "avatar" ? "Avatar" : "Try-On";
  screen.append(el("button", { class: "ready", onclick: () => { const id = pending.id; if (pending.done) state.pending = null; go("look", { id }); } },
    pending.done ? icon("check") : el("span", { class: "spin" }), pending.done ? `${what} ready!` : `Generating ${what}...`,
    pending.done ? el("small", {}, "View") : null));
}

/** Watches one render until it ends, on any page. */
export async function follow(started) {
  const { look: made } = started;
  if (made.status === "Completed") return made;
  state.pending = { id: made.try_on_id, kind: made.kind, done: false };
  readyBanner();
  const ended = await waitFor(async () => {
    const now = await api("GET", `/avatar/check_try_on_status/${made.try_on_id}`, null, { quiet: true });
    return now.status === "In Progress" ? null : now;
  });
  const mine = state.pending?.id === made.try_on_id;
  if (ended.status === "Failed") { if (mine) state.pending = null; toast(`${ended.error || "The render failed."} It was not counted.`, true); }
  else if (mine) state.pending.done = true;
  readyBanner();
  return ended;
}

// --- Entrance --------------------------------------------------------------------------------------

function welcome() {
  screen.replaceChildren(el("div", { class: "view welcome" },
    el("div", { class: "logo" }, "FASHIMI"),
    el("div", { class: "hero" }, el("div", {}, el("h1", {}, "Your closet, on your own avatar"), el("p", {}, "Scan what you own. Try outfits on. Ask for a suggestion."))),
    el("div", { class: "doors" },
      el("button", { class: "pill grey", onclick: () => form("in") }, "Login"),
      el("button", { class: "pill pale", onclick: () => form("up") }, "Sign Up"))));
}

export const field = (label, props) => el("label", { class: "field" }, label, el("input", { required: true, ...props }));
export const backLink = (go = back, label = "Back") => el("button", { class: "back", onclick: go }, icon("left"), label);

function form(mode) {
  const make = mode === "up", forgot = mode === "forgot";
  const title = { in: "Welcome Back!", up: "Create your account", forgot: "Forgot your password?" }[mode];
  screen.replaceChildren(el("form", { class: "view pad", onsubmit: act(async (e) => {
    const f = Object.fromEntries(new FormData(e.target));
    if (forgot) { const { message } = await api("POST", "/user/forgot-password", { email: f.email }); await mailbox(f.email, "Reset password", message); return; }
    if (!make) return signIn(f.username, f.password);
    if (!f.username) delete f.username;
    await api("POST", "/create-user", f);
    await mailbox(f.email, "Confirm my email", "Check your email to confirm your account.", f);
  }) },
  el("div", {}, backLink(() => (forgot ? form("in") : welcome()))),
  el("h1", { class: "title" }, title),
  make || forgot ? field("Email", { name: "email", type: "email", autocomplete: "email", placeholder: "you@example.com" }) : null,
  forgot ? null : field(make ? "Username (optional)" : "Email or username", { name: "username", autocomplete: "username", required: !make }),
  forgot ? null : field("Password", { name: "password", type: "password", autocomplete: make ? "new-password" : "current-password", minlength: make ? 10 : null, placeholder: make ? "At least 10 characters" : "" }),
  make || forgot ? null : el("p", { style: "text-align:right;margin-bottom:20px" }, el("button", { type: "button", class: "plain", onclick: () => form("forgot") }, "Forgot Password?")),
  el("button", { class: "pill" }, make ? "Sign Up" : forgot ? "Send reset link" : "Sign In"),
  forgot ? null : el("p", { style: "text-align:center;margin-top:18px" }, make ? "Already have an account? " : "New here? ",
    el("button", { type: "button", class: "plain", onclick: () => form(make ? "in" : "up") }, make ? "Sign In" : "Sign Up"))));
}

/** In local mode the server keeps its emails, so the demo can show them. */
async function mailbox(email, label, message, account) {
  const [mail] = state.health.dev_mailbox ? await api("GET", `/dev/mailbox?email=${encodeURIComponent(email)}`) : [];
  if (!mail) { form("in"); return toast(message); }
  screen.replaceChildren(el("div", { class: "view pad" }, el("div", {}, backLink(() => form("in"))),
    el("h1", { class: "title" }, "Check your email"),
    el("p", {}, "This is a local copy, so the message was kept here instead of being sent."),
    el("div", { class: "why", style: "margin:20px 0" }, el("b", {}, mail.subject), el("p", {}, mail.body)),
    el("button", { class: "pill", onclick: act(async () => {
      const link = new URL(mail.link);
      if (!account) return void window.open(link.pathname + link.search, "_blank", "noopener");
      await api("GET", link.pathname + link.search);
      await signIn(account.email, account.password);
    }) }, label)));
}

async function signIn(username, password) {
  const { access_token } = await api("POST", "/token", new URLSearchParams({ username, password }));
  state.token = access_token; save("token", access_token);
  await enter();
}

async function enter() {
  await refreshInfo();
  pollJobs();
  if (state.info.stage < 5) return go("onboarding", {}, { reset: true });
  const [running] = (await api("POST", "/avatar/try_ons/search", { limit: 5 })).filter((l) => l.status === "In Progress");
  if (running) follow({ look: running });
  go("home", {}, { reset: true });
}

export async function refreshInfo() { state.info = await api("GET", "/user/personal-info"); return state.info; }

function leave() {
  save("token", null); clearPictures(); clearInterval(ticker);
  Object.assign(state, { token: null, info: null, session: null, pending: null, jobs: [] });
  trail = []; drawing++; engine(); welcome();
}
onSignOut(leave);

// --- Home ------------------------------------------------------------------------------------------

const hue = (t) => (t >= 18 ? "sun" : t >= 8 ? "cloud" : "snow");
const DEGREES = [32, 24, 17, 9, 2];

async function home() {
  const [current, items] = await Promise.all([api("GET", "/avatar/current"), api("POST", "/closet/fetch_closet", { limit: 60 })]);
  const name = (state.info.data?.full_name || "there").split(" ")[0];
  const making = state.pending && !state.pending.done;
  const slides = [
    el("button", { class: "slide sky", onclick: () => go("outfits") }, el("h2", {}, "Style with AI"), el("p", {}, "Your closet, understood"), el("div", { class: "tags" }, el("span", {}, "Work"), el("span", {}, "Travel"), el("span", {}, "Night out"))),
    el("button", { class: "slide night", onclick: () => go("tryOnPicker") }, el("h2", {}, "Try outfits on you"), el("p", {}, "See any outfit on your own avatar.")),
    el("button", { class: "slide blush", onclick: () => go("chat", { mode: "surprise_me" }, { reset: true }) }, el("h2", {}, "Get a surprise"), el("p", {}, "I'll mix it up for you.")),
  ];
  const dots = slides.map(() => el("i")); let at = 0;
  const show = (n) => { at = n; slides.forEach((s, i) => { s.classList.toggle("on", i === n); s.tabIndex = i === n ? 0 : -1; dots[i].classList.toggle("on", i === n); }); };
  show(0); clearInterval(ticker); ticker = setInterval(() => show((at + 1) % 3), 5000);
  return [
    el("header", { class: "top" }, el("button", { class: "me", "aria-label": "Your profile", onclick: () => go("profile") }, img("/user/image?field=faceshot", "")), el("strong", {}, `Hi, ${name}! 👋`)),
    el("main", { class: "view pad" },
      el("div", { style: "position:relative;flex:none" },
        el("button", { class: "card", "aria-label": current ? `Open ${current.name}` : "Create your avatar", onclick: act(async () => (current ? go("look", { id: current.try_on_id }) : makeAvatar())) },
          current ? img(`/avatar/get_try_on_avatar/${current.try_on_id}`, "You, in your current outfit")
            : el("span", { class: "wait" }, making ? el("span", { class: "spin" }) : icon("person"), making ? "Your avatar is being made" : "Create your avatar")),
        el("button", { class: "sun", title: "Change the temperature", onclick: () => { state.temperature = DEGREES[(DEGREES.indexOf(state.temperature) + 1) % DEGREES.length]; redraw(); } },
          icon(hue(state.temperature)), el("span", {}, el("b", {}, `${state.temperature}°C`), state.info.data?.city || "Tap to change"))),
      el("div", { class: "banner", style: "flex:none" }, slides, el("div", { class: "dots" }, dots)),
      section("Recently Scanned Items", items.slice(0, 8), items.length, () => go("closet", {}, { reset: true }), (i) => go("item", { id: i.id }),
        el("button", { class: "pill", style: "margin-top:12px", onclick: () => go("scan") }, icon("camera"), "Scan Items"))),
  ];
}

export async function makeAvatar() {
  const started = await api("POST", "/avatar/generate");
  go("home", {}, { reset: true });
  follow(started).then((done) => { if (done.status === "Completed" && trail.at(-1)?.[0] === "home") { state.pending = null; draw(true); } }).catch((e) => toast(e.message, true));
}

/** One title and one horizontal row of garments or looks. */
export function section(title, list, total, viewAll, open, empty) {
  if (!list.length && !empty) return null;
  return el("section", { class: "section" },
    el("div", { class: "between" }, el("h2", {}, title), viewAll && total > 0 ? el("button", { onclick: viewAll }, `View all (${total})`) : null),
    list.length ? el("div", { class: "row" }, list.map((x) => tile(x, () => open(x)))) : empty);
}
export function tile(x, open, pressed) {
  const isLook = "try_on_id" in x, ready = isLook ? x.status === "Completed" : x.preview_status !== "In Progress";
  const path = isLook ? `/avatar/get_try_on_avatar/${x.try_on_id}` : `/closet/get_item_image/${x.id}${x.preview_status === "Completed" ? "" : "?original=true"}`;
  return el("button", { class: "item", onclick: open, "aria-pressed": pressed === undefined ? null : String(pressed) },
    el("div", {}, ready ? img(path, "") : el("span", { class: "spin" })), el("span", {}, x.name));
}

// --- Profile ---------------------------------------------------------------------------------------

async function profile() {
  const me = await api("GET", "/user/user_details"), u = me.usage;
  const meter = (label, used, limit) => [el("div", { class: "between", style: "height:auto;background:none;margin:0;border-radius:0" }, el("span", {}, label), el("span", {}, `${used}/${limit}`)), el("div", {}, el("i", { style: `width:${Math.min(100, (100 * used) / limit)}%` }))];
  const line = (glyph, label, run) => el("button", { onclick: run }, icon(glyph), label, icon("right"));
  return [el("div", { class: "bar" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")), el("h1", {}, "Profile")),
    el("main", { class: "view pad" },
      el("div", { class: "me", style: "width:96px;height:96px;margin:0 auto 10px;flex:none" }, img("/user/image?field=faceshot", "")),
      el("p", { style: "text-align:center;font-size:18px;font-weight:500" }, state.info.data.full_name), el("p", { style: "text-align:center;color:var(--muted)" }, me.email),
      el("div", { class: "usage" }, meter("Scans this month", u.item_scan_used, u.item_scan_limit), meter("Try-ons this month", u.try_on_used, u.try_on_limit)),
      el("div", { class: "list" },
        line("person", "Personal details", () => openStep(0)), line("camera", "Selfie", () => openStep(1)), line("ruler", "Measurements", () => openStep(2)),
        line("sparkle", "Styles", () => openStep(3)), line("hanger", "Fits", () => openStep(4)),
        line("refresh", "Create a new avatar", act(makeAvatar)), line("box", "Archived garments", () => go("archive"))),
      el("button", { class: "pill", style: "margin-top:24px", onclick: leave }, "Log out"))];
}

async function archive() {
  const items = await api("POST", "/closet/fetch_archive_closet", {});
  return [el("div", { class: "bar" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")), el("h1", {}, "Archived garments")),
    el("main", { class: "view pad" }, items.length ? el("div", { class: "grid" }, items.map((i) => el("div", {}, tile(i, () => {}), el("button", { class: "pill small", style: "width:100%;margin-top:6px", onclick: act(async () => { await api("POST", `/closet/${i.id}/restore`); toast(`${i.name} is back in your closet.`); redraw(); }) }, "Restore"))))
      : el("p", { class: "none" }, "Garments you delete from the closet wait here."))];
}

// --- Start -----------------------------------------------------------------------------------------

state.temperature = 17;
state.token = load("token");
state.health = await api("GET", "/health-check").catch(() => ({ models: {} }));
const { stylist, garment, avatar, try_on } = state.health.models;
document.getElementById("models").textContent = stylist && garment && avatar && try_on
  ? `${stylist} reads your photos and chats. ${garment} draws each garment. ${avatar} draws your avatar${avatar === try_on ? " and" : `, and ${try_on} draws`} the try-on. FashionCLIP and the policy pick outfits.`
  : "No image or language model is connected yet. Add FASHIMI_OPENAI_API_KEY and FASHIMI_GEMINI_API_KEY to .env and restart.";
engine();
if (state.token) enter().catch(leave); else welcome();
