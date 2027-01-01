// The page and the server speak English; another language is a file of English -> that language.
// Keys may hold {0}, {1}... for the parts that change.
function translator(dict) {
  const exact = new Map(Object.entries(dict).map(([k, v]) => [k.toLowerCase(), v]));
  const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const fill = (template, values) => template.replace(/\{(\d)\}/g, (_, i) => values[i]);
  const patterns = Object.keys(dict).filter((k) => k.includes("{0}") && /[a-z]{3}/i.test(k.replace(/\{\d\}/g, "")))
    .sort((a, b) => b.length - a.length)
    .map((k) => [new RegExp(`^${k.split(/\{\d\}/).map(escape).join("(.+?)")}$`), dict[k]]);

  function t(text) {
    const whole = exact.get(text.toLowerCase());
    if (whole !== undefined) return whole;
    for (const [pattern, value] of patterns) {
      const found = text.match(pattern);
      if (found && !found.slice(1).some((part) => part.includes(". "))) return fill(value, found.slice(1).map(t));
    }
    const sentences = text.split(/(?<=\.) /);
    if (sentences.length > 1) return sentences.map(t).join(" ");
    const list = text.split(/(, | and )/);  // "prune, spray and scout"
    if (list.length > 1 && list.every((p, i) => i % 2 || exact.has(p.toLowerCase()))) {
      return list.map((p, i) => (i % 2 ? (p === ", " ? p : ` ${exact.get("and")} `) : exact.get(p.toLowerCase()))).join("");
    }
    return text;
  }
  t.fill = (key, ...values) => fill(dict[key] ?? key, values.map((v) => t(String(v))));
  return t;
}
if (typeof module !== "undefined") module.exports = { translator };
