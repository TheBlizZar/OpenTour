export const h = (tag, props = {}, ...children) => {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
};

let csrf = null;
let signedOut = () => {};
export const onSignedOut = (fn) => { signedOut = fn; };

export class ApiError extends Error {
  constructor(message, field, status) { super(message); this.field = field; this.status = status; }
}

export const api = async (path, body) => {
  let answer;
  try {
    answer = await fetch(`/panel/api/${path}`, body === undefined ? { cache: "no-store" } : {
      method: "POST", headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": csrf } : {}) },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The server does not answer", null, 0);
  }
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) {
    if (answer.status === 401 && path !== "session") signedOut();
    throw new ApiError(data.error || "Something went wrong", data.field, answer.status);
  }
  if ("csrf" in data) csrf = data.csrf;
  return data;
};

export const when = (seconds) => seconds
  ? new Date(seconds * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
export const day = (seconds) => new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
export const number = (n) => n.toLocaleString("en-GB");
export const plural = (n, one, many = `${one}s`) => `${number(n)} ${n === 1 ? one : many}`;

export const button = (label, onclick, kind = "", props = {}) =>
  h("button", { type: "button", class: `button ${kind}`.trim(), onclick, ...props }, label);

export const toggle = (value, label, change) => {
  const el = h("button", { type: "button", class: "switch", role: "switch", "aria-checked": String(value), "aria-label": label,
    onclick: () => { value = !value; el.setAttribute("aria-checked", String(value)); change(value); } }, h("i"));
  return el;
};

export const text = (value, label, change, props = {}) =>
  h("input", { type: "text", value: String(value ?? ""), "aria-label": label, autocomplete: "off", oninput: (e) => change(e.target.value), ...props });

export const area = (value, label, change, props = {}) => {
  const el = h("textarea", { "aria-label": label, oninput: (e) => change(e.target.value), ...props });
  el.value = value;
  return el;
};

export const amount = (value, label, change, limits = {}, props = {}) =>
  h("input", { type: "number", inputmode: "numeric", value: String(value ?? ""), "aria-label": label,
    min: limits.low === undefined ? undefined : String(limits.low), max: limits.high === undefined ? undefined : String(limits.high),
    step: String(limits.step ?? 1), oninput: (e) => change(e.target.value === "" ? null : Number(e.target.value)), ...props });

export const select = (value, label, options, change, props = {}) => {
  const el = h("select", { "aria-label": label, onchange: (e) => change(e.target.value), ...props },
    options.map(([key, name]) => h("option", { value: String(key) }, name)));
  el.value = String(value);
  return el;
};

export const choices = (value, label, options, change) => {
  const buttons = options.map(([key, name]) => h("button", { type: "button", role: "radio", "aria-checked": String(key === value),
    onclick: () => { buttons.forEach((b, i) => b.setAttribute("aria-checked", String(options[i][0] === key))); change(key); } }, name));
  return h("div", { class: "choices", role: "radiogroup", "aria-label": label }, buttons);
};

export const several = (value, label, options, change) => {
  const chosen = new Set(value);
  return h("div", { class: "choices", role: "group", "aria-label": label }, options.map(([key, name]) => {
    const el = h("button", { type: "button", "aria-pressed": String(chosen.has(key)), onclick: () => {
      chosen.has(key) ? chosen.delete(key) : chosen.add(key);
      el.setAttribute("aria-pressed", String(chosen.has(key)));
      change(options.map(([k]) => k).filter((k) => chosen.has(k)));
    } }, name);
    return el;
  }));
};

const local = (iso) => {
  if (!iso) return "";
  const at = new Date(iso);
  return new Date(at - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
export const moment = (value, label, change, props = {}) =>
  h("input", { type: "datetime-local", value: local(value), "aria-label": label, ...props,
    oninput: (e) => change(e.target.value ? new Date(e.target.value).toISOString().replace(/\.\d+Z$/, "Z") : null) });

export const finder = (label, options, pick, placeholder = "Search") => {
  let shown = [], active = -1;
  const id = `find-${Math.random().toString(36).slice(2)}`;
  const list = h("ul", { id, role: "listbox", hidden: true });
  const close = () => { list.hidden = true; active = -1; input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); };
  const choose = (option) => { input.value = ""; close(); pick(option); };
  const mark = (i) => {
    active = i;
    [...list.children].forEach((li, n) => li.setAttribute("aria-selected", String(n === i)));
    const li = list.children[i];
    if (li) { li.scrollIntoView({ block: "nearest" }); input.setAttribute("aria-activedescendant", li.id); }
  };
  const draw = () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    shown = options().filter(([key, name]) => words.every((w) => `${name} ${key}`.toLowerCase().includes(w))).slice(0, 60);
    list.replaceChildren(...(shown.length ? shown.map((o, i) => h("li", { id: `${id}-${i}`, role: "option", "aria-selected": "false",
      onpointerdown: (e) => { e.preventDefault(); choose(o); } }, o[1], o[2] ? h("span", {}, o[2]) : null)) : [h("li", { class: "none" }, "Nothing found")]));
    list.hidden = false;
    active = -1;
    input.setAttribute("aria-expanded", "true");
  };
  const input = h("input", { type: "search", role: "combobox", "aria-label": label, "aria-expanded": "false", "aria-controls": id,
    "aria-autocomplete": "list", autocomplete: "off", placeholder, oninput: draw, onfocus: draw, onclick: draw, onblur: close,
    onkeydown: (e) => {
      if (e.key === "Escape") close();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) draw();
        if (shown.length) mark((active + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length);
      }
      if (e.key === "Enter" && !list.hidden && shown.length) { e.preventDefault(); choose(shown[Math.max(active, 0)]); }
    } });
  return h("div", { class: "finder" }, input, list);
};

export const picker = (value, label, options, change) => {
  let chosen = [...value];
  const names = new Map(options.map((o) => [o[0], o[1]]));
  const list = h("ul", { class: "picked" });
  const set = (next) => { chosen = next; change([...chosen]); draw(); };
  const draw = () => {
    list.replaceChildren(...chosen.map((key) => h("li", {}, h("span", {}, names.get(key) ?? String(key)),
      h("button", { type: "button", "aria-label": `Remove ${names.get(key) ?? key}`, onclick: () => set(chosen.filter((k) => k !== key)) }, h("i", { class: "cross" })))));
    list.hidden = !chosen.length;
  };
  draw();
  return [list, finder(label, () => options.filter((o) => !chosen.includes(o[0])), (o) => set([...chosen, o[0]]), "Add")];
};

export const group = (title, action, ...rows) => h("section", { class: "group" }, h("header", {}, h("h2", {}, title), action), rows);
export const notice = (message, kind = "") => h("p", { class: `notice ${kind}`.trim(), role: kind === "bad" ? "alert" : "status" }, message);
export const field = (label, control, error) => h("label", { class: "field" }, h("span", {}, label), control, error);

export const ask = (title, content, confirmLabel, run, kind = "primary") => new Promise((resolve) => {
  const error = h("p", { class: "error", role: "alert", hidden: true });
  const go = h("button", { type: "submit", class: `button ${kind}` }, confirmLabel);
  const box = h("dialog", { "aria-label": title, onclose: () => { box.remove(); resolve(box.returnValue === "done"); } },
    h("form", { onsubmit: async (e) => {
      e.preventDefault();
      go.disabled = true;
      error.hidden = true;
      try { await run(); box.close("done"); } catch (problem) { error.textContent = problem.message; error.hidden = false; go.disabled = false; }
    } }, h("h2", {}, title), content, error, h("div", { class: "buttons" }, button("Cancel", () => box.close("")), go)));
  document.body.append(box);
  box.showModal();
});
