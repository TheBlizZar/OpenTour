import { amount, api, area, ask, button, choices, day, field, finder, group, h, moment, notice, number, picker, plural, select, several,
  text, toggle, when } from "./ui.js";

export const labels = {
  "server.name": "Server name", "server.contact": "Contact", "server.country": "Country", "server.language": "Language",
  "server.busy_seconds": "One device at a time", "server.maintenance": "Maintenance", "server.maintenance_end": "Expected end",
  "accounts.registration": "New usernames", "accounts.code": "Code", "accounts.limit": "Usernames at most",
  "accounts.blocked_words": "Blocked words in names", "economy.unlimited_rubies": "Unlimited rubies",
  "economy.start_rubies": "Rubies at the start", "economy.unlock_all": "Unlock every driver, kart and glider",
  "economy.unlimited_tickets": "Refill tickets", "economy.tickets": "Refill up to", "economy.login_bonus": "Login bonus",
  "economy.login_rewards": "Rewards", "economy.pipes": "Pipe contents", "ghosts.players": "Players' ghosts",
  "ghosts.pool": "Ghost pool", "ranked.two_laps": "Only count 2-lap races", "news.shop_banners": "Shop banners in the news",
  "publish.daily": "Publish every day", "publish.keep": "Versions kept", "season.name": "Season name", "season.last_day": "Last day",
  "season.decoration": "Decoration", "season.lakitu": "Lakitu's outfit", "gifts.enabled": "Longer Tour Gifts",
  "gifts.max_points": "Grand Stars for the last gift", "gifts.coins": "Coins multiplied by",
  "shop.price": "Ruby prices", "shop.limit": "Purchases a day",
  "challenges.mode": "Challenges", "challenges.every_days": "Change every",
  "challenges.fixed": "Challenge by cup", "matches.mode": "Speed", "matches.engines": "Speeds, one a day", "rally.enabled": "Team Rally",
  "rally.first_day": "First day", "rally.period_days": "One rally every", "rally.matchups": "Teams, in order",
  "ranked.enabled": "Weekly Ranked Cup", "ranked.cup": "Cup",
};

const LOOKS = [["calendar", "By the calendar"], ["none", "None"]];
const DECORATIONS = [...LOOKS, ["NewYear", "New Year"], ["Easter", "Easter"], ["Halloween", "Halloween"], ["Holiday", "Holiday"]];
const LAKITU = [...LOOKS, ["Spring", "Spring"], ["Summer", "Summer"], ["Halloween", "Halloween"], ["Holiday", "Holiday"]];
const LIVE_LOOKS = { NewYearDuration: "New Year decoration", EasterDuration: "Easter decoration", HalloweenDuration: "Halloween decoration",
  HolidayDuration: "Holiday decoration", JugemSpring00: "Spring Lakitu", JugemSummer00: "Summer Lakitu",
  JugemHalloween00: "Halloween Lakitu", JugemHoliday00: "Holiday Lakitu" };

const row = (store, key, control, note, kind = "") => {
  const error = store.errors[key];
  const parts = [control].flat();
  if (error) parts.forEach((el) => (el?.matches?.("input,select,textarea") ? el : el?.querySelector?.("input,select,textarea"))?.setAttribute("aria-invalid", "true"));
  return h("div", { class: `row ${kind}${key in store.draft ? " changed" : ""}`, "data-key": key },
    h("div", { class: "label" }, labels[key], note ? h("small", {}, note) : null),
    h("div", { class: "control" }, parts, error ? h("p", { class: "error", role: "alert" }, error) : null));
};
const setter = (store, key, redraw) => (value) => { store.set(key, value); if (redraw) store.redraw(); };
const onOff = (store, key, redraw, note) => row(store, key, toggle(store.value(key), labels[key], setter(store, key, redraw)), note, "inline");
const count = (store, key, unit, note) => {
  const input = amount(store.value(key), labels[key], setter(store, key), store.state.limits[key]);
  return row(store, key, unit ? h("div", { class: "unit" }, input, h("span", {}, unit)) : input, note);
};
const words = (store, key, note, props) => row(store, key, text(store.value(key), labels[key], setter(store, key), { maxlength: String(store.state.limits[key].high), ...props }), note);
const pick = (store, key, options, redraw, note) => row(store, key, select(store.value(key), labels[key], options, setter(store, key, redraw)), note);
const either = (store, key, options, redraw, note) => row(store, key, choices(store.value(key), labels[key], options, setter(store, key, redraw)), note);
const missing = (store) => store.state.server.names ? null : h("div", { class: "stack group" },
  notice("The names of items and cups are not ready.", "warn"),
  button(store.state.job.running ? "Preparing" : "Prepare names", () => store.run("names"), "primary", { disabled: store.state.job.running }));
const itemNames = (store) => new Map(store.names.items.map(([id, name]) => [id, name]));

const home = async (store) => {
  const { server, published, job, waiting, settings } = store.state;
  const last = published[0], today = last?.today ?? {};
  const gameDay = new Date((server.now - 6 * 3600) * 1000).toISOString().slice(0, 10);
  const failed = !job.running && job.ok === false;
  const cups = new Map(store.names.cups.map((c) => [String(c.id), c.name]));
  const events = new Map(store.names.challenges.map((c) => [c[0], c[1]])), rallies = new Map(store.names.rallies);
  const facts = [];
  const add = (name, value) => value && facts.push(h("dt", {}, name), h("dd", {}, value));
  add("Challenges", today.challenges && Object.entries(today.challenges).map(([cup, id]) => h("div", {}, `${cups.get(cup) ?? cup}, ${events.get(id) ?? id}`)));
  add("Random matches", today.engine && `${today.engine}cc`);
  if (today.rally) add(today.rally.opened > server.now ? "Next Team Rally" : "Team Rally", `${rallies.get(today.rally.id) ?? today.rally.id}, ${day(today.rally.opened)} to ${day(today.rally.closed)}`);
  if (today.ranked) add("Ranked Cup", `${cups.get(String(today.ranked.cup)) ?? today.ranked.cup}, until ${day(today.ranked.closed)}`);
  add("Season look", today.seasonal?.map((name) => LIVE_LOOKS[name] ?? name).join(", "));
  const status = !last ? notice("Nothing published yet", "warn") : last.date < gameDay ? notice(`Last published for ${last.date}`, "warn")
    : waiting.length ? notice(`${plural(waiting.length, "saved change")} not in the game yet`, "warn") : notice("The game is up to date");
  return [
    settings["server.maintenance"] ? h("div", { class: "group" }, notice("Maintenance is on, nobody can play", "bad")) : null,
    h("section", { class: "group" }, h("dl", { class: "figures" },
      [["Players", server.players], ["Online", server.online], ["Banned", server.banned], ["Ghosts", server.ghosts + server.pool]]
        .map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, number(value)))))),
    missing(store),
    group("Game version", null, h("div", { class: "stack" }, status,
      failed ? [notice(job.name === "publish" ? "The last publication failed, the game did not change" : "The last task failed", "bad"), h("pre", { tabindex: "0" }, job.output)] : null,
      h("div", { class: "buttons" }, button(job.running ? "Working" : "Publish", store.publish, "primary", { disabled: job.running })))),
    facts.length ? group("In the game today", null, h("dl", { class: "facts" }, facts)) : null,
    group("Item list", null, h("div", { class: "stack" },
      notice(server.items ? "Ready" : "Missing, so drivers, karts and gliders are not unlocked", server.items ? "" : "warn"),
      button(server.items ? "Update" : "Create", () => store.run("items"), "", { disabled: job.running }))),
    published.length ? group("Last versions", null, h("ul", { class: "list" }, published.slice(0, 5).map((p) =>
      h("li", {}, h("div", { class: "item" }, h("b", {}, p.date), h("span", {}, String(p.revision)), h("span", { class: "muted" }, p.at ? when(p.at) : "")))))) : null,
  ];
};

const season = async (store) => {
  const last = store.value("season.last_day"), gifts = store.value("gifts.enabled");
  const soon = () => { const at = new Date(); at.setUTCDate(at.getUTCDate() + 30); return at.toISOString().slice(0, 10); };
  return [
    group("Season", null, words(store, "season.name"),
      row(store, "season.last_day", [choices(last === null ? "never" : "date", "Season end", [["never", "Never ends"], ["date", "Ends on a date"]],
        (v) => { store.set("season.last_day", v === "never" ? null : store.state.settings["season.last_day"] ?? soon()); store.redraw(); }),
      last === null ? null : h("input", { type: "date", value: last, "aria-label": "Last day", oninput: (e) => store.set("season.last_day", e.target.value || null) }),
      last === null ? null : h("p", { class: "hint" }, "The game no longer starts after this day.")])),
    group("Look", null, pick(store, "season.decoration", DECORATIONS), pick(store, "season.lakitu", LAKITU)),
    group("Tour Gifts", null, onOff(store, "gifts.enabled", true), gifts ? [count(store, "gifts.max_points", null, "In steps of 20"), count(store, "gifts.coins")] : null),
  ];
};

const shop = async (store) => [
  group("Shop", null, count(store, "shop.price", "%", store.value("economy.unlimited_rubies") ? "Rubies are unlimited" : null),
    count(store, "shop.limit", null, "Of each offer, 0 for official"), onOff(store, "news.shop_banners")),
];

const races = async (store) => {
  const { cups, challenges, rallies } = store.names;
  const fixed = store.value("challenges.fixed");
  const events = challenges.map(([id, name, course]) => [id, `${name}, ${course}`]);
  const setCup = (cup, value) => {
    const next = { ...store.value("challenges.fixed") };
    if (value === "") delete next[cup]; else next[cup] = Number(value);
    store.set("challenges.fixed", next);
  };
  const rotation = store.value("matches.mode") === "rotation", rally = store.value("rally.enabled"), ranked = store.value("ranked.enabled");
  return [missing(store),
    group("Cup challenges", null, either(store, "challenges.mode", [["daily", "Rotate"], ["official", "Last official ones"]], true),
      store.value("challenges.mode") === "daily" ? count(store, "challenges.every_days", "days") : null,
      cups.length ? row(store, "challenges.fixed", h("div", { class: "grid" }, cups.map((cup) => h("div", { class: "cup" },
        h("span", {}, cup.name, h("small", {}, cup.courses.join(", "))),
        select(fixed[cup.id] ?? "", cup.name, [["", "Automatic"], ...events], (v) => setCup(cup.id, v))))), null, "tall") : null),
    group("Random matches", null, either(store, "matches.mode", [["rotation", "Choose"], ["official", "Last official rules"]], true),
      rotation ? row(store, "matches.engines", several(store.value("matches.engines"), labels["matches.engines"],
        [["50", "50cc"], ["100", "100cc"], ["150", "150cc"], ["200", "200cc"]], setter(store, "matches.engines"))) : null),
    group("Team Rally", null, onOff(store, "rally.enabled", true), rally ? [
      row(store, "rally.first_day", h("input", { type: "date", value: store.value("rally.first_day") ?? "", "aria-label": labels["rally.first_day"], oninput: (e) => store.set("rally.first_day", e.target.value || null) })),
      count(store, "rally.period_days", "days"),
      rallies.length ? row(store, "rally.matchups", picker(store.value("rally.matchups"), labels["rally.matchups"], rallies, setter(store, "rally.matchups")), "Empty for all", "tall") : null] : null),
    group("Ranked Cup", null, onOff(store, "ranked.enabled", true, "From next Wednesday"),
      ranked && cups.length ? row(store, "ranked.cup", select(store.value("ranked.cup") ?? "", labels["ranked.cup"],
        [["", "A new one every week"], ...cups.filter((c) => c.ranked).map((c) => [c.id, c.name])],
        (v) => store.set("ranked.cup", v === "" ? null : Number(v))), "From next Wednesday") : null,
      onOff(store, "ranked.two_laps")),
    group("Ghosts", null, onOff(store, "ghosts.players", false, number(store.state.server.ghosts)), onOff(store, "ghosts.pool", false, number(store.state.server.pool))),
  ];
};

const TIER = { 1: "Normal", 2: "Super", 3: "High-End" };
const PART = { Driver: "drivers", Machine: "karts", Wing: "gliders", Balloon: "balloons" };
const tierName = (key) => {
  const m = /^ContentRare(\d)_([A-Za-z]+)_/.exec(key);
  return !m ? key : m[2] === "NotParts" ? "Coins and tickets" : `${TIER[m[1]] ?? ""} ${PART[m[2]] ?? m[2]}`.trim();
};
let pipe = null;

const rewards = async (store) => {
  const names = itemNames(store), limits = store.state.limits;
  const free = store.value("economy.unlimited_rubies"), tickets = store.value("economy.unlimited_tickets"), bonus = store.value("economy.login_bonus");
  const gifts = limits["economy.login_rewards"].options.map((id) => [id, names.get(id) ?? String(id)]);
  const setReward = (i, at, value) => { const next = store.value("economy.login_rewards").map((r) => [...r]); next[i][at] = value; store.set("economy.login_rewards", next); };
  const pipes = store.names.pipes.filter((p) => p.tiers.length);
  const chosen = pipes.find((p) => p.key === pipe) ?? null;
  const counts = chosen ? { ...Object.fromEntries(chosen.tiers), ...store.value("economy.pipes")[chosen.key] } : {};
  const total = chosen ? chosen.tiers.reduce((sum, [, n]) => sum + n, 0) : 0;
  const sum = h("p", { class: "muted" });
  const showSum = () => { const now = Object.values(counts).reduce((a, b) => a + (b ?? 0), 0); sum.textContent = `${number(now)} of ${number(total)}`; sum.className = now === total ? "muted" : "hint"; };
  const setTier = (tier, value) => {
    counts[tier] = value;
    const next = { ...store.value("economy.pipes") };
    if (chosen.tiers.every(([key, n]) => counts[key] === n)) delete next[chosen.key]; else next[chosen.key] = { ...counts };
    store.set("economy.pipes", next);
    showSum();
  };
  if (chosen) showSum();
  return [
    group("Rubies", null, onOff(store, "economy.unlimited_rubies", true), free ? null : count(store, "economy.start_rubies", null, "Given once to each player")),
    group("Items", null, onOff(store, "economy.unlock_all", false, store.state.server.items ? "Items already given stay" : "Create the item list in Home first"),
      onOff(store, "economy.unlimited_tickets", true), tickets ? count(store, "economy.tickets", null, "Level, points and item tickets") : null),
    group("Login bonus", null, onOff(store, "economy.login_bonus", true),
      bonus ? row(store, "economy.login_rewards", h("div", { class: "grid" }, store.value("economy.login_rewards").map(([id, n], i) =>
        h("div", { class: "pair" }, h("span", {}, `Day ${i + 1}`), select(id, `Day ${i + 1}, reward`, gifts, (v) => setReward(i, 0, Number(v))),
          amount(n, `Day ${i + 1}, amount`, (v) => setReward(i, 1, v), { low: 1 })))), null, "tall") : null),
    group("Pipes", null, row(store, "economy.pipes", [
      select(chosen?.key ?? "", "Pipe", [["", "Choose a pipe"], ...pipes.map((p) => [p.key, p.key in store.value("economy.pipes") ? `${p.name}, changed` : p.name])], (v) => { pipe = v || null; store.redraw(); }),
      chosen ? h("div", { class: "grid" }, chosen.tiers.map(([tier]) => h("div", { class: "tier" }, h("span", {}, tierName(tier)),
        amount(counts[tier], tierName(tier), (v) => setTier(tier, v), { low: 0 })))) : null,
      chosen ? sum : null,
      chosen && chosen.key in store.value("economy.pipes") ? h("button", { type: "button", class: "link", onclick: () => {
        const next = { ...store.value("economy.pipes") }; delete next[chosen.key]; store.set("economy.pipes", next); store.redraw(); } }, "Official contents") : null], null, "tall")),
  ];
};

const FRESH = { key: "", title: "", text: "", title_fr: "", text_fr: "", title_label: "emergency_opeinfo_title", banner: "common_banner_010",
  category: "Important", picture: "", at_launch: false, opened_at: null, closed_at: null };

const newsForm = (data, entry) => {
  const draft = { ...entry }, errors = {};
  const set = (key) => (value) => { draft[key] = value; errors[key]?.replaceChildren(); };
  const one = (key, label, control) => { errors[key] = h("span", { class: "error", role: "alert" }); return field(label, control, errors[key]); };
  const status = h("p", { class: "error", role: "alert" });
  const go = h("button", { type: "submit", class: "button primary" }, "Save");
  return h("form", { class: "stack", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    go.disabled = true;
    status.textContent = "";
    Object.values(errors).forEach((el) => el.replaceChildren());
    try { await api("news", draft); location.hash = "#news"; } catch (problem) {
      (errors[problem.field] ?? status).textContent = problem.message;
      go.disabled = false;
    }
  } }, h("div", { class: "grid" },
    one("title", "Title", text(draft.title, "Title", set("title"), { maxlength: "80" })),
    one("text", "Text, **bold**", area(draft.text, "Text", set("text"), { rows: 8, maxlength: "4000" })),
    one("title_fr", "French title, optional", text(draft.title_fr, "French title", set("title_fr"), { maxlength: "80" })),
    one("text_fr", "French text, optional", area(draft.text_fr, "French text", set("text_fr"), { rows: 5, maxlength: "4000" })),
    one("title_label", "Heading in the game", select(draft.title_label, "Heading in the game", Object.entries(data.titles), set("title_label"))),
    one("banner", "Banner in the game", select(draft.banner, "Banner in the game", Object.entries(data.banners), set("banner"))),
    one("category", "Category", select(draft.category, "Category", data.categories.map((c) => [c, c === "NewComer" ? "New player" : c]), set("category"))),
    one("picture", "Picture address, optional", text(draft.picture, "Picture address", set("picture"), { inputmode: "url", placeholder: "https://" })),
    one("opened_at", "Start, empty for now", moment(draft.opened_at, "Start", set("opened_at"))),
    one("closed_at", "End, optional", moment(draft.closed_at, "End", set("closed_at"))),
    h("div", { class: "field" }, h("span", {}, "Open when the game starts"), toggle(draft.at_launch, "Open when the game starts", set("at_launch")))),
  status, h("div", { class: "buttons" }, button("Cancel", () => { location.hash = "#news"; }), go));
};

const news = async (store, [open]) => {
  const data = await api("news");
  if (open) {
    const entry = open === "new" ? FRESH : data.news.find((n) => n.key === decodeURIComponent(open));
    return entry ? [group(open === "new" ? "New" : "Edit", null, newsForm(data, entry))] : [notice("Unknown news", "bad")];
  }
  const { feedback } = await api("feedback");
  const states = { live: ["Live", ""], planned: ["Planned", "off"], ended: ["Ended", "off"] };
  return [
    group("News", button("Add", () => { location.hash = "#news/new"; }, "primary"), data.news.length ? h("ul", { class: "list" }, data.news.map((n) =>
      h("li", {}, h("div", { class: "item" }, h("a", { href: `#news/${encodeURIComponent(n.key)}`, class: "link" }, h("b", {}, n.title)),
        h("span", {}, h("span", { class: `state ${states[n.state][1]}` }, states[n.state][0]), " ", h("span", { class: "muted" }, when(Date.parse(n.opened_at) / 1000))),
        h("button", { type: "button", class: "link", "aria-label": `Delete ${n.title}`, onclick: async () => {
          if (await ask(`Delete "${n.title}"?`, null, "Delete", () => api("news/delete", { key: n.key }), "danger")) store.redraw();
        } }, "Delete"))))) : h("p", { class: "muted" }, "No news")),
    group("Feedback from players", feedback.length ? button("Clear", async () => {
      if (await ask("Delete all feedback?", null, "Delete", () => api("feedback/clear", { confirm: true }), "danger")) store.redraw();
    }) : null, feedback.length ? h("ul", { class: "list" }, feedback.map((f) => h("li", {}, h("div", { class: "item" }, h("b", {}, f.text), h("span", {}, f.kind),
      h("span", { class: "muted" }, when(f.at)))))) : h("p", { class: "muted" }, "None")),
  ];
};

const giftForm = (store, send) => {
  const free = store.state.settings["economy.unlimited_rubies"];
  const gift = { kind: "item", id: null, amount: 1 };
  const kinds = { driver: "Driver", kart: "Kart", glider: "Glider", balloon: "Balloon", coins: "", ticket: "Ticket" };
  const items = store.names.items.map(([id, name, kind]) => [id, name, kinds[kind]]);
  const picked = h("p", { class: "muted" }, "Nothing chosen");
  const what = h("div", { class: "grid" });
  const draw = () => {
    if (gift.kind === "item") what.replaceChildren(picked, finder("Item", () => items, ([id, name]) => { gift.id = id; picked.textContent = name; picked.className = ""; }, "Search an item"));
    else if (gift.kind === "pipe") { gift.id ??= store.names.pipes[0].key; what.replaceChildren(select(gift.id, "Pipe", store.names.pipes.map((p) => [p.key, p.name]), (v) => { gift.id = v; })); }
    else what.replaceChildren();
  };
  draw();
  return [h("div", { class: "grid" }, choices("item", "Gift", [["item", "Item"], ["pipe", "Pipe ticket"], ...(free ? [] : [["rubies", "Rubies"]])],
    (kind) => { Object.assign(gift, { kind, id: null }); picked.textContent = "Nothing chosen"; picked.className = "muted"; draw(); }), what,
  field("Amount", amount(1, "Amount", (v) => { gift.amount = v; }, { low: 1 }))), () => send(gift)];
};

const person = async (store, id) => {
  const p = await api(`players/${id}`);
  const act = (name, body = {}) => api(`players/${id}/${name}`, body);
  const redo = (done) => { if (done) store.redraw(); };
  const shown = p.nickname || p.username || p.id;
  const rename = (title, name, value) => { let next = value; return async () => redo(await ask(title, field(title, text(value, title, (v) => { next = v; }, { maxlength: "10" })), "Save", () => act(name, { [name === "rename" ? "nickname" : name]: next }))); };
  const password = async () => { let next = ""; redo(await ask(`Password for ${shown}`, field("New password", text("", "New password", (v) => { next = v; }, { maxlength: "128", minlength: "8" })), "Save", () => act("password", { password: next }))); };
  const erase = (title, warning, name) => async () => { if (await ask(title, h("p", {}, warning), title.split(" ")[0], () => act(name, { confirm: id }), "danger")) location.hash = "#players"; };
  const ban = async () => {
    const order = { days: null, reason: "" };
    redo(await ask(`Ban ${shown}?`, h("div", { class: "grid" }, field("Days, empty for always", amount("", "Days", (v) => { order.days = v; }, { low: 1, high: 3650 })),
      field("Reason, only shown here", text("", "Reason", (v) => { order.reason = v; }, { maxlength: "200" }))), "Ban", () => act("ban", order), "danger"));
  };
  const gift = async () => { const [form, send] = giftForm(store, (g) => act("gift", g)); redo(await ask(`Gift for ${shown}`, form, "Send", send)); };
  const rubies = async () => { let n = p.rubies; redo(await ask("Rubies", field("Rubies", amount(n, "Rubies", (v) => { n = v; }, { low: 0, high: 99999 })), "Save", () => act("rubies", { amount: n }))); };
  const facts = [["Nickname", p.nickname || "None"], ["Username", p.username || "None"], ...(p.has_username ? [["Password", p.has_password ? "Set" : "None, can't sign in on a new phone"]] : []), ["Friend code", p.friend_code.replace(/(\d{4})(?=\d)/g, "$1 ")], ["Player ID", p.id],
    ["Joined", when(p.created)], ["Last seen", p.seen ? when(p.seen) : "Unknown"], ["Rubies", p.rubies === null ? "Unlimited" : number(p.rubies)], ["Gift box", number(p.gift_box)],
    ["Friends", number(p.friends)], ["Miis", number(p.miis)], ["Ghosts", number(p.ghosts)]];
  return [
    h("a", { href: "#players", class: "link" }, "All players"),
    group(shown, null, h("div", { class: "stack" },
      p.ban ? notice(`Banned ${p.ban.until ? `until ${when(p.ban.until)}` : "for always"}${p.ban.reason ? `, ${p.ban.reason}` : ""}`, "bad") : null,
      h("dl", { class: "facts" }, facts.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("div", { class: "buttons" }, button("Send a gift", gift, "primary"),
        p.nickname ? button("Change nickname", rename("Nickname", "rename", p.nickname)) : null,
        p.has_username ? button("Change username", rename("Username", "username", p.username)) : null,
        p.has_username ? button("Set password", password) : null,
        p.rubies === null ? null : button("Set rubies", rubies),
        button("Sign out", async () => redo(await ask(`Sign out ${shown}?`, null, "Sign out", () => act("sign_out")))),
        p.ban ? button("Unban", async () => redo(await ask(`Unban ${shown}?`, null, "Unban", () => act("unban")))) : button("Ban", ban, "danger"),
        button("Reset save", erase("Reset save", "The save is lost, the username stays.", "reset"), "danger"),
        button("Delete player", erase("Delete player", "The save, username and ghosts are lost.", "delete"), "danger")))),
  ];
};

let search = { q: "", banned: false, page: 1 };
const players = async (store, [id]) => {
  if (id) return person(store, id);
  const list = h("div");
  let turn = 0;
  const load = async () => {
    const mine = ++turn;
    const found = await api(`players?${new URLSearchParams({ q: search.q, page: String(search.page), banned: search.banned ? "1" : "0" })}`);
    if (mine !== turn) return;
    search.page = found.page;
    const go = (step) => { search.page += step; load(); };
    list.replaceChildren(found.players.length ? h("ul", { class: "list" }, found.players.map((p) => h("li", {}, h("a", { href: `#players/${p.id}` },
      h("b", {}, p.nickname || p.username || p.id), h("span", {}, p.username ? `@${p.username}` : ""),
      p.banned ? h("span", { class: "state bad" }, "Banned") : h("span", { class: "muted" }, p.seen ? when(p.seen) : ""))))) : h("p", { class: "muted" }, "Nobody"),
    found.pages > 1 ? h("div", { class: "pages" }, button("Previous", () => go(-1), "", { disabled: found.page === 1 }), h("span", {}, `${found.page} / ${found.pages}`),
      button("Next", () => go(1), "", { disabled: found.page === found.pages })) : "");
  };
  let wait;
  const later = () => { clearTimeout(wait); wait = setTimeout(() => load().catch(() => {}), 200); };
  await load();
  return [group("Players", button("Gift for everyone", async () => {
    let sent = 0;
    const [form, send] = giftForm(store, async (g) => { sent = (await api("gift_all", g)).sent; });
    if (await ask("Gift for everyone", form, "Send", send)) list.prepend(notice(`Sent to ${plural(sent, "player")}`));
  }), h("div", { class: "search" }, h("input", { type: "search", value: search.q, placeholder: "Name, friend code or ID", "aria-label": "Search a player",
    oninput: (e) => { Object.assign(search, { q: e.target.value, page: 1 }); later(); } }),
  h("div", { class: "choices" }, h("button", { type: "button", "aria-pressed": String(search.banned), onclick: (e) => {
    Object.assign(search, { banned: !search.banned, page: 1 }); e.currentTarget.setAttribute("aria-pressed", String(search.banned)); later();
  } }, "Banned"))), list)];
};

const server = async (store) => {
  const region = new Intl.DisplayNames(["en"], { type: "region" }), tongue = new Intl.DisplayNames(["en"], { type: "language" });
  const listed = (key, name) => [...new Set([...store.state.limits[key].options, store.state.settings[key]])].map((c) => [c, name.of(c)]).sort((a, b) => a[1].localeCompare(b[1]));
  const mode = store.value("accounts.registration"), closed = store.value("server.maintenance");
  return [
    group("Server", null, words(store, "server.name"),
      row(store, "server.contact", area(store.value("server.contact"), labels["server.contact"], setter(store, "server.contact"), { rows: 3, maxlength: "300" }), "On the support page", "tall"),
      pick(store, "server.country", listed("server.country", region)), pick(store, "server.language", listed("server.language", tongue)),
      count(store, "server.busy_seconds", "seconds", "Wait before another device can sign in")),
    group("Maintenance", null, onOff(store, "server.maintenance", true, "Nobody can play"),
      closed ? row(store, "server.maintenance_end", moment(store.value("server.maintenance_end"), labels["server.maintenance_end"], setter(store, "server.maintenance_end")), "Reopens at this time") : null),
    group("Accounts", null, either(store, "accounts.registration", [["open", "Open"], ["code", "With a code"], ["closed", "Closed"]], true),
      mode === "code" ? words(store, "accounts.code") : null, mode === "closed" ? null : count(store, "accounts.limit", null, "0 for no limit"),
      row(store, "accounts.blocked_words", area(store.value("accounts.blocked_words"), labels["accounts.blocked_words"], setter(store, "accounts.blocked_words"), { rows: 4, maxlength: "4000" }), "One per line", "tall")),
    group("Game versions", null, onOff(store, "publish.daily", false, "At 06:01 UTC, leave off if you use cron"), count(store, "publish.keep")),
  ];
};

export const pages = { home, season, shop, races, rewards, news, players, server };
