// FIA, the stylist. It understands the request; the recommender picks the garments.
import { el, icon } from "./dom.js";
import { api, act, img, sheet, showScores, state } from "./core.js";
import { go } from "./app.js";
import { wear } from "./looks.js";

const MODES = [["default", "Default", "sparkle"], ["find_look", "Find this look", "search"], ["scan_size", "Scan for size", "ruler"], ["surprise_me", "Surprise me", "gift"], ["shop_trends", "Shop trends", "bag"]];
const START = { find_look: "Find me a smart look for the office", scan_size: "What size should I take in a jacket?", surprise_me: "Surprise me with an outfit", shop_trends: "What is trending right now?", default: "What should I wear to dinner tonight?" };

export async function chat({ mode: asked, session }) {
  const messages = await api("GET", `/persona/chat/history?limit=60${session ? `&session_id=${session}` : ""}`);
  let mode = asked || state.mode || "default";
  const log = el("div", { role: "log", "aria-live": "polite", style: "margin-top:auto;padding-top:16px" }, messages.map(bubble));
  const tiles = MODES.map(([id, label, glyph]) => el("button", { "aria-pressed": String(id === mode), onclick: () => { mode = state.mode = id; input.placeholder = START[id]; tiles.forEach((t, i) => t.setAttribute("aria-pressed", String(MODES[i][0] === id))); input.focus(); } }, icon(glyph), label));
  const input = el("input", { "aria-label": "Message", placeholder: START[mode], maxlength: "2000", autocomplete: "off" });
  const view = el("main", { class: "view pad" }, el("h1", { style: "font-size:20px;font-weight:500" }, "What can I do for you?"), el("div", { class: "modes" }, tiles), log);
  const down = () => { view.scrollTop = view.scrollHeight; };
  const send = act(async (e) => {
    e.preventDefault();
    const message = input.value.trim() || START[mode]; input.value = "";
    const mine = bubble({ role: "user", content: message }), wait = el("div", { class: "msg" }, el("i", {}, "F"), el("div", { "aria-label": "FIA is writing" }, "…"));
    log.append(mine, wait); down();
    try {
      const answer = await api("POST", "/persona/chat", { message, mode, session_id: session });
      wait.replaceWith(bubble({ role: "assistant", content: answer.reply, meta: { item_ids: answer.item_ids, recommendation_id: answer.recommendation_id } }));
      title.textContent = answer.title;
      if (answer.recommendation_id) showScores((await api("GET", `/persona/recommendations/${answer.recommendation_id}`)).breakdown);
    } catch (error) { wait.remove(); mine.remove(); input.value = message; throw error; }
    down();
  });
  const sessions = await api("GET", "/persona/chat/session/list");
  const title = el("strong", {}, sessions.find((s) => (session ? s.id === session : s.is_active))?.title || "New chat");
  const past = () => { const close = sheet("Your chats", el("div", { class: "list" }, sessions.filter((s) => +s.messages).map((s) => el("button", { onclick: () => { close(); go("chat", { session: s.id }, { reset: true }); } }, s.title, icon("right"))), sessions.some((s) => +s.messages) ? null : el("p", { class: "none" }, "No chats yet."))); };
  requestAnimationFrame(() => requestAnimationFrame(() => { if (messages.length) down(); }));
  return [el("header", { class: "chatbar" }, el("button", { class: "round", "aria-label": "Past chats", onclick: act(past) }, icon("history")), title,
    el("button", { class: "round", "aria-label": "New chat", onclick: act(async () => { await api("POST", "/persona/chat/session/start"); go("chat", {}, { reset: true }); }) }, icon("plus"))),
  view, el("form", { class: "say", onsubmit: send }, input, el("button", { "aria-label": "Send" }, icon("send")))];
}

function bubble({ role, content, meta }) {
  if (role === "user") return el("div", { class: "msg user" }, el("div", {}, content));
  const ids = meta?.item_ids || [];
  return el("div", { class: "msg" }, el("i", { "aria-hidden": "true" }, "F"), el("div", {}, content, ids.length ? [
    el("div", { class: "pieces" }, ids.map((id) => img(`/closet/get_item_image/${id}`, ""))),
    el("button", { class: "pill small", onclick: act(async () => {
      const saved = meta.recommendation_id ? await api("GET", `/persona/recommendations/${meta.recommendation_id}`) : {};
      await wear({ item_ids: ids, rationale: saved.rationale, breakdown: saved.breakdown });
    }) }, "Try It On")] : null));
}
