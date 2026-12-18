'use strict';

const $ = id => document.getElementById(id);
const icons = {
  external: 'M6 18 18 6M7 6h11v11',
  search: 'M10.5 3a7.5 7.5 0 1 0 0 15 7.5 7.5 0 1 0 0-15M16 16l5 5',
  trophy: 'M6 3h12v6a6 6 0 0 1-12 0zM6 5H2q0 7 5 7M18 5h4q0 7-5 7M12 15v6M8 21h8',
  shirt: 'M8 3q4 6 8 0l6 3-2 5-3-1v11H7V10l-3 1-2-5z',
  reset: 'M3 4v6h6M3 10a9 9 0 1 1 1 7',
  down: 'M6 9l6 6 6-6', left: 'M15 6l-6 6 6 6', right: 'M9 6l6 6-6 6',
  expand: 'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  close: 'M5 5l14 14M5 19 19 5', pointer: 'M4 3l6 18 3-8 8-3z',
  swap: 'M3 7h18l-4-4M21 17H3l4 4',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  asc: 'M12 20V4m-6 6 6-6 6 6', desc: 'M12 4v16m-6-6 6 6 6-6',
};
const icon = name => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + icons[name] + '"/></svg>';
document.querySelectorAll('[data-icon]').forEach(el => el.outerHTML = icon(el.dataset.icon));

const esc = text => String(text).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const normalize = s => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/[’']/g, '').trim();
const multiple = n => n.toFixed(n >= 100 ? 1 : n < 0.1 ? 3 : 2) + '×';
const fmt = n => n.toLocaleString('en-US');
const signed = n => (n > 0 ? '+' : '') + n.toFixed(2);
const dateLabel = (day, full = false) => new Date(day + 'T00:00:00').toLocaleDateString('en-GB', {
  day: full ? 'numeric' : undefined, month: 'short', year: 'numeric'
});
const positions = { DF: 'Defender', MF: 'Midfielder', FW: 'Forward' };
const colors = Object.fromEntries(Object.keys(positions).map(key =>
  [key, getComputedStyle(document.documentElement).getPropertyValue('--' + key.toLowerCase()).trim()]));
const players = snapshot.rows.map(row => {
  const p = Object.fromEntries(snapshot.fields.map((key, i) => [key, row[i]]));
  p.search = normalize(p.player_name + ' ' + p.club);
  return p;
});
const byId = new Map(players.map(p => [p.player_id, p]));
const date = snapshot.months.at(-1);
for (const [id, name] of Object.entries(snapshot.leagues).sort((a, b) => a[1].localeCompare(b[1]))) {
  $('league').add(new Option(name, id));
}

const pageSize = 10;
let page = 0;
let sort = 'times_median';
let ascending = false;
let area = null;
let filtered = [];
let ranked = [];
let percentiles = false;

function applyFilters({query = '', league = ''} = {}) {
  $('query').value = query;
  $('league').value = league;
  $('position').value = '';
  $('under23').checked = false;
  filter();
}

function filter() {
  area = null;
  const league = $('league').value;
  const position = $('position').value;
  const under23 = $('under23').checked;
  const term = normalize($('query').value);
  filtered = players.filter(p =>
    (!league || p.league === league) && (!position || p.group === position) &&
    (!under23 || p.age < 23) && p.search.includes(term));
  update();
}

$('filters').onsubmit = e => e.preventDefault();
$('filters').oninput = filter;
$('reset').onclick = () => {
  sort = 'times_median';
  ascending = false;
  applyFilters();
};

function update() {
  page = 0;
  ranked = area ? filtered.filter(p => inArea(p)) : filtered.slice();
  $('workspace').hidden = !filtered.length;
  $('clearArea').hidden = !area;
  $('hint').hidden = !!area;
  $('message').replaceChildren();
  if (!filtered.length) {
    if (mapPanel.classList.contains('expanded')) $('expand').click();
    $('message').textContent = 'No players match these filters.';
    const action = document.createElement('button');
    const query = $('query').value;
    const term = normalize(query);
    const keepQuery = term && players.some(p => p.search.includes(term));
    action.textContent = keepQuery ? 'Clear filters and keep search' : 'Clear search and filters';
    action.onclick = () => applyFilters(keepQuery ? {query} : {});
    $('message').append(action);
  }
  sortTable();
  drawMap();
}

function sortTable() {
  const direction = ascending ? 1 : -1;
  ranked.sort((a, b) => {
    const order = typeof a[sort] === 'string' ? a[sort].localeCompare(b[sort]) : a[sort] - b[sort];
    return direction * order || b.times_median - a.times_median;
  });
  document.querySelectorAll('[data-sort]').forEach(button => {
    button.querySelector('svg')?.remove();
    button.parentElement.removeAttribute('aria-sort');
    if (sort === button.dataset.sort) {
      button.insertAdjacentHTML('beforeend', icon(ascending ? 'asc' : 'desc'));
      button.parentElement.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
    }
  });
  renderTable();
}

function renderTable() {
  const start = page * pageSize;
  const n = ranked.length;
  const items = ranked.slice(start, start + pageSize);
  $('results').textContent = fmt(n) + (n === 1 ? ' player' : ' players');
  $('download').disabled = !n;
  $('prev').disabled = !page;
  $('next').disabled = start + pageSize >= n;
  $('page').textContent = n ? (page + 1) + ' / ' + fmt(Math.ceil(n / pageSize)) : '0 / 0';
  $('range').textContent = n ? fmt(start + 1) + '–' + fmt(start + items.length) + ' of ' + fmt(n) : 'No players in area';
  if (!n) {
    $('rows').innerHTML = '<tr><td colspan="5"><button class="emptyArea">No players here. Clear selected area</button></td></tr>';
    $('rows').querySelector('button').onclick = () => $('clearArea').click();
    return;
  }
  $('rows').innerHTML = items.map((p, i) => {
    const name = esc(p.player_name);
    return `<tr data-id="${p.player_id}">
      <td>${start + i + 1}</td>
      <td><button class="player"><span>${name}</span><small>${esc(p.club)}</small></button></td>
      <td><span class="pos" title="${positions[p.group]}"><i class="dot ${p.group}"></i>${p.group}</span></td>
      <td>${Math.floor(p.age)}</td>
      <td><strong>${multiple(p.times_median)}</strong></td>
    </tr>`;
  }).join('');
}
document.querySelectorAll('[data-sort]').forEach(button => button.onclick = () => {
  const key = button.dataset.sort;
  ascending = key === sort ? !ascending : key !== 'times_median';
  sort = key;
  page = 0;
  sortTable();
});
$('prev').onclick = () => { page--; renderTable(); };
$('next').onclick = () => { page++; renderTable(); };
$('rows').onclick = e => {
  const row = e.target.closest('tr');
  if (!row?.dataset.id) return;
  openProfile(byId.get(row.dataset.id));
};
$('download').onclick = () => {
  const columns = snapshot.fields.filter(key => key !== 'history');
  const quote = value => {
    const safe = typeof value === 'string' && /^\s*[=+@-]/.test(value) ? "'" + value : String(value);
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  const csv = ['date,' + columns.join(','), ...ranked.map(p => [date, ...columns.map(k => quote(p[k]))].join(','))];
  const link = document.createElement('a');
  link.download = 'recruitment-index-' + date + '.csv';
  link.href = URL.createObjectURL(new Blob(['\ufeff' + csv.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

// Map coordinates stay tied to the full filtered cohort during a rectangular selection.
const map = $('map');
const base = document.createElement('canvas');
let points = [];
let drag = null;
let hovered = null;
let scale;
const xValue = p => percentiles ? p.minutes_for_age_pct : p.minutes_for_age;
const yValue = p => percentiles ? p.goal_difference_for_age_pct : p.goal_difference_for_age;
const inArea = p => !area || (xValue(p) >= area.x0 && xValue(p) <= area.x1 && yValue(p) >= area.y0 && yValue(p) <= area.y1);

function context(canvas, width, height) {
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  return ctx;
}
function line(ctx, x1, y1, x2, y2) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
}
function circle(ctx, x, y, r, color, border, thickness = 1) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  if (border) {
    ctx.strokeStyle = border;
    ctx.lineWidth = thickness;
    ctx.stroke();
  }
}
function drawMap() {
  const w = map.clientWidth, h = map.clientHeight;
  if (!w || !filtered.length) return;
  const small = w < 450;
  const left = small ? 52 : 62, right = w - (small ? 19 : 26), top = 18, bottom = h - 54;
  let maxX = 2, maxY = 1, minY = -1;
  for (const p of filtered) {
    maxX = Math.max(maxX, xValue(p));
    maxY = Math.max(maxY, yValue(p));
    minY = Math.min(minY, yValue(p));
  }
  const dx = percentiles ? 20 : small && maxX > 3 ? 1 : .5;
  const dy = percentiles ? 20 : maxY - minY > 5 ? 1 : .5;
  maxX = percentiles ? 100 : Math.ceil(maxX / dx) * dx;
  maxY = percentiles ? 100 : Math.ceil(maxY / dy) * dy;
  minY = percentiles ? 0 : Math.floor(minY / dy) * dy;
  const x = value => left + value / maxX * (right - left);
  const y = value => bottom - (value - minY) / (maxY - minY) * (bottom - top);
  scale = {
    x, y,
    invertX: px => (px - left) * maxX / (right - left),
    invertY: py => minY + (bottom - py) * (maxY - minY) / (bottom - top)
  };
  context(map, w, h);
  const ctx = context(base, w, h);
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'center';
  ctx.fillStyle = '#5e6a61';
  ctx.font = '12px "DM Sans", sans-serif';
  ctx.strokeStyle = '#dde1d8';
  ctx.setLineDash([3, 4]);
  for (let i = 0; i <= maxX; i += dx) {
    line(ctx, x(i), top, x(i), bottom);
    ctx.fillText(percentiles ? i : i.toFixed(1) + '×', x(i), bottom + 17);
  }
  ctx.textAlign = 'right';
  for (let i = minY; i <= maxY; i += dy) {
    line(ctx, left, y(i), right, y(i));
    ctx.fillText(percentiles ? i : (i > 0 ? '+' : '') + i.toFixed(1), left - 8, y(i));
  }
  ctx.strokeStyle = '#849687';
  ctx.setLineDash([5, 4]);
  line(ctx, left, y(percentiles ? 50 : 0), right, y(percentiles ? 50 : 0));
  line(ctx, x(percentiles ? 50 : 1), top, x(percentiles ? 50 : 1), bottom);
  ctx.setLineDash([]);
  ctx.textAlign = 'center';
  ctx.fillStyle = '#33493e';
  ctx.font = '600 ' + (small ? 11 : 13) + 'px "DM Sans", sans-serif';
  ctx.fillText('Minutes for age' + (percentiles ? ' (percentile)' : ' (× expected)'), (left + right) / 2, h - 10);
  ctx.save();
  ctx.translate(small ? 9 : 13, (top + bottom) / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText('Goal difference for age' + (percentiles ? ' (percentile)' : ' (per 90)'), 0, 0);
  ctx.restore();

  const r = filtered.length > 3000 ? 2 : small ? 3.6 : 4.6;
  points = filtered.map(p => ({p, x: x(xValue(p)), y: y(yValue(p))}));
  for (const pt of points) {
    ctx.globalAlpha = !inArea(pt.p) ? .09 : filtered.length > 3000 ? .35 : .81;
    circle(ctx, pt.x, pt.y, r, colors[pt.p.group], '#fffef8', .8);
  }
  ctx.globalAlpha = 1;
  // Call out the leaders without letting labels collide or obscure dense clusters.
  ctx.font = '600 ' + (small ? 10 : 12) + 'px "DM Sans", sans-serif';
  const labels = [];
  const leaders = points.filter(pt => inArea(pt.p)).sort((a, b) =>
    b.p.times_median - a.p.times_median);
  for (const pt of leaders.slice(0, 5)) {
    if (labels.length >= (small ? 2 : 4) || filtered.length > 3000) break;
    const name = pt.p.player_name;
    const width = ctx.measureText(name).width;
    const px = Math.max(left + 2, Math.min(right - width, pt.x - width / 2));
    const py = pt.y - 15 < 7 ? pt.y + 16 : pt.y - 15;
    if (labels.some(l => Math.abs(l.y - py) < 18 && px < l.end + 5 && px + width > l.x - 5)) continue;
    if (points.some(o => Math.abs(o.y - py) < 9 && o.x >= px && o.x <= px + width && inArea(o.p))) continue;
    labels.push({x: px, end: px + width, y: py});
    ctx.lineWidth = 3;
    ctx.strokeStyle = '#fffef8';
    ctx.strokeText(name, px + width / 2, py);
    ctx.fillStyle = '#203a31';
    ctx.fillText(name, px + width / 2, py);
    circle(ctx, pt.x, pt.y, r + 1, colors[pt.p.group], '#fffef8', 1);
  }
  if (area) showBrush(x(area.x0), y(area.y1), x(area.x1), y(area.y0));
  else $('brush').hidden = true;
  highlight(null, true);
}

function highlight(pt, force = false) {
  if (!force && pt === hovered) return;
  hovered = pt;
  const ctx = map.getContext('2d');
  ctx.clearRect(0, 0, map.clientWidth, map.clientHeight);
  ctx.save();
  ctx.resetTransform();
  ctx.drawImage(base, 0, 0);
  ctx.restore();
  const tip = $('tip');
  tip.hidden = !pt;
  map.style.cursor = pt ? 'pointer' : 'crosshair';
  for (const row of $('rows').rows) row.classList.toggle('active', row.dataset.id === pt?.p.player_id);
  if (!pt) return;
  const {p, x, y} = pt;
  circle(ctx, x, y, 8, '#fffef8', '#143f34', 1.5);
  circle(ctx, x, y, 5, colors[p.group]);
  tip.innerHTML = `<b>${esc(p.player_name)}</b>${esc(p.club)} · ${p.group} · ${Math.floor(p.age)}
    <strong>Index ${multiple(p.times_median)}</strong>
    Minutes ${p.minutes_for_age.toFixed(2)}× · GD ${signed(p.goal_difference_for_age)}
    ${percentiles ? '<br>Percentiles ' + xValue(p).toFixed(1) + ' / ' + yValue(p).toFixed(1) : ''}`;
  tip.style.left = Math.max(0, x + tip.offsetWidth + 16 > map.clientWidth ? x - tip.offsetWidth - 14 : x + 14) + 'px';
  tip.style.top = Math.max(0, Math.min(map.clientHeight - tip.offsetHeight, y - tip.offsetHeight / 2)) + 'px';
}
function nearest(x, y) {
  let best, distance = 13 ** 2;
  for (const pt of points) {
    const d = (pt.x - x) ** 2 + (pt.y - y) ** 2;
    if (d <= distance && inArea(pt.p)) { best = pt; distance = d; }
  }
  return best || null;
}
function showBrush(x1, y1, x2, y2) {
  const brush = $('brush');
  brush.hidden = false;
  Object.assign(brush.style, {
    left: Math.min(x1, x2) + 'px', top: Math.min(y1, y2) + 'px',
    width: Math.abs(x1 - x2) + 'px', height: Math.abs(y1 - y2) + 'px'
  });
}
map.onpointerdown = e => {
  if (e.button !== 0 || !e.isPrimary) return;
  map.setPointerCapture(e.pointerId);
  drag = {x: e.offsetX, y: e.offsetY};
};
map.onpointermove = e => {
  if (drag && (drag.moved || Math.hypot(e.offsetX - drag.x, e.offsetY - drag.y) > 6)) {
    drag.moved = true;
    highlight(null);
    showBrush(drag.x, drag.y, e.offsetX, e.offsetY);
  } else highlight(nearest(e.offsetX, e.offsetY));
};
map.onpointerup = e => {
  if (!drag) return;
  const {x, y, moved} = drag;
  drag = null;
  if (moved) {
    area = {
      x0: scale.invertX(Math.min(x, e.offsetX)), x1: scale.invertX(Math.max(x, e.offsetX)),
      y0: scale.invertY(Math.max(y, e.offsetY)), y1: scale.invertY(Math.min(y, e.offsetY))
    };
    update();
  } else {
    const pt = nearest(e.offsetX, e.offsetY);
    if (pt) openProfile(pt.p);
  }
};
map.onpointercancel = () => { drag = null; drawMap(); };
map.onpointerleave = () => highlight(null);
$('rows').onpointerover = e => {
  const id = e.target.closest('tr')?.dataset.id;
  if (id && e.pointerType !== 'touch') highlight(points.find(pt => pt.p.player_id === id));
};
$('rows').onpointerleave = () => highlight(null);
$('clearArea').onclick = () => { area = null; update(); };
$('scale').onclick = () => {
  percentiles = !percentiles;
  $('scale').setAttribute('aria-pressed', percentiles);
  $('scale').querySelector('span').textContent = percentiles ? 'Show values' : 'Show percentiles';
  area = null;
  update();
};
const mapPanel = map.closest('.panel');
$('expand').onclick = () => {
  const expanded = mapPanel.classList.toggle('expanded');
  document.querySelectorAll('header, .hero, #filters, .rankings, footer').forEach(el => el.inert = expanded);
  $('expand').innerHTML = icon(expanded ? 'close' : 'expand');
  $('expand').title = expanded ? 'Close expanded map' : 'Expand map';
  $('expand').setAttribute('aria-label', $('expand').title);
};
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !document.querySelector('dialog[open]') && mapPanel.classList.contains('expanded')) $('expand').click();
});
new ResizeObserver(drawMap).observe(map);

for (const dialog of document.querySelectorAll('dialog')) {
  dialog.querySelector('.close').onclick = () => dialog.close();
  dialog.onclick = e => {
    if (e.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) dialog.close();
  };
}

function openProfile(p) {
  highlight(null);
  $('details').innerHTML = `
    <h2 id="playerTitle">${esc(p.player_name)}</h2>
    <p>${esc(p.club)} · ${esc(snapshot.leagues[p.league])}<br>
      ${positions[p.group]} · Age ${p.age.toFixed(1)} · ${fmt(p.minutes_last_year)} min in the last year</p>
    <div class="stats">
      <span>Index<b class="big">${multiple(p.times_median)}</b><small>vs. median</small></span>
      <span>Minutes for age<b class="big">${p.minutes_for_age.toFixed(2)}×</b><small>P${p.minutes_for_age_pct.toFixed(1)}</small></span>
      <span>GD for age / 90<b class="big">${signed(p.goal_difference_for_age)}</b><small>P${p.goal_difference_for_age_pct.toFixed(1)}</small></span>
    </div>
    <h3>Index over time</h3>
    <div id="readout"></div>
    <canvas id="chart" tabindex="0" aria-label="Monthly index as a multiple of the median on a logarithmic scale. Use the left and right arrow keys to inspect a month."></canvas>
    <p>The dashed line marks the median for the player’s league and position at each date. Equal vertical steps represent equal ratios on this log scale. Gaps indicate months without a ranking.</p>
    <label for="compare">Compare with
      <input id="compare" type="search" placeholder="Search player or club…" autocomplete="off">
    </label>
    <div id="matches"></div>`;
  const compare = $('compare');
  const matches = $('matches');
  let secondPlayer;
  compare.oninput = () => {
    secondPlayer = null;
    matches.replaceChildren();
    drawHistory();
    const term = normalize(compare.value);
    if (!term) return;
    const candidates = players.filter(other => other !== p && other.search.includes(term));
    candidates.sort((a, b) => a.search.indexOf(term) - b.search.indexOf(term) ||
      a.player_name.length - b.player_name.length || b.times_median - a.times_median);
    if (!candidates.length) matches.textContent = 'No matching players';
    for (const other of candidates.slice(0, 6)) {
      const button = document.createElement('button');
      button.textContent = [other.player_name, other.club, other.group, Math.floor(other.age)].join(' · ');
      button.onclick = () => {
        secondPlayer = other;
        compare.value = other.player_name;
        matches.replaceChildren();
        drawHistory();
        compare.focus({preventScroll: true});
        compare.select();
      };
      matches.append(button);
    }
  };
  compare.onkeydown = e => {
    if (e.key === 'Enter') matches.querySelector('button')?.click();
  };
  $('profile').showModal();
  $('profile').scrollTop = 0;
  const chart = $('chart');
  const last = snapshot.months.length - 1;
  let current = last;
  const chartLeft = 48, chartRight = 33;
  function drawHistory() {
    const w = chart.clientWidth, h = chart.clientHeight;
    const ctx = context(chart, w, h);
    const playersToPlot = [p, secondPlayer].filter(Boolean);
    // The index is a ratio. Keep 1× visible and give both players the same log scale.
    const values = playersToPlot.flatMap(player => player.history).filter(v => v !== null);
    const low = Math.floor(Math.log2(Math.min(.5, ...values)));
    const high = Math.ceil(Math.log2(Math.max(2, ...values)));
    const step = Math.ceil((high - low) / 6);
    const x = i => chartLeft + (w - chartLeft - chartRight) * i / last;
    const y = value => h - 28 - (Math.log2(value) - low) / (high - low) * (h - 45);
    ctx.textBaseline = 'middle';
    ctx.font = '11px "DM Sans", sans-serif';
    ctx.fillStyle = '#54655b';
    ctx.textAlign = 'right';
    for (let power = low; power <= high; power++) {
      if (power % step !== 0) continue;
      const value = 2 ** power;
      ctx.fillText(Number(value.toPrecision(3)) + '×', chartLeft - 6, y(value));
      ctx.strokeStyle = power === 0 ? '#65796b' : '#d8dcd0';
      ctx.setLineDash(power === 0 ? [4, 3] : []);
      line(ctx, x(0), y(value), x(last), y(value));
    }
    ctx.setLineDash([]);
    ctx.strokeStyle = '#d8dcd0';
    ctx.textAlign = 'center';
    for (let i = 0; i <= last; i += w > 400 ? 6 : 12) ctx.fillText(dateLabel(snapshot.months[i]), x(i), h - 9);
    line(ctx, x(current), y(2 ** low), x(current), y(2 ** high));
    $('readout').textContent = dateLabel(snapshot.months[current], true);
    playersToPlot.forEach((player, index) => {
      const color = index ? '#b34524' : '#146451';
      const value = player.history[current];
      const item = document.createElement('span');
      item.style.color = color;
      item.textContent = player.player_name + ' ' + (value == null ? '—' : multiple(value));
      $('readout').append(item);
      ctx.lineWidth = 2;
      ctx.strokeStyle = color;
      player.history.forEach((v, i, series) => {
        if (v === null) return;
        if (series[i-1] != null) line(ctx, x(i-1), y(series[i-1]), x(i), y(v));
        circle(ctx, x(i), y(v), i === current ? 4 : 2, color);
      });
    });
  }
  chart.onpointerdown = chart.onpointermove = e => {
    current = Math.max(0, Math.min(last, Math.round((e.offsetX - chartLeft) / (chart.clientWidth - chartLeft - chartRight) * last)));
    drawHistory();
  };
  chart.onkeydown = e => {
    if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    current = Math.max(0, Math.min(last, current + (e.key === 'ArrowRight' ? 1 : -1)));
    drawHistory();
  };
  const observer = new ResizeObserver(drawHistory);
  observer.observe(chart);
  $('profile').onclose = () => observer.disconnect();
  drawHistory();
}

applyFilters({league: 'ENG-1'});
document.fonts.ready.then(drawMap);
