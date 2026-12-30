// Onboarding: about you, selfie, measurements, styles, fits. The avatar is built from these.
import { el, icon } from "./dom.js";
import { api, act, clearPictures, img, state, toast } from "./core.js";
import { back, backLink, field, go, makeAvatar, refreshInfo } from "./app.js";

const STYLES = ["Casual", "Formal", "Chic", "Boho", "Sporty", "Streetwear", "Vintage", "Minimalist"];
const FITS = {
  Tops: ["Slim Fit", "Regular Fit", "Relaxed Fit", "Oversized Fit", "Cropped Fit", "Tailored Fit"],
  Bottoms: ["Skinny Fit", "Slim Fit", "Regular Fit", "Relaxed Fit", "Loose Fit", "Baggy Fit", "Tapered Fit", "Straight Fit"],
  "One Piece": ["Bodycon Fit", "A-Line Fit", "Wrap Fit", "Shift Fit", "Empire Fit", "Mermaid Fit"],
};
const SIZES = [["top", "Top size"], ["jacket", "Jacket size"], ["bottom", "Bottom size"], ["one_piece", "One-piece size"], ["footwear", "Footwear size"]];
const STEPS = [about, selfie, sizes, styles, fits];
const REQUIRED = ["top", "bottom", "footwear"];

export const openStep = (step) => go("onboarding", { step, editing: true });

export async function onboarding({ step = state.info.stage, editing = false }) {
  step = Math.min(step, 4);
  const info = state.info.data || {};
  const next = async (message) => {
    await refreshInfo();
    if (editing) { back(); toast(message); return; }
    if (step < 4) return go("onboarding", { step: step + 1 }, { replace: true });
    await makeAvatar();
  };
  const left = 4 - step;
  const head = editing ? el("div", { style: "padding-top:4px" }, backLink()) : el("div", { class: "steps" },
    el("div", { role: "progressbar", "aria-label": "Onboarding", "aria-valuenow": String(step + 1), "aria-valuemin": "1", "aria-valuemax": "5" }, el("i", { style: `width:${(step + 1) * 20}%` })),
    el("p", {}, left ? `${left} step${left > 1 ? "s" : ""} remaining` : "Final step"));
  return STEPS[step](info, next, head, !editing && step ? () => go("onboarding", { step: step - 1 }, { replace: true }) : null);
}

const page = (head, prev, body, foot) => [el("main", { class: "view pad" }, head, body), el("div", { class: "foot" }, foot, prev ? el("p", { style: "text-align:center;margin-top:8px" }, el("button", { type: "button", class: "plain", onclick: prev }, "Go back")) : null)];
const save = (fields) => api("POST", "/user/personal-info", fields);

function about(info, next, head) {
  const pick = el("select", { name: "gender", required: true }, el("option", { value: "" }, "Select"), [["female", "Female"], ["male", "Male"], ["other", "Other"]].map(([v, t]) => el("option", { value: v, selected: info.gender === v }, t)));
  const today = new Date(), adult = `${today.getFullYear() - 18}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  const form = el("form", { id: "about", onsubmit: act(async (e) => {
    const f = Object.fromEntries(new FormData(e.target));
    for (const key of ["weight_kg", "city", "country"]) if (!f[key]) delete f[key];
    // The size charts differ, so sizes of the other chart no longer hold.
    const chart = (g) => (g === "male" ? "men" : "women");
    if (info.gender && chart(info.gender) !== chart(f.gender)) for (const [key] of SIZES) f[`${key}_size`] = null;
    await save(f); await next("Details saved");
  }) },
  el("p", { class: "ask", style: "margin-bottom:16px" }, "Tell us about you"),
  field("Full name", { name: "full_name", value: info.full_name || "", autocomplete: "name", maxlength: "120" }),
  el("div", { class: "two" }, field("Birthday (18 or older)", { name: "birthdate", type: "date", max: adult, value: info.birthdate || "" }), el("label", { class: "field" }, "Gender", pick)),
  el("div", { class: "two" }, field("Height in cm", { name: "height_cm", type: "number", min: "120", max: "230", step: "0.5", value: info.height_cm ? String(+info.height_cm) : "" }), field("Weight in kg (optional)", { name: "weight_kg", type: "number", min: "30", max: "300", step: "0.5", required: false, value: info.weight_kg ? String(+info.weight_kg) : "" })),
  el("div", { class: "two" }, field("City (optional)", { name: "city", required: false, value: info.city || "" }), field("Country (optional)", { name: "country", required: false, value: info.country || "" })));
  return page(head, null, form, el("button", { class: "pill", form: "about" }, "Save Details"));
}

function selfie(info, next, head, prev) {
  let file = null, stream = null, has = Boolean(info.face_shot_image_path);
  const input = el("input", { type: "file", accept: "image/*", "aria-label": "Choose a selfie", onchange: () => { if (input.files[0]) use(input.files[0]); } });
  const frame = el("label", { class: "selfie" }, has ? img("/user/image?field=faceshot", "Your selfie") : icon("person"), input);
  const stop = () => { stream?.getTracks().forEach((t) => t.stop()); stream = null; };
  const use = (blob) => { stop(); file = blob; frame.replaceChildren(el("img", { src: URL.createObjectURL(blob), alt: "Your selfie" }), input); main.textContent = "Save Selfie"; };
  const camera = async () => {
    if (stream) {
      const video = frame.querySelector("video"), side = Math.min(video.videoWidth, video.videoHeight), canvas = el("canvas", { width: side, height: side });
      canvas.getContext("2d").drawImage(video, (video.videoWidth - side) / 2, (video.videoHeight - side) / 2, side, side, 0, 0, side, side);
      return use(await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.92)));
    }
    try { stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: 1280, height: 1280 } }); }
    catch { throw new Error("The camera is not available. Tap the frame to choose a photo."); }
    const video = el("video", { autoplay: true, muted: true, playsInline: true }); video.srcObject = stream;
    frame.replaceChildren(video); main.textContent = "Take the photo";
    const watch = setInterval(() => { if (!video.isConnected) { clearInterval(watch); stop(); } }, 500);
  };
  const main = el("button", { class: "pill", onclick: act(async () => {
    if (stream || (!file && !has)) return camera();
    if (file) {
      const body = new FormData(); body.append("field", "faceshot"); body.append("image", file, "selfie.jpg");
      await api("POST", "/user/upload-image", body); clearPictures("/user/image");
    }
    await next("Selfie saved");
  }) }, has ? "Continue" : "Open Camera");
  const tips = [["glasses", "Take off your glasses or hat."], ["person", "Look straight into the camera, with a neutral face."], ["sun", "Stand in good light, with nothing behind you."]];
  return page(head, prev, el("div", {}, el("p", { class: "ask" }, "Take a selfie"), frame, el("p", { style: "text-align:center;margin:-10px 0 14px" }, "Tap the frame to choose a photo. Only use a photo of yourself."),
    el("ul", { class: "tips" }, tips.map(([glyph, text]) => el("li", {}, icon(glyph), text)))), main);
}

async function sizes(info, next, head, prev) {
  const picked = Object.fromEntries(SIZES.map(([k]) => [k, info[`${k}_size`]]));
  let system = info.size_system || "UK";
  const rows = el("div");
  const draw = async () => {
    const options = await api("GET", `/user/size-options?system=${system}&gender=${info.gender || "other"}`);
    rows.replaceChildren(...SIZES.filter(([k]) => options[k]).map(([key, label]) => {
      if (!options[key].includes(picked[key])) picked[key] = null;
      const buttons = options[key].map((size) => el("button", { type: "button", class: "dot", "aria-pressed": String(picked[key] === size), "aria-label": `${label} ${size}`, onclick: () => {
        picked[key] = picked[key] === size ? null : size;
        buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.textContent === picked[key])));
      } }, size));
      return el("div", { class: "sizes" }, el("h3", {}, REQUIRED.includes(key) ? label : `${label} (optional)`), el("div", { class: "row" }, buttons));
    }));
  };
  await draw();
  document.getElementById("screen").addEventListener("drawn", centre, { once: true });
  const choose = el("select", { class: "soft-select", "aria-label": "Size system", onchange: act(async () => { system = choose.value; await draw(); centre(); }) },
    ["UK", "EU", "US"].map((s) => el("option", { value: s, selected: s === system }, `${s} sizes`)));
  const tape = [["chest_cm", "Chest", 50, 200], ["waist_cm", "Waist", 40, 200], ["hip_cm", "Hips", 50, 200], ["inseam_cm", "Inside leg", 40, 120]].map(([name, label, min, max]) =>
    field(label, { name, type: "number", min: String(min), max: String(max), step: "0.5", required: false, value: info[name] ? String(+info[name]) : "" }));
  const measured = tape.some((f) => f.querySelector("input").value);
  const submit = el("button", { class: "pill", onclick: act(async () => {
    if (REQUIRED.some((k) => !picked[k])) throw new Error("Choose your top, bottom and footwear sizes.");
    const inputs = tape.map((f) => f.querySelector("input"));
    if (!inputs.every((i) => i.reportValidity())) return;
    const fields = { size_system: system };
    for (const [k] of SIZES) fields[`${k}_size`] = picked[k];
    for (const i of inputs) fields[i.name] = i.value ? Number(i.value) : null;
    await save(fields); await next("Measurements saved");
  }) }, "Save Measurements");
  return page(head, prev, el("div", {}, el("p", { class: "ask" }, "Select your measurements"), choose, rows,
    el("details", { class: "tape", open: measured }, el("summary", {}, "Add tape measurements in cm"), el("p", {}, "These shape your avatar more precisely than sizes do. All are optional."), el("div", { class: "two" }, tape))), submit);
}

/** Scrolls each row of sizes to the chosen one. */
function centre() {
  document.querySelectorAll(".sizes .row").forEach((row) => { const on = row.querySelector("[aria-pressed=true]"); if (on) row.scrollLeft = on.offsetLeft - row.offsetLeft - row.clientWidth / 2 + 25; });
}

function toggles(options, chosen, kind) {
  return options.map((name) => { const b = el("button", { type: "button", class: kind, "aria-pressed": String(chosen.has(name)), onclick: () => { chosen.has(name) ? chosen.delete(name) : chosen.add(name); b.setAttribute("aria-pressed", String(chosen.has(name))); } }, name.replace(/^.*:/, "")); return b; });
}

function styles(info, next, head, prev) {
  const chosen = new Set(info.style_preferences || []);
  return page(head, prev, el("div", {}, el("p", { class: "ask" }, "Select your preferred style"), el("div", { class: "styles" }, toggles(STYLES, chosen, "style"))),
    el("button", { class: "pill", onclick: act(async () => { if (!chosen.size) throw new Error("Choose at least one style."); await save({ style_preferences: [...chosen] }); await next("Styles saved"); }) }, "Save Styles"));
}

function fits(info, next, head, prev) {
  // The same cut exists for tops and bottoms, so each choice carries its group: "Tops:Slim Fit".
  const chosen = new Set(info.fits || []);
  return page(head, prev, el("div", {}, el("p", { class: "ask" }, "Choose any of your preferred cut options."),
    Object.entries(FITS).map(([group, names]) => el("section", { style: "margin-top:20px" }, el("h2", { style: "font-size:14px;font-weight:600;margin-bottom:10px" }, group), el("div", { class: "chips" }, toggles(names.map((n) => `${group}:${n}`), chosen, "chip"))))),
    el("button", { class: "pill", onclick: act(async () => { if (!chosen.size) throw new Error("Choose at least one cut."); await save({ fits: [...chosen] }); await next("Fits saved"); }) }, "Save Fits"));
}
