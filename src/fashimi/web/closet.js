// The closet: browse, scan, one garment, and choosing garments for a try-on.
import { el, icon } from "./dom.js";
import { api, act, img, sheet, state, toast, waitFor } from "./core.js";
import { back, follow, go, redraw, section, tile } from "./app.js";

const UPPER = ["top", "activewear", "sportswear", "loungewear"];
const GROUPS = [["Tops", UPPER], ["Bottoms", ["bottom"]], ["One Piece", ["one_piece"]], ["Outerwear", ["outerwear"]], ["Footwear", ["footwear"]], ["Accessories", ["accessory", "headwear", "innerwear", "swimwear", "uniform", "costume"]]];
const SIZE_KEY = { ...Object.fromEntries(UPPER.map((t) => [t, "top"])), outerwear: "jacket", bottom: "bottom", one_piece: "one_piece", footwear: "footwear" };
const slot = (item) => (UPPER.includes(item.type) ? "top" : item.type);
const fetchCloset = () => api("POST", "/closet/fetch_closet", { limit: 200 });
const bar = (title) => el("div", { class: "bar" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")), el("h1", {}, title));

export async function closet({ only }) {
  const [items, looks] = await Promise.all([fetchCloset(), api("POST", "/avatar/try_ons/search", { kind: "try_on" })]);
  const open = (i) => go("item", { id: i.id }), openLook = (l) => go("look", { id: l.try_on_id });
  const lists = [["Favourites", [...looks, ...items].filter((x) => x.is_favorite)], ...GROUPS.map(([name, types]) => [name, items.filter((i) => types.includes(i.type))])];
  if (only) {
    const list = lists.find(([name]) => name === only)?.[1] || [];
    return [bar(only), el("main", { class: "view pad" }, el("div", { class: "grid" }, list.map((x) => tile(x, () => ("try_on_id" in x ? openLook(x) : open(x))))))];
  }
  return el("main", { class: "view pad" },
    el("h1", { style: "font-size:20px;font-weight:500;margin-bottom:18px" }, "Your Closet"),
    el("button", { class: "pill", onclick: () => go("scan") }, icon("camera"), "Scan Items"),
    el("div", { class: "actions" }, el("button", { class: "between", onclick: () => go("tryOnPicker") }, "Try-On Clothes", icon("right")), el("button", { class: "between", onclick: () => go("outfits") }, "AI Outfits", icon("right"))),
    section("Your Try-Ons", looks.slice(0, 10), looks.length, () => go("looks"), openLook),
    lists.map(([name, list]) => section(name, list.slice(0, 10), list.length, () => go("closet", { only: name }), (x) => ("try_on_id" in x ? openLook(x) : open(x)))),
    items.length ? null : el("p", { class: "none" }, "Your closet is empty. Scan a photo to add your first garments."));
}

// --- Scan ------------------------------------------------------------------------------------------

export function scan() {
  const send = (get) => act(async () => {
    const file = await get(); if (!file) return;
    const preview = URL.createObjectURL(file);
    view.replaceChildren(el("div", { class: "photo", style: "margin:0" }, el("img", { src: preview, alt: "Your photo", style: "width:100%;height:100%;object-fit:contain" })),
      el("p", { class: "none", role: "status", style: "display:flex;gap:12px;justify-content:center;align-items:center" }, el("span", { class: "spin" }), "Finding the garments in your photo"));
    try {
      const body = new FormData(); body.append("file", file, file.name || "photo.jpg");
      const result = await api("POST", "/closet/scan_item", body);
      if (view.isConnected) await found(view, result, preview);
    } catch (error) { if (view.isConnected) redraw(); throw error; }
  });
  const input = (capture) => { const i = el("input", { type: "file", accept: "image/*", capture, hidden: true, onchange: send(async () => i.files[0]) }); return i; };
  const shoot = input("environment"), choose = input(null);
  const view = el("main", { class: "view pad" },
    el("button", { class: "photo", style: "margin:0 0 18px;width:100%;aspect-ratio:1/1", onclick: () => choose.click() }, el("span", { style: "display:grid;justify-items:center;gap:12px;padding:24px;font-weight:500" }, icon("camera"), "Choose a photo", el("span", { style: "font-weight:400;color:var(--muted)" }, "One garment, or a person wearing a whole outfit. Each garment is added on its own."))),
    el("button", { class: "pill", onclick: () => shoot.click() }, icon("camera"), "Take a Photo"), shoot, choose);
  return [bar("Scan Items"), view];
}

async function found(view, result, preview) {
  const n = result.items.length, info = state.info.data || {};
  const options = await api("GET", `/user/size-options?system=${info.size_system || "UK"}&gender=${info.gender || "other"}`);
  const owned = new Map(result.items.map((i) => [i.id, i.is_owned]));
  const cards = result.items.map((i) => {
    const box = el("div", {}, el("span", { class: "spin", role: "img", "aria-label": `Drawing ${i.name}` }));
    const labels = options[SIZE_KEY[i.type]];
    const size = labels && el("select", { "aria-label": `What size is this ${i.name}?`, onchange: act(async () => { await api("PATCH", `/closet/modify_item/${i.id}`, { size: size.value || null }); toast("Size saved"); }) },
      el("option", { value: "" }, "No size"), labels.map((s) => el("option", { value: s, selected: s === i.size }, `Size ${s}`)));
    const own = el("label", { style: "display:flex;gap:6px;align-items:center" }, el("input", { type: "checkbox", checked: owned.get(i.id), onchange: act(async (e) => { await api("PATCH", `/closet/modify_item/${i.id}`, { is_owned: e.target.checked }); }) }), "I own it");
    return el("div", { class: "found", "data-id": String(i.id) }, box, el("div", {}, el("h3", {}, i.name), el("p", {}, i.description), el("div", { style: "display:flex;gap:14px;flex-wrap:wrap" }, size, own)));
  });
  const note = el("p", { style: "color:var(--muted)", role: "status" }, "Each one is being drawn from your photo.");
  view.replaceChildren(el("div", { style: "display:flex;gap:14px;align-items:center" }, el("img", { src: preview, alt: "Your photo", style: "width:64px;height:84px;object-fit:cover;border-radius:10px" }),
    el("div", {}, el("p", { class: "ask" }, `${n} garment${n > 1 ? "s" : ""} added`), note)),
  ...cards, el("div", { style: "margin-top:20px;display:grid;gap:8px" }, el("button", { class: "pill", onclick: () => go("closet", {}, { reset: true }) }, "Done"), el("button", { class: "pill pale", onclick: () => go("scan", {}, { replace: true }) }, "Scan Another")));
  // The catalogue pictures arrive one by one.
  await Promise.all(result.items.map(async (i, at) => {
    const done = await waitFor(async () => {
      const now = (await api("POST", "/closet/fetch_closet", { limit: 200 }, { quiet: true })).find((x) => x.id === i.id);
      return !now || now.preview_status !== "In Progress" ? now || { preview_status: "Failed" } : null;
    }, 1200);
    if (done.preview_status === "Completed") cards[at].firstChild.replaceChildren(img(`/closet/get_item_image/${i.id}`, i.name));
    else if (view.isConnected) { cards[at].firstChild.replaceChildren(icon("hanger")); toast(`The picture of ${i.name} failed. Its photo is kept.`, true); }
  }));
  note.textContent = "Drawn from your photo and saved to your closet.";
}

// --- One garment -----------------------------------------------------------------------------------

export async function item({ id }) {
  const items = await fetchCloset(), it = items.find((i) => i.id === id);
  if (!it) { back(); return []; }
  const similar = await api("GET", `/closet/${id}/similar?limit=6`);
  if (it.preview_status === "In Progress") setTimeout(() => { if (document.querySelector(".photo .spin")) redraw(); }, 3000);
  const heart = el("button", { class: "round", "aria-label": "Favourite", "aria-pressed": String(it.is_favorite), onclick: act(async () => { await api("PATCH", `/closet/modify_item/${id}`, { is_favorite: !it.is_favorite }); redraw(); }) }, icon("heart", it.is_favorite));
  const facts = [["Colour", it.color], ["Size", it.size], ["Style", it.style], ["Occasion", it.occasion], ["Weather", it.weather], ["Brand", it.brand === "unknown" ? null : it.brand]].filter(([, v]) => v);
  return [el("div", { style: "display:flex;align-items:center;gap:12px;padding:16px 16px 0;flex:none" }, el("button", { class: "round", "aria-label": "Back", onclick: back }, icon("left")),
    el("div", { style: "flex:1;text-align:center;min-width:0" }, el("h1", { style: "font-size:16px;font-weight:500" }, it.name), el("p", { style: "color:var(--muted);text-transform:capitalize" }, it.type.replace("_", " "))), heart),
  el("main", { class: "view" },
    el("div", { class: "photo" }, it.preview_status === "In Progress" ? el("span", { class: "spin" }) : img(`/closet/get_item_image/${id}${it.preview_status === "Completed" ? "" : "?original=true"}`, it.name),
      el("button", { class: "round white", "aria-label": "Edit", onclick: () => edit(it) }, icon("pen")),
      el("button", { class: "round white", "aria-label": "Delete", onclick: () => { const close = sheet("Delete this garment?", el("p", { style: "margin-bottom:18px" }, "It moves to your archive. You can restore it from your profile."), el("button", { class: "pill", onclick: act(async () => { await api("POST", `/closet/${id}/archive`); close(); back(); toast(`${it.name} was archived.`); }) }, "Delete")); } }, icon("bin"))),
    el("div", { style: "padding:4px 20px 24px" }, el("p", {}, it.description), el("dl", { class: "facts" }, facts.map(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])),
      el("button", { class: "pill", style: "margin-top:20px", onclick: () => go("tryOnPicker", { picked: [id] }) }, "Try It On"),
      section("Similar in your closet", similar, 0, null, (i) => go("item", { id: i.id }))))];
}

async function edit(it) {
  const info = state.info.data, labels = (await api("GET", `/user/size-options?system=${info.size_system || "UK"}&gender=${info.gender || "other"}`))[SIZE_KEY[it.type]] || [];
  let size = it.size;
  const buttons = labels.map((s) => el("button", { type: "button", class: "dot", "aria-pressed": String(s === size), onclick: () => { size = s; buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.textContent === s))); } }, s));
  const name = el("input", { value: it.name, maxlength: "80", required: true });
  const own = el("input", { type: "checkbox", checked: it.is_owned });
  const close = sheet("Edit garment", el("label", { class: "field" }, "Name", name),
    labels.length ? el("div", { class: "sizes", style: "margin:0 0 18px" }, el("h3", {}, `What size is this ${it.type.replace("_", "-")}?`), el("div", { class: "row" }, buttons)) : null,
    el("div", { class: "between", style: "margin-bottom:20px" }, "Do you own this item?", el("label", { class: "switch" }, own, el("span"))),
    el("button", { class: "pill", onclick: act(async () => { if (!name.reportValidity()) return; await api("PATCH", `/closet/modify_item/${it.id}`, { name: name.value, size: size || null, is_owned: own.checked }); close(); redraw(); toast("Garment saved"); }) }, "Save"));
}

// --- Choosing garments for a try-on ------------------------------------------------------------------

export async function tryOnPicker({ picked = [], pose = "suggested" }) {
  const [all, poses] = await Promise.all([fetchCloset(), api("GET", "/avatar/poses")]);
  const items = all.filter((i) => i.preview_status === "Completed" && i.is_owned), byId = new Map(items.map((i) => [i.id, i]));
  const chosen = new Set(picked.filter((id) => byId.has(id)));
  const tiles = new Map();
  const refresh = () => {
    tiles.forEach((node, id) => node.setAttribute("aria-pressed", String(chosen.has(id))));
    const types = new Set([...chosen].map((id) => slot(byId.get(id)))), ready = types.has("one_piece") || (types.has("top") && types.has("bottom"));
    start.disabled = !ready; start.textContent = ready ? "Try On" : types.size ? (types.has("top") ? "Choose a bottom" : types.has("bottom") ? "Choose a top" : "Choose a top and a bottom") : "Choose your garments";
  };
  // One garment of each type, and a dress takes the place of a top and a bottom.
  const press = (i) => {
    if (!chosen.delete(i.id)) {
      const mine = slot(i), out = mine === "accessory" ? [] : mine === "one_piece" ? ["one_piece", "top", "bottom"] : ["top", "bottom"].includes(mine) ? [mine, "one_piece"] : [mine];
      for (const id of [...chosen]) if (out.includes(slot(byId.get(id)))) chosen.delete(id);
      chosen.add(i.id);
    }
    refresh();
  };
  const start = el("button", { class: "pill", onclick: act(async () => {
    const started = await api("POST", "/avatar/try_on", { item_ids: [...chosen], pose });
    follow(started).catch((e) => toast(e.message, true));
    go("look", { id: started.look.try_on_id, fresh: true }, { replace: true });
  }) });
  const chips = [{ id: "suggested", name: "Suggested" }, ...poses].map((p) => { const b = el("button", { class: "chip pilly", "aria-pressed": String(p.id === pose), onclick: () => { pose = p.id; chips.forEach((c) => c.setAttribute("aria-pressed", String(c === b))); } }, p.name); return b; });
  const lists = GROUPS.map(([name, types]) => [name, items.filter((i) => types.includes(i.type))]).filter(([, list]) => list.length);
  const view = el("main", { class: "view pad" }, el("p", { class: "ask" }, "Pose"),
    el("div", { class: "row", style: "gap:8px;margin:10px -20px 0;padding:2px 20px;flex:none" }, chips),
    lists.map(([name, list]) => el("section", { class: "section" }, el("h2", { style: "font-size:16px;font-weight:500" }, name), el("div", { class: "row" }, list.map((i) => { const t = tile(i, () => press(i), chosen.has(i.id)); tiles.set(i.id, t); return t; })))),
    lists.length ? null : el("p", { class: "none" }, "Scan a few garments first."));
  refresh();
  return [bar("Try-On Clothes"), view, el("div", { class: "foot" }, start)];
}
