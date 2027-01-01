const $ = (id) => document.getElementById(id);
let place = null;
let run = 0;
let t = translator({});
let lang = "en";
let options = { crops: [], calendar: [], stages: [] };
let chosen = null;  // {id} of a listed crop, or {name} of a new one
let last = null;    // the result on screen, drawn again when the language changes
let said = ["", ""];

// every string reaches the page as text, never as HTML
function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false)
    .map((c) => (typeof c === "string" ? t(c) : c)));
  return node;
}

const title = (s) => s.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
// adding 0 turns -0 into 0
const num = (v, unit = "", d = 0) => (v === null || v === undefined ? "–" : `${(Number(v.toFixed(d)) + 0).toFixed(d)}${unit}`);
const date = (iso, options = { day: "numeric", month: "short" }) => new Date(`${iso}T00:00`).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", options);
const listing = (words) => words.map(t).join(", ").replace(/, ([^,]*)$/, ` ${t("and")} $1`);

async function api(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

function status(text, kind = "") {
  said = [text, kind];
  $("status").textContent = text && (kind === "busy" ? `${t(text)}…` : t(text));
  $("status").className = kind;
}

function outdated(yes) {
  yes = yes && $("results").querySelector(".answer") !== null;
  $("results").classList.toggle("stale", yes);
  $("stale").hidden = !yes;
}

function ready(p) {
  place = p;
  $("go").disabled = !p;
  $("hint").textContent = p ? "" : t("Choose a place first.");
}

function choose(p, button) {
  ready(p);
  outdated(true);
  for (const b of $("places").children) b.setAttribute("aria-pressed", b === button);
  $("query").value = p.name;
}

function showPlaces(list) {
  $("places").replaceChildren(...list.map((p) => {
    const button = h("button", { type: "button", "aria-pressed": "false" }, p.name, h("small", {}, p.detail));
    button.onclick = () => choose(p, button);
    return button;
  }));
  if (!list.length) $("places").textContent = t("No match. Try a nearby town, or enter latitude, longitude.");
}

async function search() {
  const q = $("query").value.trim();
  if (q.length < 2) return;
  ready(null);
  $("places").textContent = t("Searching…");
  try {
    const list = await api(`/api/places?q=${encodeURIComponent(q)}`);
    showPlaces(list);
    if (list.length === 1) choose(list[0], $("places").firstChild);
  } catch (error) {
    $("places").textContent = t(error.message);
  }
}

// ---- crop: type, and the list completes it
const cropName = (id) => t(title(id));
const findCrop = (text) => options.crops.find((id) => [title(id), cropName(id)].some((n) => n.toLowerCase() === text.trim().toLowerCase()));

const bold = (label, typed) => {
  const at = label.toLowerCase().indexOf(typed);
  return at < 0 || !typed ? [label] : [label.slice(0, at), h("b", {}, label.slice(at, at + typed.length)), label.slice(at + typed.length)];
};

function matches(typed) {
  const rank = (id) => [cropName(id), title(id)].some((n) => n.toLowerCase().startsWith(typed)) ? 0 : 1;
  return options.crops.filter((id) => [cropName(id), title(id)].some((n) => n.toLowerCase().includes(typed)))
    .sort((a, b) => rank(a) - rank(b) || cropName(a).localeCompare(cropName(b)));
}

function closeList() {
  $("crop-list").hidden = true;
  $("crop").setAttribute("aria-expanded", "false");
  $("crop").removeAttribute("aria-activedescendant");
}

function highlight(index) {
  const items = [...$("crop-list").children];
  if (!items.length) return;
  const at = (index + items.length) % items.length;
  items.forEach((item, i) => item.setAttribute("aria-selected", i === at));
  $("crop").setAttribute("aria-activedescendant", items[at].id);
  items[at].scrollIntoView({ block: "nearest" });
}

function pick(choice) {
  chosen = choice;
  if (choice) $("crop").value = choice.id ? cropName(choice.id) : choice.name;
  $("new-crop").hidden = !choice?.name;
  placeStage();
  outdated(true);
}

function suggest(typed) {
  const raw = $("crop").value.slice(0, typed.length).trim();
  const items = matches(typed).map((id) => {
    // a Hindi list still matches English typing: show the English word that matched
    const label = cropName(id), english = title(id);
    const text = label.toLowerCase().includes(typed) ? bold(label, typed) : [label, " (", ...bold(english, typed), ")"];
    return [{ id }, text];
  });
  if (raw && !findCrop(raw)) items.push([{ name: raw }, [t.fill("Add “{0}” as a new crop", raw)]]);
  $("crop-list").replaceChildren(...items.map(([choice, text], i) => {
    const item = h("li", { role: "option", id: `crop-${i}`, "aria-selected": i === 0 });
    item.append(...text);  // already in the right language
    item.onmousedown = (e) => { e.preventDefault(); pick(choice); closeList(); };
    return item;
  }));
  $("crop-list").hidden = !items.length;
  $("crop").setAttribute("aria-expanded", String(items.length > 0));
  return items;
}

function typeCrop(event) {
  const input = $("crop"), typed = input.value.toLowerCase();
  const items = suggest(typed.trim());
  const first = options.crops.length && typed && matches(typed)[0];
  // fill in the rest as they type, selected, so the next letter replaces it
  if (event.inputType?.startsWith("insert") && !event.isComposing && first && cropName(first).toLowerCase().startsWith(typed)) {
    input.value = cropName(first);
    input.setSelectionRange(typed.length, input.value.length);
  }
  const id = findCrop(input.value);
  chosen = id ? { id } : items.length === 1 && items[0][0].name ? items[0][0] : null;
  $("new-crop").hidden = !chosen?.name;
  placeStage();
}

$("crop").oninput = typeCrop;
$("crop").onfocus = () => { $("crop").select(); suggest(""); };
$("crop").onblur = closeList;
$("crop").onkeydown = (e) => {
  const items = [...$("crop-list").children];
  const at = items.findIndex((item) => item.getAttribute("aria-selected") === "true");
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if ($("crop-list").hidden) suggest("");
    else highlight(at + (e.key === "ArrowDown" ? 1 : -1));
  } else if (e.key === "Enter" && !$("crop-list").hidden && at >= 0) {
    e.preventDefault();
    items[at].onmousedown(e);
  } else if (e.key === "Escape") closeList();
};

// ---- growth stage: always in front; a month guess exists only for crops with a calendar
const pickedStage = () => document.querySelector("[name=stage]:checked")?.value || "";

function placeStage() {
  const guess = document.querySelector("[name=stage][value='']");
  if (guess) guess.parentElement.hidden = Boolean(chosen && !options.calendar.includes(chosen.id));
}

function showStages() {
  const selected = pickedStage();
  $("stage").replaceChildren(...["", ...options.stages].map((stage) => {
    const input = h("input", { type: "radio", name: "stage", value: stage });
    input.checked = stage === selected;
    return h("label", {}, input, h("span", {}, stage ? title(stage) : "Guess by month"));
  }));
  placeStage();
}

// ---- language
async function setLanguage(next) {
  const dict = next === "en" ? {} : await api(`/${next}.json`);
  const id = chosen?.id;
  lang = next;
  t = translator(dict);
  localStorage.setItem("lang", next);
  document.documentElement.lang = next;
  document.querySelector(`[name=lang][value=${next}]`).checked = true;
  for (const node of document.querySelectorAll("[data-t]")) node.textContent = t(node.dataset.t);
  for (const node of document.querySelectorAll("[data-tp]")) node.placeholder = t(node.dataset.tp);
  if (id) $("crop").value = cropName(id);
  ready(place);
  showStages();
  status(...said);
  if (last) { render(last); $("picker-title").textContent = pickerTitle(last); }
}

$("lang").onchange = (e) => setLanguage(e.target.value).catch((error) => status(error.message, "error"));
$("search").onclick = search;
$("form").addEventListener("change", () => outdated(true));
$("query").oninput = () => ready(null);
$("query").onkeydown = (e) => { if (e.key === "Enter" && !place) { e.preventDefault(); search(); } };

async function cropId() {
  if (chosen?.id) return chosen.id;
  if (!chosen) throw new Error("Choose a crop.");
  if (!/^[A-Za-z][A-Za-z ]{1,39}$/.test(chosen.name)) throw new Error("Use English letters and spaces for a new crop name.");
  const { id } = await api("/api/crops", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: chosen.name, heat_c: Number($("crop_heat").value),
      frost_c: Number($("crop_frost").value), humid_pct: Number($("crop_humid").value) }) });
  options = await api("/api/options");
  pick({ id });
  return id;
}

$("form").onsubmit = async (event) => {
  event.preventDefault();
  if (!place) return;
  const mine = ++run;
  outdated(false);
  try {
    const body = { name: place.name, lat: place.lat, lon: place.lon, crop: await cropId(), stage: pickedStage() || null,
      protected: Boolean(document.querySelector("[name=protected]:checked").value), open_issue: $("open_issue").checked,
      rain_24h: $("rain_24h").value === "" ? null : Number($("rain_24h").value),
      height_m: $("height_m").value === "" ? null : Number($("height_m").value) };
    for (const id of ["last_irrigation", "last_spray", "lockout_end"]) body[id] = $(id).value || null;
    if (!body.stage && !options.calendar.includes(body.crop)) throw new Error("Pick the growth stage.");
    last = null;
    $("results").replaceChildren();
    document.body.classList.remove("has-results");
    status("Starting", "busy");
    $("status").scrollIntoView({ block: "nearest" });
    const { id } = await api("/api/analyses", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let shown = "";
    while (mine === run) {
      const job = await api(`/api/analyses/${id}`);
      if (mine !== run) return;
      if (job.status === "error") throw new Error(job.error);
      status(job.status === "done" ? "" : job.progress, "busy");
      const snapshot = JSON.stringify(job.result);
      if (job.result && snapshot !== shown) {
        const first = !shown;
        shown = snapshot;
        render(job.result);
        if (first) showResults(job.result);
      }
      if (job.status === "done") return;
      await new Promise((r) => setTimeout(r, 1500));
    }
  } catch (error) {
    if (mine !== run) return;
    status(error.message, "error");
    $("status").scrollIntoView({ block: "nearest" });
  }
};

const pickerTitle = (r) => t.fill("{0} at {1}. Change", title(r.crop), r.location.name);

function openPicker(open) {
  $("picker").hidden = !open;
  $("change").setAttribute("aria-expanded", String(open));
}
$("change").onclick = () => openPicker($("picker").hidden);

function showResults(r) {
  openPicker(false);
  $("change").disabled = false;
  $("picker-title").removeAttribute("data-t");
  $("picker-title").textContent = pickerTitle(r);
  window.scrollTo(0, 0);
}

const panel = (size, heading, ...children) => h("section", { class: `card ${size}` }, heading && h("h2", {}, heading), children);
const table = (headings, rows) => h("div", { class: "scroll" }, h("table", {},
  h("thead", {}, h("tr", {}, headings.map((x) => h("th", {}, x)))),
  h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
// a horizontal bar against its scale, with a tick where the limit is
const meter = (name, value, share, note, { mark = null, color = "var(--rain)" } = {}) => h("div", { class: "meter" },
  h("div", {}, h("span", {}, name), h("b", {}, value)),
  h("div", { class: "track" }, h("i", { style: `width:${Math.min(Math.max(share || 0, 0), 1) * 100}%;background:${color}` }),
    mark === null ? null : h("em", { style: `left:${Math.min(mark, 1) * 100}%` })),
  h("small", {}, note));

// WMO weather codes (the server converts OpenWeather's)
function weather(code, night = false) {
  if (code === null || code === undefined) return ["", ""];
  if (code >= 95) return ["\u26C8\uFE0F", "Thunderstorm"];
  if (code >= 85 || (code >= 71 && code <= 77)) return ["\uD83C\uDF28\uFE0F", "Snow"];
  if (code >= 80 || (code >= 61 && code <= 67)) return ["\uD83C\uDF27\uFE0F", "Rain"];
  if (code >= 51) return ["\uD83C\uDF26\uFE0F", "Drizzle"];
  if (code >= 45) return ["\uD83C\uDF2B\uFE0F", "Fog"];
  if (code === 3) return ["\u2601\uFE0F", "Overcast"];
  if (code === 2) return [night ? "\u2601\uFE0F" : "\u26C5", "Partly cloudy"];
  return [night ? "\uD83C\uDF19" : "\u2600\uFE0F", code ? "Mostly clear" : "Clear"];
}
const isNight = (hour) => hour < 6 || hour >= 19;
const icon = (code, night) => h("span", { class: "icon", role: "img", "aria-label": t(weather(code, night)[1]) }, weather(code, night)[0]);

function hero(r) {
  const now = r.now, today = r.days[0];
  if (!now) return null;
  const night = isNight(now.hour);
  document.body.dataset.sky = night ? "night" : now.code >= 51 ? "rain" : now.code >= 2 ? "cloud" : "clear";
  return panel("hero", null,
    h("p", { class: "where" }, r.location.name),
    h("div", { class: "now" }, icon(now.code, night), h("span", { class: "temp" }, num(now.temp, "°"))),
    h("p", {}, weather(now.code, night)[1]),
    today && h("p", {}, t.fill("High {0}, low {1}, feels like {2}", num(today.tmax, "°"), num(today.tmin, "°"), num(now.feels, "°"))),
    h("p", { class: "muted" }, t.fill("OpenWeather, {0} local time", r.made)));
}

function nowPanel(r) {
  const now = r.now, today = r.days[0];
  if (!now || !today) return null;
  return panel("meters", "Right now",
    meter("Humidity", num(now.rh, "%"), now.rh / 100, t.fill("disease watch from {0}%", r.limits.humid_pct), { mark: r.limits.humid_pct / 100, color: "var(--damp)" }),
    meter("Wind", num(now.wind, " km/h"), now.wind / 40, "spray only below 20 km/h", { mark: 0.5, color: "var(--breeze)" }),
    r.rain_24h === null ? null : meter("Rain in the last 24 hours", num(r.rain_24h, " mm", 1), r.rain_24h / 40, "As you entered it", { mark: 0.5 }),
    meter("Rain still to come today", num(today.rain, " mm", 1), today.rain / 40, "20 mm or more is heavy", { mark: 0.5 }));
}

function headline(r) {
  const act = r.today.activities;
  const due = act.filter((a) => a.score >= 1.5).map((a) => a.name);
  if (r.today.warnings.length) return [t("Act on the warning below."), due.length ? ` ${t.fill("Also today: {0}.", listing(due))}` : ""].join("");
  if (due.length) return t.fill("Today: {0}.", listing(due));
  if (act.length) return t.fill("Nothing urgent. This week: {0}.", listing(act.map((a) => a.name)));
  const urgent = r.plan.find((p) => p.severity === "critical" || p.severity === "serious");
  if (urgent) return `${t(urgent.title)}.`;
  if (r.today.pending) return "Reading the weather history…";
  return r.today.note ? "Nothing urgent in the weather." : "Nothing needs doing today.";
}

function answer(r) {
  const d = r.today;
  const nearHarvest = ["RIPENING", "HARVESTING"].includes(r.stage);
  return panel("answer", null,
    h("h2", { class: "headline" }, headline(r)),
    h("p", { class: "muted" }, [t.fill("{0}, {1} stage.", title(r.crop), title(r.stage)), r.stage_estimated ? ` ${t("Guessed from the month: set the real stage if it differs.")}` : ""].join("")),
    d.warnings.map((w) => h("p", { class: "alert" }, "▲ ", w)),
    d.pending && h("p", { class: "muted" }, "Ranking today's jobs once past weather has loaded."),
    d.activities.map((a) => meter(title(a.name), title(a.urgency), a.score / 3,
      [a.confidence < 0.6 && "low confidence, check it", a.name === "spray" && nearHarvest && "check the pre-harvest interval"].filter(Boolean).map(t).join(", "),
      { color: a.score >= 1.5 ? "var(--serious)" : "var(--good)" })),
    d.note && h("p", { class: "muted" }, d.note),
    h("details", { class: "why" }, h("summary", {}, "Why: the facts used"), h("ul", {}, d.facts.map((f) => h("li", {}, f)))),
    h("p", { class: "muted" }, "Weather is modelled and outdoor. The crop limits are not yet tested on your farm, so you decide."));
}

const TAGS = { critical: "▲ Urgent", serious: "▲ Important", warning: "● Watch", good: "✓ Good to go" };
const dayName = (d, i) => (i ? date(d.date, { weekday: "short", day: "numeric" }) : t("Today"));

// decisions against days: a filled square is a day to act on
function planPanel(r) {
  if (!r.plan.length) return panel("half", "Decisions ahead", h("p", {}, "The weather calls for no action in this period."));
  const dated = r.plan.filter((p) => p.dates.length && !p.title.startsWith("Plan"));
  const grid = h("div", { class: "timeline", style: `--days:${r.days.length}` },
    h("span", {}), r.days.map((d, i) => h("span", { class: "head" }, i ? date(d.date, { day: "numeric" }) : "Today")),
    dated.map((p) => [h("span", { class: "name" }, p.title), r.days.map((d) => (p.dates.includes(d.date)
      ? h("i", { class: p.severity, "data-tip": `${date(d.date)}: ${t(p.title)}` }) : h("i", {})))]));
  return panel("half", "Decisions ahead", dated.length ? grid : null, h("ul", { class: "todo" }, r.plan.map((p) =>
    h("li", { class: p.severity }, h("span", { class: "tag" }, TAGS[p.severity]), h("b", {}, p.title), h("p", { class: "muted" }, p.detail)))));
}

function hoursPanel(r) {
  if (!r.hours.length) return null;
  const items = r.hours.map((x, i) => {
    const label = i ? `${String(x.hour).padStart(2, "0")}:00` : t("Now");
    return { label, icon: weather(x.code, isNight(x.hour))[0], value: x.temp, text: num(x.temp, "°"), rain: x.rain || 0,
      tip: `${label}: ${num(x.temp, "°C")}, ${num(x.rain, " mm", 1)}, ${num(x.wind, " km/h")}, ${num(x.rh, "%")}` };
  });
  const wet = items.some((x) => x.rain >= 0.1);
  return panel("half", "Next 24 hours", lineChart(t("Next 24 hours"), items),
    wet ? [h("h3", {}, "Rain mm"), barChart(t("Rain mm"), items.map((x) => ({ label: x.label, value: x.rain, text: x.rain >= 0.1 ? num(x.rain, "", 1) : "", tip: x.tip })), { height: 110 })]
      : h("p", { class: "muted" }, "No rain expected in these hours."));
}

const dayTip = (d, i) => `${dayName(d, i)}: ${num(d.tmin, "°", 1)} – ${num(d.tmax, "°C", 1)}` +
  (d.normal ? ` (${t("Usual")} ${num(d.normal.tmin, "°")} – ${num(d.normal.tmax, "°")})` : "") +
  `, ${num(d.rain, " mm", 1)}, ${num(d.wind, " km/h")}, ${num(d.rh, "%")}`;

function temperaturePanel(r) {
  const items = r.days.map((d, i) => ({ label: dayName(d, i), icon: weather(d.code)[0], low: d.tmin, high: d.tmax,
    usualLow: d.normal?.tmin, usualHigh: d.normal?.tmax, lowText: num(d.tmin, "°"), highText: num(d.tmax, "°"), tip: dayTip(d, i) }));
  const heading = t.fill("{0}-day forecast", r.days.length);
  return panel("half", heading,
    rangeChart(heading, items, [{ value: r.limits.heat_c }, { value: r.limits.frost_c }]),
    h("p", { class: "key" }, h("i", { class: "k-range" }), "This forecast", h("i", { class: "k-usual" }), "Usual for the date",
      limitKey(t.fill("Heat limit {0}", num(r.limits.heat_c, "°"))), limitKey(t.fill("Frost limit {0}", num(r.limits.frost_c, "°")))),
    h("p", { class: "muted" }, "Today counts only the hours still to come."));
}

// names the dashed line; written outside the chart so it never sits on a value
const limitKey = (label) => h("span", { class: "limit-key" }, h("i", {}), label);

function conditionsPanel(r) {
  const of = (key, d = 0) => r.days.map((day, i) => ({ label: dayName(day, i), value: day[key], text: num(day[key], "", d), tip: dayTip(day, i) }));
  return panel("half", "Rain, wind and humidity",
    h("h3", {}, "Rain mm", r.days.some((d) => d.rain >= 0.1) && limitKey(t.fill("Heavy {0}", "20 mm"))), r.days.some((d) => d.rain >= 0.1)
      ? barChart(t("Rain mm"), of("rain", 1), { limit: { value: 20 }, height: 100 })
      : h("p", { class: "muted" }, "No rain expected on these days."),
    h("h3", {}, "Wind km/h", limitKey(t.fill("Spray limit {0}", "20"))), barChart(t("Wind km/h"), of("wind"), { color: "var(--breeze)", limit: { value: 20 }, height: 100 }),
    h("h3", {}, "Humidity %", limitKey(t.fill("Disease watch {0}", `${r.limits.humid_pct}%`))),
    barChart(t("Humidity %"), of("rh"), { color: "var(--damp)", max: 100, limit: { value: r.limits.humid_pct }, height: 100 }));
}

function monthPanel(m) {
  if (!m) return null;
  return panel("wide", "Next 30 days, usually",
    h("p", { class: "muted" }, t.fill("This is not a forecast. It is what {0} to {1} brought in the last {2} years.", date(m.start), date(m.end), m.years)),
    h("div", { class: "row" },
      meter("Temperature", `${num(m.tmin, "°")} – ${num(m.tmax, "°C")}`, m.tmax / 45, "average daily coldest and warmest", { color: "var(--warm)" }),
      meter("Rain", num(m.rain, " mm"), m.rain / Math.max(m.rain_high, 1), t.fill("most years {0} to {1}", num(m.rain_low), num(m.rain_high, " mm"))),
      meter("Frost risk", num(m.frost_chance * 100, "%"), m.frost_chance, t.fill("of years had a frost night, {0} nights on average", num(m.frost_nights, "", 1)), { color: "var(--cool)" }),
      meter("Hot days", num(m.heat_days, "", 1), m.heat_days / 30, "at or above the crop's heat limit", { color: "var(--serious)" }),
      meter("Very wet day", num(m.heavy_rain_chance * 100, "%"), m.heavy_rain_chance, "of years had 50 mm or more in one day")));
}

function historyPanel(hist) {
  const heading = "Past weather";
  if (!hist) return panel("wide", heading, h("p", {}, "Fetching history. A new place can take a few minutes."));
  if (!hist.decades.length) return panel("wide", heading, h("p", {}, hist.note));
  const bars = (key, name, color, d = 0) => h("div", {}, h("h3", {}, name),
    barChart(t(name), hist.decades.map((x) => ({ label: `${x.decade}s`, value: x[key], text: num(x[key], "", d), tip: `${x.decade}s: ${num(x[key], "", d)} (${t.fill("{0} years", x.years)})` })), { color, height: 130 }));
  return panel("wide", heading,
    h("p", { class: "muted" }, `${date(hist.from, { year: "numeric", month: "short" })} – ${date(hist.to, { year: "numeric", month: "short" })}. `, hist.note),
    h("div", { class: "row" }, bars("mean", "Mean °C", "var(--warm)", 1), bars("rain", "Rain mm", "var(--rain)"),
      bars("frost", "Frost days", "var(--cool)"), bars("heat", "Hot days", "var(--serious)"), bars("chill", "Chill hours", "var(--breeze)")));
}

const numbersPanel = (r) => panel("wide", null, h("details", { class: "numbers" }, h("summary", {}, "All numbers"),
  table(["Date", "Max °C", "Usual", "Min °C", "Usual", "Rain mm", "Wind km/h", "Humidity %"],
    r.days.map((d) => [date(d.date), num(d.tmax, "", 1), num(d.normal?.tmax, "", 1), num(d.tmin, "", 1), num(d.normal?.tmin, "", 1), num(d.rain, "", 1), num(d.wind), num(d.rh)]))));

function render(r) {
  last = r;
  const open = [".why", ".numbers"].filter((c) => $("results").querySelector(c)?.open);
  document.body.classList.add("has-results");
  $("results").replaceChildren(...[hero(r), answer(r), nowPanel(r), planPanel(r), hoursPanel(r), temperaturePanel(r),
    conditionsPanel(r), historyPanel(r.history), monthPanel(r.month), numbersPanel(r)].filter(Boolean));
  for (const c of open) $("results").querySelector(c).open = true;
}

api("/api/options").then(async (o) => {
  options = o;
  await setLanguage(localStorage.getItem("lang") === "hi" ? "hi" : "en");
}).catch((error) => status(error.message, "error"));
