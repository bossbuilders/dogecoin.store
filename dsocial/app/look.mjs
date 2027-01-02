// Shared pieces of the ÐSocial screens: icons, the identity pattern, and building elements without innerHTML.
const SVG = 'http://www.w3.org/2000/svg';
const ICON = {
  wallet: 'M4 7.5A1.5 1.5 0 0 1 5.5 6H18v3M4 7.5V18a1.5 1.5 0 0 0 1.5 1.5H20V9H5.5A1.5 1.5 0 0 1 4 7.5zM16 14.2h.01', check: 'M5 12.5l4.5 4.5L19 7.5',
  x: 'M6.5 6.5l11 11M17.5 6.5l-11 11', left: 'M14.5 6l-6 6 6 6', clock: 'M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17zM12 7.5V12l3 2',
  device: 'M8 3h8a1.5 1.5 0 0 1 1.5 1.5v15A1.5 1.5 0 0 1 16 21H8a1.5 1.5 0 0 1-1.5-1.5v-15A1.5 1.5 0 0 1 8 3zM11 18h2', alert: 'M12 4l9 16H3zM12 10v4.500M12 17.300h.01',
  right: 'M9.5 6l6 6-6 6', person: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.500 20c.8-3.700 3.800-5.500 7.500-5.500s6.700 1.800 7.500 5.500',
  link: 'M10 14a4 4 0 0 0 5.700 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1',
};

/** el('p', { class: 'lead' }, 'text', child…). Text is always text, whoever wrote it. */
export function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) { if (v === undefined || v === false) continue; if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v); }
  e.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}
const svg = (tag, props, ...kids) => { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(props)) e.setAttribute(k, v); e.append(...kids); return e; };
export const icon = (name, size = 21, width = 1.7) => svg('svg', { width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': width, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' }, svg('path', { d: ICON[name] }));

/** The gold lines that belong to one identity. Worked out from its ID, which never changes hands the way a name can. */
export function pattern(id) {
  const n = (i) => parseInt(id.slice(3 + i * 2, 5 + i * 2), 16) / 255;
  const lobes = 9 + Math.round(n(0) * 11), m = 5 + Math.round(n(1) * 7), amp = 2.6 + n(2) * 2.2, turn = n(3) * 2 * Math.PI, wob = .6 + n(4) * 1.2, inner = 1 + n(5) * 1.4, skew = n(6) * 2 * Math.PI;
  const ring = (base, a, k, p) => {
    let d = '';
    for (let i = 0; i <= 260; i++) {
      const t = i / 260 * 2 * Math.PI, r = base + a * Math.sin(k * t + p) + wob * Math.cos(m * t + skew);
      d += `${i ? 'L' : 'M'}${(50 + r * Math.cos(t)).toFixed(1)} ${(50 + r * Math.sin(t)).toFixed(1)}`;
    }
    return d + 'Z';
  };
  return [ring(43, amp, lobes, turn), ring(43, amp, lobes, turn + 2.09), ring(43, amp, lobes, turn + 4.19), ring(36.5, inner, lobes * 2, turn)];
}
/** state: '' (gold), 'wait' (runs round), 'dim'. */
export function seal(id, size, state = '') {
  const paths = pattern(id), g = svg('g', { fill: 'none', stroke: 'currentColor', 'stroke-width': '.5' }, ...paths.map((d, i) => svg('path', { d, opacity: [1, .75, .55, .8][i] })));
  const kids = [g];
  if (state === 'wait') kids.push(svg('g', { class: 'run', fill: 'none', stroke: 'currentColor', 'stroke-width': '.9', 'stroke-linecap': 'round' }, ...paths.slice(0, 3).map((d) => svg('path', { d, pathLength: 100, 'stroke-dasharray': '16 84' }))));
  return svg('svg', { viewBox: '0 0 100 100', width: size, height: size, class: `seal ${state}`, 'aria-hidden': 'true' }, ...kids);
}
export const day = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { dateStyle: 'long' });
