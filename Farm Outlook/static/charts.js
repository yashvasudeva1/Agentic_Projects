// Small SVG charts, drawn at the size they are given, so text never stretches.
const NS = "http://www.w3.org/2000/svg";

function s(tag, attrs = {}, text) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function chart(label, height, draw) {
  const box = document.createElement("div");
  box.className = "chart";
  box.style.minHeight = `${height}px`;
  const svg = s("svg", { role: "img", "aria-label": label });
  box.append(svg);
  new ResizeObserver(([entry]) => {
    const { width, height: tall } = entry.contentRect;
    if (!width || !tall) return;
    svg.setAttribute("viewBox", `0 0 ${width} ${tall}`);
    svg.replaceChildren(...draw(width, tall).filter(Boolean));
  }).observe(box);
  return box;
}

const scale = (low, high, from, to) => (v) => from + ((v - low) / (high - low || 1)) * (to - from);
const hit = (x, width, height, tip) => s("rect", { x, y: 0, width, height, class: "hit", "data-tip": tip });
// how many slots to skip so labels do not run into each other
const every = (count, width, room) => Math.max(1, Math.ceil((count * room) / width));

/** One series of upright bars. items: {label, value, text, tip}; limit: {value} */
function barChart(label, items, { color = "var(--rain)", max = 0, limit = null, height = 140 } = {}) {
  return chart(label, height, (w, h) => {
    const top = Math.max(max, limit ? limit.value * 1.15 : 0, ...items.map((i) => i.value || 0), 1e-9);
    const y = scale(0, top, h - 20, 16), slot = w / items.length, bar = Math.min(slot * 0.62, 46);
    const skip = every(items.length, w, 44);
    return [
      s("line", { x1: 0, x2: w, y1: h - 20, y2: h - 20, class: "axis" }),
      ...items.flatMap((item, i) => {
        const mid = slot * (i + 0.5), high = y(item.value || 0);
        return [
          item.value > 0 && s("rect", { x: mid - bar / 2, y: high, width: bar, height: Math.max(h - 20 - high, 2), rx: Math.min(5, bar / 2), fill: color }),
          i % skip === 0 && s("text", { x: mid, y: high - 4, class: "val" }, item.text),
          i % skip === 0 && s("text", { x: mid, y: h - 5, class: "tick" }, item.label),
        ];
      }),
      limit && s("line", { x1: 0, x2: w, y1: y(limit.value), y2: y(limit.value), class: "limit" }),
      ...items.map((item, i) => hit(slot * i, slot, h, item.tip)),
    ];
  });
}

/** A line with a soft fill under it. items: {label, icon, value, text, tip} */
function lineChart(label, items, { color = "var(--warm)", height = 190 } = {}) {
  return chart(label, height, (w, h) => {
    const values = items.map((i) => i.value).filter((v) => v !== null);
    const low = Math.min(...values), high = Math.max(...values);
    const slot = (w - 16) / items.length, x = (i) => 8 + slot * (i + 0.5);  // 8: room for the end labels
    const y = scale(low, Math.max(high, low + 1), h - 48, 20);
    const points = items.map((item, i) => (item.value === null ? null : `${x(i)},${y(item.value)}`)).filter(Boolean);
    const skip = every(items.length, w, 42);
    return [
      s("polygon", { points: `${x(0)},${h - 40} ${points.join(" ")} ${x(items.length - 1)},${h - 40}`, fill: color, opacity: 0.18 }),
      s("polyline", { points: points.join(" "), fill: "none", stroke: color, "stroke-width": 2.5, "stroke-linejoin": "round" }),
      ...items.flatMap((item, i) => (i % skip || item.value === null ? [] : [
        s("circle", { cx: x(i), cy: y(item.value), r: 4, fill: color }),
        s("text", { x: x(i), y: y(item.value) - 9, class: "val" }, item.text),
        s("text", { x: x(i), y: h - 22, class: "emoji" }, item.icon),
        s("text", { x: x(i), y: h - 5, class: "tick" }, item.label),
      ])),
      ...items.map((item, i) => hit(8 + slot * i, slot, h, item.tip)),
    ];
  });
}

/** Each day's coldest-to-warmest bar, over the usual range, with the crop's limits.
 *  items: {label, icon, low, high, usualLow, usualHigh, lowText, highText, tip} */
function rangeChart(label, items, limits, { height = 250 } = {}) {
  return chart(label, height, (w, h) => {
    const temps = items.flatMap((i) => [i.low, i.high, i.usualLow, i.usualHigh]).filter((v) => v !== undefined && v !== null);
    let low = Math.min(...temps), high = Math.max(...temps);
    const lines = limits.filter((l) => l.value >= low - 8 && l.value <= high + 8);  // a far-off limit would flatten the bars
    low = Math.min(low, ...lines.map((l) => l.value));
    high = Math.max(high, ...lines.map((l) => l.value));
    const y = scale(low, high, h - 58, 20), slot = w / items.length, bar = Math.min(slot * 0.34, 18);
    const gradient = s("linearGradient", { id: "warmth", gradientUnits: "userSpaceOnUse", x1: 0, x2: 0, y1: h - 58, y2: 20 });
    gradient.append(s("stop", { offset: 0, "stop-color": "#8fd0ff" }), s("stop", { offset: 1, "stop-color": "#ffc46b" }));
    const skip = every(items.length, w, 40);
    return [
      gradient,
      ...items.flatMap((item, i) => {
        const mid = slot * (i + 0.5), wide = Math.min(slot * 0.7, 46);
        return [
          item.usualHigh !== undefined && s("rect", { x: mid - wide / 2, y: y(item.usualHigh), width: wide, height: Math.max(y(item.usualLow) - y(item.usualHigh), 2), rx: 6, class: "usual" }),
          s("rect", { x: mid - bar / 2, y: y(item.high), width: bar, height: Math.max(y(item.low) - y(item.high), 4), rx: bar / 2, fill: "url(#warmth)" }),
          i % skip === 0 && s("text", { x: mid, y: y(item.high) - 5, class: "val" }, item.highText),
          i % skip === 0 && s("text", { x: mid, y: y(item.low) + 14, class: "val dim" }, item.lowText),
          i % skip === 0 && s("text", { x: mid, y: h - 22, class: "emoji" }, item.icon),
          i % skip === 0 && s("text", { x: mid, y: h - 5, class: "tick" }, item.label),
        ];
      }),
      ...lines.map((l) => s("line", { x1: 0, x2: w, y1: y(l.value), y2: y(l.value), class: "limit" })),
      ...items.map((item, i) => hit(slot * i, slot, h, item.tip)),
    ];
  });
}

// one tooltip for every chart, by mouse or touch
const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
document.body.append(tip);
function showTip(event) {
  const text = event.target.closest?.("[data-tip]")?.dataset.tip;
  tip.hidden = !text;
  if (!text) return;
  tip.textContent = text;
  const room = document.documentElement.clientWidth - tip.offsetWidth - 8;
  tip.style.left = `${Math.max(8, Math.min(event.clientX + 12, room))}px`;
  tip.style.top = `${Math.max(8, event.clientY - tip.offsetHeight - 12)}px`;
}
document.addEventListener("pointermove", showTip);
document.addEventListener("pointerdown", showTip);
document.addEventListener("scroll", () => { tip.hidden = true; }, true);
