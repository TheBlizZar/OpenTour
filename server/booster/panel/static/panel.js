import { api, button, h, notice, onSignedOut, plural } from "./ui.js";
import { labels, pages } from "./pages.js";

const app = document.getElementById("app");
const TABS = [["home", "Home"], ["season", "Season"], ["shop", "Shop"], ["races", "Races"], ["rewards", "Rewards"], ["news", "News"],
  ["players", "Players"], ["server", "Server"]];
let frame = null, main = null, bar = null, polling = null, drawing = 0;

export const store = {
  state: null, names: null, draft: {}, errors: {}, failure: "",
  value(key) { return key in this.draft ? this.draft[key] : this.state.settings[key]; },
  set(key, value) {
    if (JSON.stringify(value) === JSON.stringify(this.state.settings[key])) delete this.draft[key];
    else this.draft[key] = value;
    delete this.errors[key];
    document.querySelectorAll(`[data-key="${key}"]`).forEach((row) => {
      row.classList.toggle("changed", key in this.draft);
      row.querySelector(".error")?.remove();
      row.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
    });
    drawBar();
  },
  async refresh() { this.state = await api("state"); },
  async loadNames() { this.names = await api("names"); },
  redraw: () => draw(),
  publish,
  run,
};

const reset = () => {
  clearTimeout(polling);
  polling = frame = null;
  Object.assign(store, { state: null, names: null, draft: {}, errors: {}, failure: "" });
};

const signIn = () => {
  reset();
  const error = h("p", { class: "error", role: "alert", hidden: true });
  const password = h("input", { type: "password", name: "password", autocomplete: "current-password", required: true, "aria-label": "Password" });
  const go = h("button", { type: "submit", class: "button primary" }, "Sign in");
  app.replaceChildren(h("main", { class: "sign wrap" }, h("h1", {}, "Panel"), h("form", { onsubmit: async (e) => {
    e.preventDefault();
    go.disabled = true;
    error.hidden = true;
    try {
      await api("session", { password: password.value });
      await open();
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
      password.setAttribute("aria-invalid", "true");
      password.select();
      go.disabled = false;
    }
  } }, h("label", { class: "field" }, h("span", {}, "Password"), password), error, go)));
  password.focus();
};

const tabNow = () => (location.hash.slice(1) || "home").split("/");

const buildFrame = () => {
  const plate = h("span", { class: "plate", "aria-hidden": "true" });
  const links = TABS.map(([key, name]) => h("a", { href: `#${key}` }, name));
  const tabs = h("nav", { class: "tabs", "aria-label": "Sections" }, plate, links);
  const title = h("h1", {});
  const name = h("span", {});
  main = h("main", { class: "wrap" });
  bar = h("div", { class: "save", hidden: true });
  app.replaceChildren(
    h("div", { class: "bar" }, h("div", { class: "wrap" }, h("div", { class: "name" }, h("img", { src: "/panel/icon.svg", alt: "" }), name),
      h("button", { type: "button", class: "link", onclick: async () => { await api("sign_out", {}).catch(() => {}); signIn(); } }, "Sign out"))),
    h("header", { class: "wrap title" }, title), h("div", { class: "wrap" }, h("div", { class: "band" }, tabs)), main, bar);
  const place = (smooth) => {
    const link = links[TABS.findIndex(([key]) => key === tabNow()[0])] ?? links[0];
    plate.style.width = `${link.offsetWidth}px`;
    plate.style.transform = `translateX(${link.offsetLeft}px)`;
    tabs.scrollTo({ left: link.offsetLeft - (tabs.clientWidth - link.offsetWidth) / 2, behavior: smooth ? "smooth" : "auto" });
  };
  new ResizeObserver(() => place(false)).observe(tabs);
  document.fonts?.ready.then(() => place(false));
  frame = { links, title, name, place };
};

const draw = async () => {
  if (!store.state) return;
  if (!frame) buildFrame();
  const [tab, ...rest] = tabNow();
  const index = Math.max(0, TABS.findIndex(([key]) => key === tab));
  frame.links.forEach((link, i) => (i === index ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current")));
  frame.title.textContent = TABS[index][1];
  frame.name.textContent = store.state.settings["server.name"];
  document.title = `${TABS[index][1]} · ${store.state.settings["server.name"]}`;
  frame.place(true);
  const turn = ++drawing;
  try {
    const content = await pages[TABS[index][0]](store, rest);
    if (turn === drawing) main.replaceChildren(...content.flat(Infinity).filter(Boolean));
  } catch (problem) {
    if (turn === drawing && store.state) main.replaceChildren(notice(problem.message, "bad"));
  }
  drawBar();
};

function drawBar() {
  if (!bar || !store.state) return;
  const changed = Object.keys(store.draft), waiting = store.state.waiting, busy = store.state.job.running && store.state.job.name === "publish";
  const publishing = changed.some((key) => store.state.publish.includes(key));
  let line = "", actions = [];
  if (store.failure) line = store.failure;
  if (changed.length) {
    line ||= `${plural(changed.length, "change")} not saved`;
    actions = [button("Discard", () => { store.draft = {}; store.errors = {}; store.failure = ""; draw(); }),
      button("Save", () => save(false), publishing ? "" : "primary"), publishing && !busy ? button("Save and publish", () => save(true), "primary") : null];
  } else if (busy) {
    line = "Publishing";
  } else if (waiting.length && store.state.server.names) {
    line ||= `${plural(waiting.length, "saved change")} not in the game yet`;
    actions = [button("Publish", publish, "primary")];
  }
  bar.hidden = !line;
  bar.replaceChildren(h("div", { class: "wrap" }, h("p", { role: "status", class: store.failure ? "error" : "" }, line), h("div", { class: "buttons" }, actions)));
}

const save = async (andPublish) => {
  store.failure = "";
  try {
    store.state = await api("settings", { changes: store.draft });
    store.draft = {};
    store.errors = {};
    if (andPublish) return publish();
  } catch (problem) {
    if (!store.state) return;
    if (problem.field) store.errors = { [problem.field]: problem.message };
    store.failure = problem.field ? `${labels[problem.field] ?? problem.field}, ${problem.message.charAt(0).toLowerCase()}${problem.message.slice(1)}` : problem.message;
    await draw();
    store.failure = "";
    document.querySelector(".row .error")?.closest(".row").scrollIntoView({ block: "center" });
    return;
  }
  await draw();
};

const follow = () => {
  clearTimeout(polling);
  polling = setTimeout(async () => {
    try {
      const { waiting, ...job } = await api("job");
      store.state.job = job;
      if (job.running) return follow();
      store.state.waiting = waiting;
      await store.refresh();
      if (job.name === "names") await store.loadNames();
      draw();
    } catch (problem) {
      if (store.state && problem.status !== 401) follow();
    }
  }, 1500);
};

async function run(name) {
  try {
    store.state.job = await api(name, {});
    follow();
  } catch (problem) {
    if (!store.state) return;
    store.failure = problem.message;
  }
  await draw();
  store.failure = "";
}

async function publish() { return run("publish"); }

const open = async () => {
  reset();
  await store.refresh();
  await store.loadNames();
  await draw();
  if (store.state.job.running) follow();
};

onSignedOut(signIn);
addEventListener("hashchange", () => { scrollTo(0, 0); draw(); });
addEventListener("beforeunload", (e) => { if (Object.keys(store.draft).length) e.preventDefault(); });
api("session").then((s) => (s.signed_in ? open() : signIn())).catch((problem) => app.replaceChildren(h("main", { class: "sign wrap" }, notice(problem.message, "bad"))));
