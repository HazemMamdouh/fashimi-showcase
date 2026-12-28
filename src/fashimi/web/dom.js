// Small helpers for building the page.

export function load(key) { try { return sessionStorage.getItem("fashimi." + key); } catch { return null; } }
export function save(key, value) { try { value ? sessionStorage.setItem("fashimi." + key, value) : sessionStorage.removeItem("fashimi." + key); } catch { /* private mode */ } }

/** Builds an element. Text is always set as text, so names from the database cannot inject markup. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "style") node.style.cssText = value;
    else if (key in node && typeof value !== "string") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

const PATHS = {
  home: "M4 11 12 4l8 7v9h-5v-6H9v6H4z", left: "M15 5l-7 7 7 7", right: "M9 5l7 7-7 7", check: "M5 13l4 4L19 7", close: "M6 6l12 12M18 6 6 18", plus: "M12 5v14M5 12h14",
  sparkle: "M11 4l1.8 5.2L18 11l-5.2 1.8L11 18l-1.8-5.2L4 11l5.2-1.8zM18.5 16v5M16 18.5h5",
  hanger: "M9.5 7a2.5 2.5 0 1 1 3.4 2.3c-.6.3-.9.7-.9 1.4L3 17.3c-1 .8-.5 1.7.6 1.7h16.8c1.1 0 1.6-.9.6-1.7L12 10.7",
  camera: "M4 8h3.5L9 5.5h6L16.5 8H20v11H4zM12 16.5a3.3 3.3 0 1 0 0-6.6 3.3 3.3 0 0 0 0 6.6", person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8M4.5 20c.7-3.7 3.6-5.5 7.5-5.5s6.8 1.8 7.5 5.5",
  heart: "M12 20s-7.5-4.6-7.5-10A4.2 4.2 0 0 1 12 7.5 4.2 4.2 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z", bin: "M5 7h14M9.5 7V4.5h5V7M7 7l.8 12.5h8.4L17 7M10.5 10.5v5.5M13.5 10.5v5.5", pen: "M4 20l1-4.5L16.5 4 20 7.5 8.5 19z",
  share: "M12 15V4M8 7.5 12 4l4 3.5M5 12v8h14v-8", power: "M12 4v8M7.5 6.8a7 7 0 1 0 9 0", history: "M4.5 12A7.5 7.5 0 1 0 7 6.4L4.5 8.5M4.5 4.5v4h4M12 8v4.5l3 1.8", send: "M4 12 20 4.5 14.5 20l-3-6.5z",
  ruler: "M3.5 15.5l12-12 5 5-12 12zM7 12l2 2M10 9l2 2M13 6l2 2", refresh: "M19.5 12A7.5 7.5 0 1 1 17 6.4l2.5 2.1M19.5 4.5v4h-4", box: "M4 8h16v12H4zM3 4h18v4H3zM10 12h4", search: "M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13M15.5 15.5 20 20", bag: "M5 8h14l1 12H4zM9 8a3 3 0 0 1 6 0",
  gift: "M4 9h16v4H4zM5.5 13v7h13v-7M12 9v11M12 9C9 9 7 8 7.5 6S11 4.5 12 9c1-4.5 4-5 4.5-3S15 9 12 9", sun: "M12 16.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4",
  cloud: "M7 18.5a4 4 0 0 1-.3-8A5.5 5.5 0 0 1 17.3 11a3.8 3.8 0 0 1-.3 7.5z", snow: "M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9", glasses: "M7 16a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M17 16a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M10.5 12c1-.8 2-.8 3 0",
};
export function icon(name, solid = false) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", solid ? "i solid" : "i"); svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", PATHS[name]); svg.append(path);
  return svg;
}
