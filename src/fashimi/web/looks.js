// A finished look, all looks, and AI outfit generation.
import { el, icon } from "./dom.js";
import { api, act, img, pictureUrl, sheet, showScores, state, toast, waitFor } from "./core.js";
import { back, follow, go, redraw, tile } from "./app.js";

const why = new Map(); // look id: the recommender's answer, kept for this visit

export async function looks() {
  const list = await api("POST", "/avatar/try_ons/search", { kind: "try_on", limit: 200 });
  return [el("div", { class: "bar" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")), el("h1", {}, "Your Try-Ons")),
    el("main", { class: "view pad" }, el("div", { class: "grid" }, list.map((l) => tile(l, () => go("look", { id: l.try_on_id })))))];
}

export async function look({ id }) {
  let l = await api("GET", `/avatar/check_try_on_status/${id}`);
  if (state.pending?.id === id && state.pending.done) state.pending = null;
  const isAvatar = l.kind === "avatar", items = l.items_used.length ? (await api("POST", "/closet/fetch_closet", { limit: 200 })).filter((i) => l.items_used.includes(i.id)) : [];
  const reason = why.get(id);
  showScores(reason?.breakdown);
  const path = `/avatar/get_try_on_avatar/${id}`;
  const top = el("div", { style: "padding:14px 20px 0;flex:none" }, backLinkHome());
  if (l.status !== "Completed") {
    if (l.status === "In Progress") waitFor(async () => (await api("GET", `/avatar/check_try_on_status/${id}`, null, { quiet: true })).status !== "In Progress").then(() => { if (stage.isConnected) redraw(); }).catch(() => {});
    const stage = el("div", { class: "look" }, el("div", { class: "wait", role: "status" }, l.status === "Failed" ? icon("close") : el("span", { class: "spin" }), l.status === "Failed" ? "This render failed. It was not counted." : isAvatar ? "Generating your avatar" : "Generating your look"), thumbs(items));
    return [top, el("main", { class: "view" }, el("h1", { class: "name" }, isAvatar ? "My avatar" : "New look"), stage, reasonCard(l, reason))];
  }
  const button = (glyph, label, run, on = false, solid = false) => el("button", { class: on ? "on" : null, onclick: act(run) }, icon(glyph, solid), label);
  const remove = async () => {
    const close = sheet("Delete this look?", el("p", { style: "margin-bottom:18px" }, "It moves to your archive."), el("button", { class: "pill", onclick: act(async () => { await api("POST", `/avatar/try_ons/${id}/archive`); close(); back(); toast("Look deleted"); }) }, "Delete"));
  };
  const share = async () => {
    const blob = await (await fetch(await pictureUrl(path))).blob(), file = new File([blob], `${l.name}.png`, { type: "image/png" });
    if (navigator.canShare?.({ files: [file] })) return navigator.share({ files: [file] }).catch(() => {});
    el("a", { href: URL.createObjectURL(blob), download: file.name }).click(); toast("Picture saved");
  };
  const rename = () => {
    const input = el("input", { value: l.name, maxlength: "60", required: true });
    const close = sheet("Rename look", el("label", { class: "field" }, "Name", input), el("button", { class: "pill", onclick: act(async () => { if (!input.reportValidity()) return; await api("PATCH", `/avatar/try_ons/${id}`, { name: input.value }); close(); redraw(); }) }, "Save"));
  };
  return [top, el("main", { class: "view" },
    el("h1", { class: "name" }, l.name, el("button", { "aria-label": "Rename", onclick: rename }, icon("pen"))),
    el("div", { class: "look" }, img(path, `You in ${l.name}`), thumbs(items),
      el("div", { class: "side" },
        l.is_active ? button("power", "Active", async () => toast("You are wearing this look."), true) : button("power", "Activate", async () => { await api("POST", `/avatar/try_ons/${id}/activate`); redraw(); toast("This is now your current outfit."); }),
        button("heart", "Favourite", async () => { await api("POST", `/avatar/try_ons/${id}/toggle_favorite`); redraw(); }, l.is_favorite, l.is_favorite),
        button("share", "Share", share), l.is_active ? null : button("bin", "Delete", remove))),
    reasonCard(l, reason))];
}
const backLinkHome = () => el("button", { class: "back", onclick: back }, icon("left"), "Back");
const thumbs = (items) => el("div", { class: "thumbs" }, items.slice(0, 6).map((i) => el("button", { "aria-label": i.name, onclick: () => go("item", { id: i.id }) }, img(`/closet/get_item_image/${i.id}`, ""))));
function reasonCard(l, reason) {
  if (!reason && !l.pose_text) return null;
  return el("div", { class: "why" }, reason ? [el("b", {}, "Why this outfit"), el("p", {}, reason.rationale)] : null, l.pose_text ? [el("b", {}, l.pose === "suggested" ? "Suggested pose" : "Pose"), el("p", {}, `${l.pose_text[0].toUpperCase() + l.pose_text.slice(1)}.`)] : null);
}

// --- AI outfits ------------------------------------------------------------------------------------

const ASK = {
  occasion: ["Occasion", "What is this outfit for?", ["Everyday", "Work / Office", "Party / Night Out", "Date", "Travel / Airport", "Gym / Active", "Formal Event"]],
  mood: ["Mood", "How do you feel today?", ["Confident", "Chill", "Bold", "Lazy / Low Effort", "Happy", "Moody / Dark", "Adventurous"]],
  style_intention: ["Style Intention", "What vibe do you want to give?", ["Trendy / Fashion-Forward", "Minimalist", "Statement / Attention-Grabbing", "Timeless / Classic", "Streetwear / Edgy", "Professional / Polished", "Comfy-Casual"]],
};
let request = { occasion: "Everyday", mood: "Chill", style_intention: "Timeless / Classic" }, useWeather = true;

export function outfits() {
  const groups = Object.entries(ASK).map(([key, [title, question, options]]) => {
    const chips = options.map((o) => { const b = el("button", { class: "chip", "aria-pressed": String(request[key] === o), onclick: () => { request[key] = o; chips.forEach((c) => c.setAttribute("aria-pressed", String(c === b))); } }, o); return b; });
    return el("section", { class: "group" }, el("h2", {}, title), el("p", {}, `(${question})`), el("div", { class: "chips" }, chips));
  });
  const ask = () => ({ ...request, temperature_c: useWeather ? state.temperature : null });
  return [el("div", { class: "bar" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")), el("h1", {}, "AI Outfit Generation")),
    el("main", { class: "view pad", style: "padding-top:0" }, groups,
      el("section", { class: "group between" }, el("div", {}, el("h2", {}, "Weather Consideration"), el("p", {}, `Dress for ${state.temperature}°C`)),
        el("label", { class: "switch black" }, el("input", { type: "checkbox", "aria-label": "Weather Consideration", checked: useWeather, onchange: (e) => { useWeather = e.target.checked; } }), el("span")))),
    el("div", { class: "foot" }, el("button", { class: "pill", onclick: act(async () => options(await api("POST", "/persona/recommendations/options", ask()))) }, "Generate Outfit"))];
}

/** Three outfits to choose from. The scores of the first one show in the side panel. */
async function options(found) {
  if (!found.length) throw new Error("Your closet needs a top and a bottom, or a dress, before I can build an outfit.");
  const items = new Map((await api("POST", "/closet/fetch_closet", { limit: 200 })).map((i) => [i.id, i]));
  showScores(found[0].breakdown);
  const close = sheet(found.length > 1 ? "Choose an outfit" : "Your outfit", found.map((o, n) => el("section", { style: "padding:12px 0;border-top:1px solid #ececec" },
    el("div", { class: "between" }, el("strong", { style: "font-weight:500" }, n ? `Option ${n + 1}` : "Best match"), el("span", {}, `Score ${Math.round(o.score * 100)}`)),
    el("div", { class: "pieces" }, o.item_ids.map((i) => img(`/closet/get_item_image/${i}`, items.get(i)?.name || ""))),
    el("p", { style: "margin-bottom:10px" }, o.rationale),
    el("button", { class: n ? "pill pale" : "pill", onclick: act(async () => { await wear(o); close(); }) }, "Try It On"))));
}

export async function wear({ item_ids, rationale, breakdown }) {
  const started = await api("POST", "/avatar/try_on", { item_ids });
  if (rationale) why.set(started.look.try_on_id, { rationale, breakdown });
  follow(started).catch((e) => toast(e.message, true));
  go("look", { id: started.look.try_on_id });
}
