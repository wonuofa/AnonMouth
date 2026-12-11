/* 自动对口型 · 粘土版前端
   所有重活（解析 / 时间轴 / 渲染 / 编码）都在 Python 里，这里只做界面与调度。 */
'use strict';

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

const S = {
  schema: [], spec: {}, adv: {}, meta: null,
  t: 0, duration: 0, fps: 30, playing: false, loop: false,
  frameBusy: false, frameW: 900, lastFrameT: -1,
  dirtyTimer: null, overrides: [],
};

async function api(fn, args = {}) {
  const r = await fetch('/api/call', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ fn, args }),
  });
  return r.json();
}

function log(line) {
  const last = $('#log-last');
  if (last) last.textContent = line;
  const box = $('#log');
  box.textContent += (box.textContent ? '\n' : '') + line;
  const lines = box.textContent.split('\n');
  if (lines.length > 400) box.textContent = lines.slice(-400).join('\n');
  box.scrollTop = box.scrollHeight;
}

function setStatus(text, kind = '') {
  const p = $('#status');
  p.textContent = text;
  p.className = 'status-pill' + (kind ? ' ' + kind : '');
}

/* ---------------- 素材 ---------------- */

const ASSETS = [
  ['character', '立绘'],
  ['mouth', '口型素材'],
  ['midi', '乐谱/工程'],
  ['audio', '音频'],
  ['subtitle', '字幕'],
];

function shortPath(p) {
  if (!p) return '';
  const parts = String(p).split(/[\\/]/);
  return parts.length > 2 ? '…/' + parts.slice(-2).join('/') : p;
}

function renderAssets() {
  const box = $('#assets');
  box.innerHTML = '';
  for (const [key, label] of ASSETS) {
    const row = el('div', 'asset-row');
    const k = el('div', 'k', label);

    const v = el('div', 'v');
    const path = S.spec[key];
    v.textContent = path ? shortPath(path) : '未选择';
    v.title = path || '';
    if (!path) v.classList.add('empty');

    const ops = el('div', 'ops');
    const pick = el('button', 'clay-btn ghost small', '选择');
    pick.onclick = async () => {
      const r = await api('pick', { kind: key });
      if (!r.ok || !r.path) return;
      await setAsset(key, r.path);
    };
    ops.appendChild(pick);

    if (key === 'character') {
      const b = el('button', 'clay-btn ghost small', '整组');
      b.title = '选一张立绘就自动补齐同组的全部口型';
      b.onclick = async () => {
        const r = await api('pick', { kind: 'character' });
        if (!r.ok || !r.path) return;
        const g = await api('apply_group', { path: r.path });
        S.spec = g.spec;
        renderAssets();
        scheduleApply(true);
        log(g.grouped ? '已按命名自动补齐整组素材' : '这张图没有可配对的整组');
      };
      ops.appendChild(b);
    }

    const clr = el('button', 'clay-btn ghost small', '✕');
    clr.title = '清除';
    clr.onclick = () => setAsset(key, '');
    ops.appendChild(clr);

    row.append(k, v, ops);
    box.appendChild(row);
  }
}

async function setAsset(key, path) {
  const patch = {};
  patch[key] = path || null;
  if (key === 'mouth' && path) patch.mode = S.spec.mode || 'overlay';
  const r = await api('set_spec', { patch });
  S.spec = r.spec;
  renderAssets();
  scheduleApply(true);
}

/* ---------------- 参数 ---------------- */

function renderParams() {
  const box = $('#groups');
  box.innerHTML = '';
  S.schema.forEach((g, gi) => {
    const d = el('details', 'group');
    if (gi < 2) d.open = true;
    const sum = el('summary');
    sum.append(el('span', 'icon', g.icon || '•'), el('span', '', g.title),
               el('span', 'chev', '❯'));
    d.appendChild(sum);

    const body = el('div', 'body');
    if (g.note) body.appendChild(el('div', 'note', g.note));

    for (const it of g.items) {
      if (it.type === 'bool') {
        const f = el('div', 'field' + (it.span === 2 ? ' span2' : ''));
        const lab = el('label');
        const sw = el('button', 'clay-switch');
        const sync = () => sw.setAttribute('aria-checked',
          String(!!S.adv[it.key]));
        sync();
        sw.onclick = () => {
          S.adv[it.key] = sw.getAttribute('aria-checked') !== 'true';
          sync();
          scheduleApply();
        };
        lab.append(sw, el('span', '', it.label));
        f.appendChild(lab);
        if (it.hint) f.appendChild(el('div', 'hint', it.hint));
        body.appendChild(f);
        continue;
      }

      const f = el('div', 'field' + (it.span === 2 ? ' span2' : ''));
      const lab = el('label');
      lab.append(el('span', '', it.label));
      if (it.unit) lab.append(el('span', 'unit', it.unit));

      let input;
      if (it.type === 'select') {
        input = el('select', 'clay-input');
        for (const [val, text] of (it.options || [])) {
          const o = el('option', null, text);
          o.value = val;
          input.appendChild(o);
        }
        input.value = S.adv[it.key] ?? it.default;
        input.onchange = () => {
          S.adv[it.key] = input.value;
          if (it.key === 'mode') {
            S.spec.mode = input.value;
            renderAssets();
          }
          scheduleApply(true);
        };
      } else {
        input = el('input', 'clay-input');
        input.type = 'text';
        input.inputMode = 'decimal';
        input.value = S.adv[it.key] ?? it.default;
        input.onchange = () => {
          S.adv[it.key] = input.value;
          scheduleApply(it.key === 'fps' || it.key === 'language' ||
                        it.key === 'render_quality' || it.key === 'time_scale');
        };
      }
      lab.appendChild(input);
      f.appendChild(lab);
      if (it.hint) f.appendChild(el('div', 'hint', it.hint));
      body.appendChild(f);
    }
    d.appendChild(body);
    box.appendChild(d);
  });
}

function scheduleApply(immediate = false) {
  clearTimeout(S.dirtyTimer);
  S.dirtyTimer = setTimeout(() => applyParams(), immediate ? 60 : 650);
}

async function applyParams() {
  setStatus('正在重建时间轴…', 'warn');
  await api('set_adv', { patch: S.adv });
  await api('set_spec', { patch: S.spec });
  await api('save_settings');
  await prepare();
}

/* ---------------- 构建与预览 ---------------- */

async function prepare() {
  const m = await api('meta');
  if (!m.ok) {
    S.meta = null;
    S.duration = 0;
    setStatus('素材不足：' + (m.error || '缺文件'), 'bad');
    $('#screen').innerHTML = '<div class="placeholder">' +
      '还差素材：' + (m.error || '需要立绘 + 口型 + 乐谱') + '</div>';
    $('#modbar').innerHTML = '';
    drawStrip();
    return;
  }
  S.meta = m;
  S.duration = m.duration;
  S.fps = m.fps || 30;
  S.overrides = m.overrides || [];
  $('#track-line').textContent = m.track || (m.layers || []).join(' · ');
  $('#tc-total').textContent = '/ ' + tc(m.duration);
  if (S.t > m.duration) S.t = 0;
  setStatus(m.track ? '素材就绪' : '演示可用');
  renderModMeta(m);
  updateMod(S.t);
  drawStrip();
  requestFrame(true);
  updateInfo();
}

function renderModMeta(m) {
  const bar = $('#modbar');
  bar.innerHTML = '';
  S.modRows = (m.mod || []).map((link) => {
    const row = el('div', 'modrow');
    const chip = el('div', 'chip', '映射');
    const name = el('div', 'name', SRC_LABEL[link.src] || link.src);
    const track = el('div', 'track');
    const mid = el('div', 'mid');
    const fill = el('div', 'fill');
    const pct = el('div', 'pct', '—');
    track.append(fill, mid, pct);
    const effect = el('div', 'effect', '');
    row.append(chip, name, track, effect);
    bar.appendChild(row);
    return { link, name, chip, fill, pct, effect };
  });
}

const TARGET_LABEL = {
  mouth: '嘴大小', mouth_h: '嘴高', bounce: '弹跳',
  body: '整体缩放', breath: '呼吸', spin: '旋转',
};
const SRC_LABEL = {
  velocity: '音符力度', dynamics: '力度', dyn: '力度', loudness: '响度',
  tension: '张力', breathiness: '气声', opening: '口型开合',
  accent: '重音', decay: '衰减', pitchBend: '弯音',
  pitchBendSens: '弯音灵敏度', voicing: '发声',
};

function updateMod(t) {
  if (!S.modRows) return;
  for (const r of S.modRows) {
    const link = r.link;
    const i = Math.min(link.v.length - 1, Math.max(0, Math.round(t / link.step)));
    const v = link.v[i], f = link.f[i];
    r.pct.textContent = v == null ? '—' : Math.round(v * 100) + '%';
    const frac = v == null ? 0 : Math.max(0, Math.min(1, v));
    r.fill.style.width = (frac * 100).toFixed(1) + '%';
    r.fill.className = 'fill' + (frac > 0.5 ? ' up' : (frac > 0.02 ? ' down' : ''));
    r.chip.className = 'chip' + (f == null ? '' : (f > 1.02 ? ' up' : (f < 0.98 ? ' down' : '')));
    r.effect.className = 'effect' + (f == null ? '' : (f > 1.02 ? ' up' : (f < 0.98 ? ' down' : '')));
    r.effect.textContent = f == null
      ? '→ ' + (TARGET_LABEL[link.target] || link.target)
      : '→ ' + (TARGET_LABEL[link.target] || link.target) +
        ' ' + (f >= 1 ? '+' : '') + Math.round((f - 1) * 100) + '%';
    r.name.textContent = SRC_LABEL[link.src] || link.src;
  }
}

function requestFrame(force = false) {
  if (!S.meta) return;
  const screen = $('#screen');
  const boxW = Math.max(320, screen.clientWidth || 900);
  const boxH = Math.max(220, screen.clientHeight || 420);
  const [cw, ch] = S.meta.canvas || [16, 9];
  // 让取回的帧正好装进预览框：宽度取「框宽」和「按比例算出的高」中较小的那个
  const w = Math.max(320, Math.min(1400, Math.round(Math.min(boxW, boxH * cw / ch))));
  const t = Math.round(S.t * S.fps) / S.fps;
  if (!force && Math.abs(t - S.lastFrameT) < 1e-6) return;
  if (S.frameBusy) return;
  S.frameBusy = true;
  S.lastFrameT = t;
  const q = S.playing ? 62 : 88;
  const url = `/api/frame?t=${t.toFixed(3)}&w=${w}&q=${q}&_=${Date.now()}`;
  let node = screen.querySelector('img');
  if (!node) {
    screen.innerHTML = '';
    node = el('img');
    screen.appendChild(node);
  }
  node.style.width = w + 'px';
  node.style.height = 'auto';
  node.onload = () => {
    S.frameBusy = false;
    S.frameW = w;
    node.dataset.loaded = '1';
    if (S.playing) nextFrame();
  };
  node.onerror = () => {
    S.frameBusy = false;
    node.dataset.error = '1';
    setStatus('预览帧获取失败', 'bad');
    if (S.playing) nextFrame();
  };
  node.src = url;
}

function nextFrame() {
  if (!S.playing) return;
  const step = 1 / S.fps;
  S.t += step;
  if (S.t >= S.duration) {
    if (S.loop) S.t = 0;
    else { S.t = S.duration; pause(); }
  }
  requestFrame();
  updateInfo();
  drawStrip();
  updateMod(S.t);
}

/* ---------------- 时间轴条 ---------------- */

function drawStrip() {
  const c = $('#strip');
  const dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth;
  const H = c.clientHeight || 132;
  c.width = Math.round(W * dpr);
  c.height = Math.round(H * dpr);
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  if (!S.meta || !S.duration) {
    g.fillStyle = '#c9b6c0';
    g.font = '600 13px Nunito, sans-serif';
    g.textAlign = 'center';
    g.fillText('素材就绪后这里显示时间轴', W / 2, H / 2);
    return;
  }
  const pad = 10;
  const span = W - pad * 2;
  const x = (t) => pad + (t / S.duration) * span;
  const bandTop = H * 0.20, bandH = H * 0.36;
  const headTop = H * 0.10, headBottom = H * 0.72;

  g.strokeStyle = '#e5d3dc';
  g.fillStyle = '#b9a2ae';
  g.font = '600 10px Nunito, sans-serif';
  g.textAlign = 'center';
  const want = Math.max(6, Math.floor(W / 68));
  const raw = S.duration / want;
  const nice = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300];
  const step = nice.find((v) => v >= raw) || 600;
  for (let t = 0; t <= S.duration + 1e-6; t += step) {
    const px = x(t);
    g.beginPath(); g.moveTo(px, H - 22); g.lineTo(px, H - 14); g.stroke();
    g.fillText(t + 's', px, H - 3);
  }

  for (const [t0, t1, shape] of (S.meta.segments || [])) {
    if (shape === 'closed') continue;
    g.fillStyle = 'rgba(248,180,217,.55)';
    g.fillRect(x(t0), bandTop, Math.max(1, x(t1) - x(t0)), bandH);
  }
  for (const o of S.overrides || []) {
    g.strokeStyle = '#e0524a';
    g.lineWidth = o.hold ? 3 : 1.6;
    g.beginPath(); g.moveTo(x(o.t), bandTop - 8); g.lineTo(x(o.t), bandTop + bandH + 8); g.stroke();
  }
  const px = x(S.t);
  g.strokeStyle = '#a25f86';
  g.lineWidth = 2;
  g.beginPath(); g.moveTo(px, headTop); g.lineTo(px, headBottom); g.stroke();
  g.fillStyle = '#a25f86';
  g.beginPath();
  g.moveTo(px - 6, headTop); g.lineTo(px + 6, headTop); g.lineTo(px, headTop + 8);
  g.closePath(); g.fill();
}

function updateStripHead() {
  drawStrip();
}

/* ---------------- 时间/信息 ---------------- */

function tc(t) {
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return String(m).padStart(2, '0') + ':' + s.toFixed(3).padStart(6, '0');
}

function lookup(list, t, idx) {
  let lo = 0, hi = (list || []).length - 1, best = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid][0] <= t) { best = mid; lo = mid + 1; } else hi = mid - 1;
  }
  if (best < 0) return null;
  const row = list[best];
  if (t >= row[1]) return null;
  return row;
}

function updateInfo() {
  if (!S.meta) return;
  const seg = lookup(S.meta.segments, S.t);
  const lyr = lookup(S.meta.lyrics, S.t);
  const frame = Math.round(S.t * S.fps);
  const ov = (S.overrides || []).length;
  let overridden = '';
  for (const o of S.overrides || []) {
    if (Math.abs(o.t - S.t) < 0.5 / S.fps) overridden = o.hold ? '覆盖·保持' : '覆盖';
  }
  $('#tc').textContent = tc(S.t);
  $('#info-row').innerHTML =
    `<span>第 <b>${frame}</b> 帧</span>` +
    `<span>歌词 <b>${lyr ? (lyr[2] || '—') : '—'}</b></span>` +
    `<span>口型 <b>${seg ? seg[2] : '—'}</b>${overridden ? ' · ' + overridden : ''}</span>` +
    `<span>覆盖 <b>${ov}</b> 条</span>`;
}

/* ---------------- 播放控制 ---------------- */

function play() {
  if (!S.meta) return;
  if (S.playing) return;
  if (S.t >= S.duration - 1e-3) S.t = 0;
  S.playing = true;
  $('#play').textContent = '⏸ 暂停';
  requestFrame(true);
}

function pause() {
  S.playing = false;
  $('#play').textContent = '▶ 播放';
  requestFrame(true);
}

function seek(t) {
  S.t = Math.max(0, Math.min(t, S.duration || 0));
  S.lastFrameT = -1;
  requestFrame(true);
  updateInfo();
  drawStrip();
  updateMod(S.t);
}

/* ---------------- 导出 ---------------- */

let pollTimer = null;

async function start(quick) {
  const r = await api('start', { quick });
  if (!r.ok) { log('无法开始：' + r.error); return; }
  $('#out-path').textContent = r.output;
  $('#start').disabled = true;
  $('#quick').disabled = true;
  $('#cancel').disabled = false;
  $('#bar').style.width = '0%';
  log(quick ? '开始快速预览…' : '开始生成…');
  pollTimer = setInterval(pollJob, 500);
}

async function pollJob() {
  const r = await api('poll', { since: S.logAt || 0 });
  if (r.lines && r.lines.length) {
    r.lines.forEach(log);
    S.logAt = r.next;
  }
  if (typeof r.progress === 'number') {
    $('#bar').style.width = Math.round(r.progress * 100) + '%';
  }
  if (!r.running) {
    clearInterval(pollTimer); pollTimer = null;
    $('#start').disabled = false;
    $('#quick').disabled = false;
    $('#cancel').disabled = true;
    if (r.error) { setStatus('渲染失败', 'bad'); log('失败：' + r.error); }
    else { setStatus('渲染完成'); log('输出：' + (r.output || '')); }
  }
}

/* ---------------- 事件绑定 ---------------- */

function bind() {
  $('#pick-folder').onclick = async () => {
    const r = await api('pick', { kind: 'folder' });
    if (!r.ok || !r.path) return;
    setStatus('扫描中…', 'warn');
    const s = await api('scan', { folder: r.path });
    if (!s.ok) { setStatus(s.error, 'bad'); return; }
    S.spec = s.spec;
    renderAssets();
    log('已扫描：' + s.folder);
    if (s.missing.length) log('还缺：' + s.missing.join('、'));
    scheduleApply(true);
  };

  $('#play').onclick = () => (S.playing ? pause() : play());
  document.querySelectorAll('[data-step]').forEach((b) => {
    b.onclick = () => {
      if (!S.meta) return;
      pause();
      seek(S.t + Number(b.dataset.step) / S.fps);
    };
  });
  $('#loop').onclick = () => {
    S.loop = !S.loop;
    $('#loop').textContent = '循环：' + (S.loop ? '开' : '关');
  };

  const strip = $('#strip');
  const seekFromEvent = (e) => {
    if (!S.meta) return;
    const rect = strip.getBoundingClientRect();
    const pad = 10;
    const ratio = (e.clientX - rect.left - pad) / (rect.width - pad * 2);
    seek(Math.max(0, Math.min(1, ratio)) * S.duration);
  };
  strip.addEventListener('pointerdown', (e) => {
    pause();
    seekFromEvent(e);
    strip.setPointerCapture(e.pointerId);
    strip.onpointermove = seekFromEvent;
  });
  strip.addEventListener('pointerup', () => { strip.onpointermove = null; });

  $('#format').onchange = async () => {
    const f = $('#format').value;
    S.format = f;
    const r = await api('set_output', { path: '' });
    $('#out-path').textContent = r.output;
    await api('save_settings');
  };
  $('#save-as').onclick = async () => {
    const r = await api('pick', { kind: 'output' });
    if (!r.ok || !r.path) return;
    const s = await api('set_output', { path: r.path });
    $('#out-path').textContent = s.output;
  };
  $('#log-toggle').onclick = () => {
    const box = $('#log');
    const hidden = box.classList.toggle('hide');
    $('#log-toggle').textContent = hidden ? '日志 ▾' : '日志 ▴';
  };
  $('#start').onclick = () => start(false);
  $('#quick').onclick = () => start(true);
  $('#cancel').onclick = () => api('cancel');
  $('#open-out').onclick = () => api('open_output');

  $('#preset').onchange = async () => {
    const r = await api('apply_preset', { name: $('#preset').value });
    if (!r.ok) return;
    S.adv = r.advanced;
    renderParams();
    scheduleApply(true);
    log('已套用预设：' + $('#preset').value);
  };
  $('#preset-save').onclick = async () => {
    const name = prompt('预设名字', '我的预设');
    if (!name) return;
    await api('save_preset', { name });
    const p = await api('presets');
    fillPresets(p.names);
    log('已保存预设：' + name);
  };

  let rzTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(rzTimer);
    rzTimer = setTimeout(() => {
      drawStrip();
      S.lastFrameT = -1;
      requestFrame(true);
    }, 180);
  });
  window.addEventListener('beforeunload', () => {
    navigator.sendBeacon('/api/quit');
  });
  const beat = () => fetch('/api/ping').catch(() => {});
  beat();
  setInterval(beat, 2000);
}

function fillPresets(names) {
  const box = $('#preset');
  box.innerHTML = '';
  const o0 = el('option', null, '— 选择预设 —');
  o0.value = '';
  box.appendChild(o0);
  for (const n of names || []) {
    const o = el('option', null, n);
    o.value = n;
    box.appendChild(o);
  }
}

/* ---------------- 启动 ---------------- */

async function boot() {
  const b = await api('boot');
  S.schema = b.schema || [];
  S.spec = b.spec || {};
  S.adv = b.advanced || {};
  fillPresets(b.presets);
  const fmt = $('#format');
  fmt.innerHTML = '';
  for (const f of b.formats || []) {
    const o = el('option', null, f);
    o.value = f;
    fmt.appendChild(o);
  }
  fmt.value = b.format || (b.formats || [])[0];
  $('#out-path').textContent = b.output || '—';
  $('#title').textContent = b.title || '自动对口型';
  renderAssets();
  renderParams();
  bind();
  await prepare();
  S.logAt = 0;
}

boot();
