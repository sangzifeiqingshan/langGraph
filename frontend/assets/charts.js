/* 手写 SVG 图表（无外部依赖）：折线/柱状/环形 */

const PALETTE = ['#1f6feb', '#00a870', '#fa8c16', '#722ed1', '#13c2c2', '#d54941'];

function esc(s) { return String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

/** 多序列折线图。series: [{ name, points: [{x, y}] }]，x 为索引标签数组 */
export function lineChart(labels, series, { height = 220 } = {}) {
  const W = 640, H = height, PADL = 44, PADB = 26, PADT = 12, PADR = 10;
  const iw = W - PADL - PADR, ih = H - PADT - PADB;
  const all = series.flatMap(s => s.points.map(p => p.y));
  const maxY = Math.max(1, ...all) * 1.15;
  const n = Math.max(labels.length - 1, 1);
  const x = (i) => PADL + (i / n) * iw;
  const y = (v) => PADT + ih - (v / maxY) * ih;

  const parts = [`<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">`];
  for (let g = 0; g <= 4; g++) {
    const gy = PADT + (ih / 4) * g;
    const val = Math.round(maxY - (maxY / 4) * g);
    parts.push(`<line x1="${PADL}" y1="${gy}" x2="${W - PADR}" y2="${gy}" stroke="var(--border)" stroke-width="1"/>`);
    parts.push(`<text x="${PADL - 6}" y="${gy + 4}" text-anchor="end" font-size="10" fill="var(--fg-faint)">${val}</text>`);
  }
  const step = Math.ceil(labels.length / 8);
  labels.forEach((lb, i) => {
    if (i % step === 0 || i === labels.length - 1)
      parts.push(`<text x="${x(i)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="var(--fg-faint)">${esc(lb.slice(5))}</text>`);
  });
  series.forEach((s, si) => {
    const color = PALETTE[si % PALETTE.length];
    const pts = s.points.map((p, i) => `${x(i)},${y(p.y)}`).join(' ');
    parts.push(`<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`);
    s.points.forEach((p, i) => {
      parts.push(`<circle cx="${x(i)}" cy="${y(p.y)}" r="3" fill="${color}"><title>${esc(s.name)} ${esc(labels[i])}: ${p.y}</title></circle>`);
    });
  });
  parts.push('</svg>');
  const wrap = document.createElement('div');
  wrap.innerHTML = parts.join('');
  return wrap;
}

/** 柱状图。entries: [{label, value, color?}] */
export function barChart(entries, { height = 220 } = {}) {
  const W = 640, H = height, PADL = 44, PADB = 30, PADT = 12;
  const iw = W - PADL - 10, ih = H - PADT - PADB;
  const maxY = Math.max(1, ...entries.map(e => e.value)) * 1.15;
  const bw = iw / Math.max(entries.length, 1);
  const parts = [`<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">`];
  entries.forEach((e, i) => {
    const h = (e.value / maxY) * ih;
    const bx = PADL + i * bw + bw * 0.15;
    const color = e.color || PALETTE[i % PALETTE.length];
    parts.push(`<rect x="${bx}" y="${PADT + ih - h}" width="${bw * 0.7}" height="${h}" fill="${color}" rx="4"><title>${esc(e.label)}: ${e.value}</title></rect>`);
    parts.push(`<text x="${bx + bw * 0.35}" y="${PADT + ih - h - 5}" text-anchor="middle" font-size="10" fill="var(--fg)">${e.value}</text>`);
    parts.push(`<text x="${bx + bw * 0.35}" y="${H - 10}" text-anchor="middle" font-size="10" fill="var(--fg-faint)">${esc(e.label.length > 6 ? e.label.slice(0, 6) : e.label)}</text>`);
  });
  parts.push('</svg>');
  const wrap = document.createElement('div');
  wrap.innerHTML = parts.join('');
  return wrap;
}

/** 环形占比图。entries: [{label, value}] */
export function donutChart(entries, { size = 180 } = {}) {
  const total = Math.max(1, entries.reduce((s, e) => s + e.value, 0));
  const R = size / 2 - 14, C = 2 * Math.PI * R;
  let offset = 0;
  const parts = [`<svg viewBox="0 0 ${size} ${size}" style="width:${size}px;height:${size}px">`];
  entries.forEach((e, i) => {
    const frac = e.value / total;
    const len = C * frac;
    parts.push(`<circle cx="${size / 2}" cy="${size / 2}" r="${R}" fill="none"
      stroke="${e.color || PALETTE[i % PALETTE.length]}" stroke-width="16"
      stroke-dasharray="${len} ${C - len}" stroke-dashoffset="${-offset}"
      transform="rotate(-90 ${size / 2} ${size / 2})">
      <title>${esc(e.label)}: ${e.value} (${Math.round(frac * 100)}%)</title></circle>`);
    offset += len;
  });
  parts.push(`<text x="${size / 2}" y="${size / 2 - 2}" text-anchor="middle" font-size="18" font-weight="700" fill="var(--fg)">${total}</text>`);
  parts.push(`<text x="${size / 2}" y="${size / 2 + 16}" text-anchor="middle" font-size="10" fill="var(--fg-faint)">总计</text>`);
  parts.push('</svg>');
  const wrap = document.createElement('div');
  wrap.style.display = 'flex'; wrap.style.alignItems = 'center'; wrap.style.gap = '16px';
  wrap.innerHTML = parts.join('');
  const legend = document.createElement('div');
  legend.style.cssText = 'font-size:12.5px; display:flex; flex-direction:column; gap:6px';
  entries.forEach((e, i) => {
    const color = e.color || PALETTE[i % PALETTE.length];
    legend.append(el2('div', { style: 'display:flex; align-items:center; gap:8px' }, [
      el2('span', { style: `width:10px;height:10px;border-radius:3px;background:${color};display:inline-block` }),
      el2('span', {}, [`${e.label} · ${e.value}`]),
    ]));
  });
  wrap.append(legend);
  return wrap;
}

function el2(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'style') node.style.cssText = v;
    else if (k === 'class') node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c);
  return node;
}
