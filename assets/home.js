// Home: directory of ÐTags with verification status.
import * as V from "./verify.js";
import { $, el, doge, toKoinu, loadCatalog } from "./common.js";
import { probeBossOS } from "./site.js";

let tags = [], checks = new Map();

function card(t) {
  const a = el("a", "tagcard"); a.href = "t.html?tag=" + encodeURIComponent(t.id);
  const c = checks.get(t.id);
  const b = el("div", "badges");
  b.appendChild(el("span", "badge", t.kind.charAt(0).toUpperCase() + t.kind.slice(1)));
  if (c?.ok) b.appendChild(el("span", "badge ok", "✓ Signed split"));
  else if (c && c.versions.some((v) => v.status === "pending")) b.appendChild(el("span", "badge warn", "Waiting for stakeholders"));
  else if (c) b.appendChild(el("span", "badge bad", "Not verified"));
  a.appendChild(b);
  a.appendChild(el("h3", null, t.title));
  a.appendChild(el("div", "by", t.business + (t.category ? " · " + t.category : "")));
  if (t.description) a.appendChild(el("p", "small muted", t.description));
  const v = (t.versions || []).at(-1);
  const row = el("div", "row");
  row.appendChild(el("span", "price", t.price_doge ? doge(toKoinu(t.price_doge)) : "Any amount"));
  row.appendChild(el("span", "small muted", v ? v.allocations.length + (v.allocations.length === 1 ? " stakeholder" : " stakeholders") : "No split yet"));
  a.appendChild(row);
  return a;
}

function render() {
  const q = $("q").value.trim().toLowerCase();
  const list = tags.filter((t) => !q || [t.title, t.business, t.category, t.description].join(" ").toLowerCase().includes(q));
  const dir = $("dir"); dir.textContent = "";
  if (!tags.length) {
    const p = el("div", "empty");
    p.appendChild(el("p", null, "No ÐTags are live yet. Businesses are setting up their first ones now."));
    const a = el("a", "btn", "Create the first ÐTag"); a.href = "create.html"; p.appendChild(a);
    dir.appendChild(p); return;
  }
  if (!list.length) { dir.appendChild(el("p", "muted", "No ÐTags match that search.")); return; }
  list.forEach((t) => dir.appendChild(card(t)));
}

(async () => {
  let cat;
  try { cat = await loadCatalog(); } catch (e) { $("dir").replaceChildren(el("p", "msg err", "The ÐTag list didn't load. Refresh to try again.")); return; }
  tags = cat.tags || [];
  $("q").addEventListener("input", render);
  render();
  await Promise.all(tags.map(async (t) => checks.set(t.id, await V.checkTag(t))));
  render();
  probeBossOS(cat);
})();
