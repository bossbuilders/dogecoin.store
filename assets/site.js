// Shared page bits: BossOS status in the footer.
export async function probeBossOS(catalog) {
  const s = document.getElementById("status");
  if (!s || !catalog?.primary?.health) return;
  const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 6000);
  let up = false;
  try { await fetch(catalog.primary.health, { mode: "no-cors", cache: "no-store", signal: ctl.signal }); up = true; } catch (_) { up = false; }
  clearTimeout(t);
  s.textContent = up ? "BossOS is online" : "BossOS is offline. ÐTags keep working.";
}
