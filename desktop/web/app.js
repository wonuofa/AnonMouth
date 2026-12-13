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
  shapes: [], mode: 'overlay', hold: false, undo: [], redo: [],
  mouthSel: false, charSel: false, bgSel: false, collapsed: false, formats: [],
  innerDrag: false,          // 页面内部拖动（拖预览图/拖嘴巴框）时为 true
  mouthBox: { rect: null, canvas: null, k: 1 },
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
  ['character', '人物立绘 character.png'],
  ['mouth', '口型素材（mouth/ 或 character_X.png）'],
  ['midi', '乐谱/工程（MIDI / SVP / VPR / VSQX）'],
  ['audio', '音频文件（会合成进 MP4 校验）'],
  ['subtitle', '字幕/歌词文件 .srt/.vtt/.lrc（可选）'],
];

function updateAssetSummary() {
  const sum = $('#asset-sum');
  if (!sum) return;
  const bits = [];
  bits.push(S.spec.character ? '✓立绘' : '✗立绘');
  const n = (S.meta && (S.meta.shapes || []).length) || 0;
  bits.push(n ? `✓口型${n}` : '✗口型');
  const nt = (S.tracks || []).length;
  bits.push(nt ? `✓乐谱${nt}轨` : (S.spec.midi ? '✓乐谱' : '✗乐谱'));
  if (S.spec.audio) bits.push('✓音频');
  sum.textContent = bits.join(' ');
}

function baseName(p) {
  if (!p) return '';
  const parts = String(p).split(/[\\/]/);
  return parts[parts.length - 1] || p;
}

function renderAssets() {
  const box = $('#asset-rows');
  if (!box) return;
  box.innerHTML = '';
  for (const [key, label] of ASSETS) {
    const row = el('div', 'asset-row');
    row.appendChild(el('div', 'k', label));

    const v = el('div', 'v');
    const path = S.spec[key];
    v.textContent = path ? baseName(path) : '未选择';
    v.title = path || '';
    if (!path) v.classList.add('empty');
    row.appendChild(v);

    const ops = el('div', 'ops');
    if (key === 'midi') {
      const tr = el('button', 'clay-btn ghost small', '轨道...');
      tr.disabled = !(S.tracks && S.tracks.length > 1);
      tr.onclick = openTracks;
      ops.appendChild(tr);
    }
    const pick = el('button', 'clay-btn ghost small', '选择...');
    pick.onclick = async () => {
      const r = await api('pick', { kind: key });
      if (!r.ok || !r.path) return;
      await setAsset(key, r.path);
    };
    ops.appendChild(pick);

    const clr = el('button', 'clay-btn ghost small', '✕');
    clr.title = '清除';
    clr.onclick = () => setAsset(key, '');
    ops.appendChild(clr);

    row.appendChild(ops);
    box.appendChild(row);
  }

  updateAssetSummary();

  // 自定义口型数量
  const cc = $('#custom-count');
  if (cc) {
    const n = Object.keys(S.spec.custom_shapes || {}).length;
    cc.textContent = n ? `${n} 个` : '0 个';
    cc.classList.toggle('empty', !n);
  }
  // 模式高亮
  $('#mode-overlay').classList.toggle('on', (S.spec.mode || 'overlay') !== 'swap');
  $('#mode-swap').classList.toggle('on', S.spec.mode === 'swap');
  // 嘴部微调输入
  document.querySelectorAll('.mma-i').forEach((inp) => {
    const k = inp.dataset.adv;
    if (document.activeElement !== inp) inp.value = S.adv[k] ?? '';
  });
  const mir = $('#mouth_mirror');
  if (mir) mir.setAttribute('aria-checked', String(!!S.adv.mouth_mirror));
}

async function setAsset(key, path) {
  const patch = {};
  patch[key] = path || null;
  const r = await api('set_spec', { patch });
  S.spec = r.spec;
  // 选立绘或口型：顺手把同目录的乐谱 / 音频 / 眨眼图一起配齐（旧版就是这个行为）
  if (path && (key === 'character' || key === 'mouth')) {
    const ap = await api('autopair', { kind: key, path });
    if (ap.ok) {
      S.spec = ap.spec;
      if (ap.filled.length) log('已自动配齐：' + ap.filled.join('、'));
    }
  }
  renderAssets();
  scheduleApply(true);
}

/* ---------------- 参数 ---------------- */

function renderParams() {
  const box = $('#groups');
  box.innerHTML = '';
  S.schema.forEach((g, gi) => {
    const d = el('details', 'group');
    d.open = !S.collapsed;
    const sum = el('summary');
    sum.append(el('span', 'icon', g.icon || '•'), el('span', null, g.title),
               el('span', 'chev', '❯'));
    d.appendChild(sum);
    const body = el('div', 'body');
    body.style.display = 'block';

    for (const ln of (g.lines || [])) {
      if (ln.t === 'check') {
        const row = el('label', 'ck-row');
        const sw = el('button', 'clay-switch tiny');
        sw.setAttribute('aria-checked', String(!!S.adv[ln.key]));
        sw.onclick = (e) => {
          e.preventDefault();
          S.adv[ln.key] = sw.getAttribute('aria-checked') !== 'true';
          sw.setAttribute('aria-checked', String(!!S.adv[ln.key]));
          scheduleApply(ln.key.endsWith('_enabled'));
        };
        row.append(sw, el('span', null, ln.label));
        body.appendChild(row);
      } else if (ln.t === 'row') {
        const r = el('div', 'prow');
        ln.fields.forEach((f) => r.appendChild(paramField(f.key, f.label, f.w)));
        body.appendChild(r);
      } else if (ln.t === 'inline') {
        const r = el('div', 'prow');
        for (const pt of ln.parts) {
          if (pt.t === 'label') r.appendChild(el('span', 'plab', pt.text));
          else if (pt.t === 'select') r.appendChild(paramSelect(pt.key, pt.options, pt.w));
          else if (pt.t === 'check') {
            const lab = el('label', 'ck-row inline');
            const sw = el('button', 'clay-switch tiny');
            sw.setAttribute('aria-checked', String(!!S.adv[pt.key]));
            sw.onclick = (e) => {
              e.preventDefault();
              S.adv[pt.key] = sw.getAttribute('aria-checked') !== 'true';
              sw.setAttribute('aria-checked', String(!!S.adv[pt.key]));
              scheduleApply();
            };
            lab.append(sw, el('span', null, pt.label));
            r.appendChild(lab);
          } else if (pt.t === 'kf') {
            ['a', 'b'].forEach((k) => {
              const b = el('button', 'clay-btn ghost small',
                           k === 'a' ? '设为A关键帧' : '设为B关键帧');
              b.onclick = () => setKfPose(k);
              r.appendChild(b);
            });
            const c = el('button', 'clay-btn ghost small', '清除关键帧');
            c.onclick = clearKfPose;
            r.appendChild(c);
          } else if (pt.t === 'format') {
            r.appendChild(formatSelect());
          } else if (pt.t === 'bgcolor') {
            r.appendChild(bgColorField());
          } else if (pt.t === 'bgimage') {
            r.appendChild(bgImageField());
          } else if (pt.key) {
            r.appendChild(paramField(pt.key, pt.label, pt.w || 6));
          }
        }
        body.appendChild(r);
      } else if (ln.t === 'note') {
        body.appendChild(el('div', 'note', ln.text));
      } else if (ln.t === 'suggest') {
        const box2 = el('div', 'suggest');
        box2.dataset.kind = ln.kind;
        body.appendChild(box2);
      } else if (ln.t === 'variant_hint') {
        body.appendChild(el('div', 'note', S.variantHint || ''));
      } else if (ln.t === 'modmap') {
        const r = el('div', 'prow');
        const sum2 = el('div', 'mod-sum', S.modSummary || '未设置');
        const btn = el('button', 'clay-btn ghost small', '参数映射...');
        btn.onclick = openModMap;
        r.append(sum2, btn);
        body.appendChild(r);
      }
    }
    d.appendChild(body);
    box.appendChild(d);
  });
  refreshSuggestions();
}

function paramField(key, label, w = 6) {
  const cell = el('div', 'pcell');
  cell.appendChild(el('span', 'plab', label));
  const inp = el('input', 'clay-input pin');
  inp.type = 'text';
  inp.dataset.key = key;
  inp.style.width = (w * 9 + 12) + 'px';
  inp.value = S.adv[key] ?? '';
  inp.onchange = () => { S.adv[key] = inp.value; scheduleApply(); };
  cell.appendChild(inp);
  return cell;
}

function paramSelect(key, options, w = 10) {
  const sel = el('select', 'clay-input psel');
  sel.dataset.key = key;
  sel.style.width = (w * 9 + 24) + 'px';
  for (const [v, t] of options) {
    const o = el('option', null, t); o.value = v; sel.appendChild(o);
  }
  sel.value = S.adv[key] ?? (options[0] || ['', ''])[0];
  sel.onchange = () => { S.adv[key] = sel.value; scheduleApply(key === 'language' || key === 'fps'); };
  return sel;
}

function bgColorField() {
  const cell = el('div', 'pcell');
  cell.appendChild(el('span', 'plab', '背景色：'));
  const picker = el('input', 'clay-input bgcolor-pick');
  picker.type = 'color';
  const val = /^#[0-9a-f]{6}$/i.test(S.adv.bg_color || '') ? S.adv.bg_color : '#18181c';
  picker.value = val;
  picker.style.width = '38px';
  picker.style.padding = '2px';
  picker.onchange = () => {
    S.adv.bg_color = picker.value;
    txt.value = picker.value;
    // 选了颜色就切到「自定义颜色」，不用再去下拉里找一遍
    if (S.adv.bg_style !== '自定义颜色') {
      S.adv.bg_style = '自定义颜色';
      const sel = document.querySelector('[data-key="bg_style"]');
      if (sel) sel.value = '自定义颜色';
    }
    scheduleApply(true);
  };
  const txt = el('input', 'clay-input');
  txt.dataset.key = 'bg_color';
  txt.style.width = '84px';
  txt.value = S.adv.bg_color || '';
  txt.onchange = () => {
    S.adv.bg_color = txt.value;
    if (/^#[0-9a-f]{6}$/i.test(txt.value)) picker.value = txt.value;
    if (S.adv.bg_style !== '自定义颜色') {
      S.adv.bg_style = '自定义颜色';
      const sel = document.querySelector('[data-key="bg_style"]');
      if (sel) sel.value = '自定义颜色';
    }
    scheduleApply(true);
  };
  cell.append(picker, txt);
  return cell;
}

function bgImageField() {
  const cell = el('div', 'pcell');
  cell.appendChild(el('span', 'plab', '背景图：'));
  const name = el('span', 'hint', S.adv.bg_image ? baseName(S.adv.bg_image) : '未选择');
  name.style.maxWidth = '130px';
  name.style.overflow = 'hidden';
  name.style.textOverflow = 'ellipsis';
  name.style.whiteSpace = 'nowrap';
  name.title = S.adv.bg_image || '';
  const btn = el('button', 'clay-btn ghost small', '选择…');
  btn.onclick = async () => {
    const r = await api('pick', { kind: 'bg' });
    if (!r.ok || !r.path) return;
    S.adv.bg_image = r.path;
    name.textContent = baseName(r.path);
    name.title = r.path;
    // 选完图自动切到「自定义图片」
    S.adv.bg_style = '自定义图片';
    const sel = document.querySelector('[data-key="bg_style"]');
    if (sel) sel.value = '自定义图片';
    scheduleApply(true);
  };
  const clr = el('button', 'clay-btn ghost small', '✕');
  clr.onclick = () => {
    S.adv.bg_image = '';
    name.textContent = '未选择';
    scheduleApply(true);
  };
  cell.append(name, btn, clr);
  return cell;
}

function formatSelect() {
  const sel = el('select', 'clay-input psel');
  sel.id = 'fmt2';
  sel.style.width = '230px';
  (S.formats || []).forEach((f) => {
    const o = el('option', null, f); o.value = f; sel.appendChild(o);
  });
  sel.value = S.format || '';
  sel.onchange = async () => {
    S.format = sel.value;
    const r = await api('set_output', { path: '' });
    $('#out-path').textContent = r.output;
    await api('save_settings');
  };
  return sel;
}

async function refreshSuggestions() {
  const boxes = document.querySelectorAll('.suggest');
  if (!boxes.length) return;
  let sug = { ok: false };
  try { sug = await api('suggest'); } catch (e) { return; }
  S.sugg = sug;
  boxes.forEach((b) => {
    const kind = b.dataset.kind;
    if (kind === 'breath_min_gap') {
      const v = sug.breath_min_gap;
      if (v == null) { b.textContent = ''; return; }
      b.textContent = `呼吸最短停顿：按这首歌的间隙分布，建议 ${v}s（点这里应用）`;
      b.onclick = () => applySuggestion('breath_min_gap', v);
    } else if (kind === 'bounce_freq') {
      const v = sug.bounce_freq;
      if (!v) { b.textContent = ''; return; }
      b.textContent = `弹跳频率：这首歌 ${Math.round(sug.bpm)} BPM，建议 ${v}Hz（点这里应用）`;
      b.onclick = () => applySuggestion('bounce_freq', v);
    } else if (kind === 'pitch') {
      if (sug.pitch_center == null) { b.textContent = ''; return; }
      b.textContent = `音高基准：整轨中位音 ${sug.pitch_name}（${sug.pitch_center}）`
        + `，跨度 ±${sug.pitch_span} 半音（点这里应用）`;
      b.onclick = () => {
        S.adv.pitch_center = String(Math.round(sug.pitch_center));
        S.adv.pitch_span = String(sug.pitch_span);
        const a = document.querySelector('[data-key="pitch_center"]');
        const c = document.querySelector('[data-key="pitch_span"]');
        if (a) a.value = S.adv.pitch_center;
        if (c) c.value = S.adv.pitch_span;
        scheduleApply(true);
        log(`音高基准已设为 ${sug.pitch_name}（${sug.pitch_center}），跨度 ±${sug.pitch_span} 半音`);
      };
    }
  });
}

function applySuggestion(key, v) {
  S.adv[key] = String(v);
  const inp = document.querySelector(`[data-key="${key}"]`);
  if (inp) inp.value = String(v);
  scheduleApply(true);
  log(`已套用建议值：${key} = ${v}`);
}

function setKfPose(which) {
  S.kfPose = S.kfPose || { a: null, b: null };
  S.kfPose[which] = [Number(S.adv.char_dx) || 0, Number(S.adv.char_dy) || 0,
                     Number(S.adv.char_scale) || 0.9, Number(S.adv.char_scale) || 0.9];
  S.adv[`kf_${which}`] = JSON.stringify(S.kfPose[which]);
  log(`已把当前立绘姿态设为 ${which.toUpperCase()} 关键帧`);
  scheduleApply(true);
}

function clearKfPose() {
  S.kfPose = { a: null, b: null };
  S.adv.kf_a = '';
  S.adv.kf_b = '';
  log('已清除关键帧姿态');
  scheduleApply(true);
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
  S.shapes = m.shapes || [];
  S.mode = m.mode || 'overlay';
  if (m.mouth && typeof m.mouth.rotation === 'number') S.mouthRot = m.mouth.rotation;
  S.demo = !!m.demo;
  S.tracks = m.tracks || [];
  renderShapes();
  applyMetaExtras(m);
  updateAssetSummary();
  refreshSuggestions();
  if ((m.warnings || []).length) {
    m.warnings.forEach((w) => log('⚠ ' + w));
    setStatus(m.warnings[0], 'warn');
  }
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
  pitchBendSens: '弯音灵敏度', voicing: '发声', pitch: '音高',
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
  // 尺寸按「舞台」格子的实际可用空间算；预览框再缩到画面本身大小，
  // 这样右侧信息栏不会被一个大方块挤没（全屏时尤其明显）
  const stage = $('#stage') || screen.parentElement || screen;
  const boxW = Math.max(320, stage.clientWidth || 900);
  const boxH = Math.max(220, stage.clientHeight || 420);
  const [cw, ch] = S.meta.canvas || [16, 9];
  const fit = Math.min(boxW / cw, boxH / ch);
  const w = Math.max(200, Math.min(1600, Math.round(cw * fit)));
  const h = Math.max(120, Math.round(ch * fit));
  S.frameK = w / Math.max(1, cw);      // 画布像素 → 预览像素
  const t = Math.round(S.t * S.fps) / S.fps;
  if (!force && Math.abs(t - S.lastFrameT) < 1e-6) return;
  if (S.frameBusy) { S.framePending = true; return; }
  S.frameBusy = true;
  S.busySince = Date.now();
  S.lastFrameT = t;
  const q = S.playing ? 62 : 88;
  const url = `/api/frame?t=${t.toFixed(3)}&w=${w}&q=${q}&_=${Date.now()}`;
  let node = screen.querySelector('img');
  if (!node) {
    const ph = screen.querySelector('.placeholder');
    if (ph) ph.remove();
    node = el('img');
    node.draggable = false;          // 拖预览图会被浏览器当成"拖文件"，松手就导入素材
    node.setAttribute('draggable', 'false');
    screen.appendChild(node);
  }
  node.draggable = false;
  node.style.width = w + 'px';
  node.style.height = h + 'px';
  // 让黑框贴着画面：不再是一整块被拉伸的底板
  screen.style.width = w + 'px';
  screen.style.height = h + 'px';
  node.onload = () => {
    S.frameBusy = false;
    S.busySince = 0;
    S.frameW = w;
    node.dataset.loaded = '1';
    S.frames = (S.frames || 0) + 1;
    document.body.dataset.frames = S.frames;
    if (!S.playing) { refreshMouthBox(); refreshCharBox(); }
    if (S.framePending) { S.framePending = false; requestFrame(true); }
  };
  node.onerror = () => {
    S.frameBusy = false;
    S.busySince = 0;
    node.dataset.error = '1';
    setStatus('预览帧获取失败', 'bad');
    if (S.framePending) { S.framePending = false; requestFrame(true); }
  };
  node.src = url;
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
  const au = $('#au');
  if (S.hasAudio && au) {
    try { au.currentTime = S.t; const pr = au.play(); if (pr && pr.catch) pr.catch(() => {}); } catch (e) { }
  }
  S.playing = true;
  $('#play').textContent = '⏸ 暂停';
  requestFrame(true);
  startTick();
}

function pause() {
  S.playing = false;
  stopTick();
  const au = $('#au');
  if (au && !au.paused) { try { au.pause(); } catch (e) { } }
  $('#play').textContent = '▶ 播放';
  requestFrame(true);
}

/* 播放循环：用定时器推进播放头（和旧版 Tk 的 _tick 一样），
   绝不把「下一帧」挂在图片 onload 上——网络抖一下就不会卡死。 */
function startTick() {
  stopTick();
  const fps = Math.max(10, Math.min(60, S.fps || 30));
  S.tickTimer = setInterval(tick, Math.max(16, Math.round(1000 / fps)));
}

function stopTick() {
  if (S.tickTimer) { clearInterval(S.tickTimer); S.tickTimer = null; }
}

function tick() {
  if (!S.playing) { stopTick(); return; }
  // 请求卡住超过 2 秒就放开锁，避免永远停在"忙"
  if (S.frameBusy && S.busySince && Date.now() - S.busySince > 2000) {
    S.frameBusy = false;
  }
  const au = $('#au');
  let advanced = false;
  if (S.hasAudio && au && !au.paused && au.readyState >= 2) {
    const at = au.currentTime;
    if (at > S.t - 0.002) { S.t = at; advanced = true; }
  }
  if (!advanced) S.t += 1 / (S.fps || 30);   // 音频还没就绪/被暂停时，按帧率自己走
  if (S.t >= S.duration) {
    if (S.loop) {
      S.t = 0;
      if (S.hasAudio && au) { try { au.currentTime = 0; } catch (e) { } }
    } else {
      S.t = S.duration;
      pause();
      return;
    }
  }
  requestFrame();
  updateInfo();
  drawStrip();
  updateMod(S.t);
}

/* ---------------- 时间轴条 ---------------- */

function seek(t) {
  S.t = Math.max(0, Math.min(t, S.duration || 0));
  const au = $('#au');
  if (S.hasAudio && au) { try { au.currentTime = S.t; } catch (e) { } }
  S.lastFrameT = -1;
  requestFrame(true);
  updateInfo();
  drawStrip();
  updateMod(S.t);
}

/* ---------------- 导出 ---------------- */

let pollTimer = null;

async function start(force = false) {
  const r = await api('start', { force });
  if (r.ok === false && r.conflict) {
    const yes = confirm('输出文件已存在：\n' + r.output + '\n\n要覆盖它吗？取消 = 自动改名');
    if (yes) return start(true);
    await api('set_output', { path: '' });
    return start(true);
  }
  if (!r.ok) { log('无法开始：' + r.error); return; }
  $('#out-path').textContent = r.output;
  $('#start').disabled = true;
  $('#cancel').disabled = false;
  $('#bar').style.width = '0%';
  log('开始生成…');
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
      $('#cancel').disabled = true;
    if (r.error) { setStatus('渲染失败', 'bad'); log('失败：' + r.error); }
    else { setStatus('渲染完成'); log('输出：' + (r.output || '')); }
  }
}

/* ---------------- 事件绑定 ---------------- */

function bind() {
  const pickFolder = async () => {
    const r = await api('pick', { kind: 'folder' });
    if (!r.ok || !r.path) return;
    setStatus('扫描中…', 'warn');
    const sc = await api('scan', { folder: r.path });
    if (!sc.ok) { setStatus(sc.error, 'bad'); return; }
    S.spec = sc.spec;
    renderAssets();
    log('已扫描：' + sc.folder);
    if (sc.missing.length) log('还缺：' + sc.missing.join('、'));
    scheduleApply(true);
  };
  const body = $('#asset-body');
  const tog = $('#asset-toggle');
  if (tog && body) {
    tog.onclick = () => {
      const hidden = body.classList.toggle('collapsed');
      tog.textContent = hidden ? '展开 ▾' : '收起 ▴';
    };
  }
  $('#pick-folder').onclick = pickFolder;
  const pf2 = $('#pick-folder2');
  if (pf2) pf2.onclick = pickFolder;

  // 模式切换：缺素材时按原版的方式拒绝并说明
  const setMode = async (mode) => {
    if (mode === (S.spec.mode || 'overlay')) return;
    if (mode === 'swap' && !(S.spec.full_shapes && Object.keys(S.spec.full_shapes).length)) {
      log('还不能切到「整图切换」：需要每个口型一张完整立绘（character_a.png 等）');
      setStatus('整图切换缺素材', 'warn');
      return;
    }
    if (mode === 'overlay' && !(S.meta && (S.meta.shapes || []).length)) {
      log('还不能切到「贴嘴模式」：需要 a/i/u/e/o/closed 小嘴图');
      setStatus('贴嘴模式缺口型', 'warn');
      return;
    }
    S.spec.mode = mode;
    await api('set_spec', { patch: { mode } });
    renderAssets();
    scheduleApply(true);
    log('已切换：' + (mode === 'swap' ? '整图切换' : '贴嘴模式'));
  };
  const mo = $('#mode-overlay');
  const ms = $('#mode-swap');
  if (mo) mo.onclick = () => setMode('overlay');
  if (ms) ms.onclick = () => setMode('swap');

  // 嘴部微调
  document.querySelectorAll('.mma-i').forEach((inp) => {
    inp.onchange = () => {
      S.adv[inp.dataset.adv] = inp.value;
      scheduleApply(inp.dataset.adv === 'mouth_rotation');
    };
  });
  const mir = $('#mouth_mirror');
  if (mir) mir.onclick = () => {
    S.adv.mouth_mirror = !S.adv.mouth_mirror;
    mir.setAttribute('aria-checked', String(!!S.adv.mouth_mirror));
    scheduleApply(true);
  };
  const selMouth = $('#btn-select-mouth');
  if (selMouth) selMouth.onclick = () => {
    S.mouthSel = !S.mouthSel;
    const sw = $('#mouthsel');
    if (sw) sw.setAttribute('aria-checked', String(S.mouthSel));
    if (S.mouthSel) { refreshMouthBox(); log('已出现变换框：拖 ✥ 移动，四角缩放，圆点旋转'); }
    else { hideMBox(); api('save_settings'); }
  };
  const msc = $('#btn-mouth-scales');
  if (msc) msc.onclick = openShapes;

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
  $('#cancel').onclick = () => api('cancel');
  $('#open-out').onclick = () => api('open_output');
  $('#play-out').onclick = async () => {
    const r = await api('play_output');
    if (!r.ok) log(r.error || '还没有成片');
  };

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
  S.formats = b.formats || [];
  S.format = b.format || '';
  S.bootModLinks = b.mod_links || [];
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
  bindExtra();
  await prepare();
  S.logAt = 0;
  const qs = new URLSearchParams(location.search);
  if (qs.get('t')) seek(parseFloat(qs.get('t')) || 0);
  if (qs.get('autoplay') === '1') play();
}

boot();


/* ================= 口型覆盖 ================= */

function renderShapes() {
  const box = $('#shape-btns');
  if (!box) return;
  box.innerHTML = '';
  for (const sh of S.shapes) {
    const b = el('button', sh === 'closed' ? 'clay-btn ghost small' : 'clay-btn small',
                 sh === 'closed' ? '闭嘴' : sh);
    b.onclick = () => pushOverride(sh);
    box.appendChild(b);
  }
  if (!S.shapes.length) {
    box.appendChild(el('span', 'hint', '还没有识别到口型素材'));
  }
}

function snapshot() { return JSON.stringify(S.overrides); }

function syncOverrides(list) {
  S.overrides = list || [];
  if (S.meta) S.meta.overrides = S.overrides;
  drawStrip();
  updateInfo();
  requestFrame(true);
  $('#cover-hint').textContent =
    S.overrides.length ? `已有 ${S.overrides.length} 条覆盖` : '改完点「开始生成」即生效';
}

async function pushOverride(shape) {
  const before = snapshot();
  const r = await api('set_override', { t: S.t, shape, hold: S.hold });
  if (!r.ok) { log('覆盖失败：' + (r.error || '')); return; }
  S.undo.push(before);
  if (S.undo.length > 100) S.undo.shift();
  S.redo = [];
  syncOverrides(r.overrides);
  log(`第 ${Math.round(S.t * S.fps)} 帧 → ${shape}${S.hold ? '（保持）' : ''}`);
}

async function doUndo() {
  if (!S.undo.length) return;
  S.redo.push(snapshot());
  const r = await api('set_overrides', { items: JSON.parse(S.undo.pop()) });
  syncOverrides(r.overrides);
}
async function doRedo() {
  if (!S.redo.length) return;
  S.undo.push(snapshot());
  const r = await api('set_overrides', { items: JSON.parse(S.redo.pop()) });
  syncOverrides(r.overrides);
}

async function removeHere() {
  const before = snapshot();
  const r = await api('remove_override', { t: S.t });
  if (!r.ok) { log('这里没有覆盖'); return; }
  S.undo.push(before);
  S.redo = [];
  syncOverrides(r.overrides);
}

function jumpOverride(dir) {
  if (!S.overrides.length) return;
  const ts = S.overrides.map((o) => o.t).sort((a, b) => a - b);
  const eps = 1 / (S.fps * 2);
  let target = null;
  if (dir < 0) {
    for (let i = ts.length - 1; i >= 0; i -= 1) if (ts[i] < S.t - eps) { target = ts[i]; break; }
    if (target == null) target = ts[ts.length - 1];
  } else {
    for (let i = 0; i < ts.length; i += 1) if (ts[i] > S.t + eps) { target = ts[i]; break; }
    if (target == null) target = ts[0];
  }
  pause();
  seek(target);
}

/* ================= 预览上拖嘴巴 ================= */

function hideMBox() {
  const b = $('#mbox');
  if (b) b.classList.add('hidden');
}

async function refreshMouthBox() {
  if (!S.meta || S.mode !== 'overlay' || S.playing || !S.mouthSel) { hideMBox(); return; }
  const img = $('#screen img');
  if (!img || !img.naturalWidth) { hideMBox(); return; }
  const w = S.frameW || img.naturalWidth;
  let r;
  try { r = await api('mouthbox', { t: S.t, w }); } catch (e) { return; }
  if (!r.ok || !r.rect) { hideMBox(); return; }
  // 布局可能刚变过（侧栏长高会把预览挤小），量尺寸放进下一帧，量到的才是最终位置
  requestAnimationFrame(() => placeMouthBox(r));
  setTimeout(() => { if (S.meta) placeMouthBox(r); }, 160);
}

function placeMouthBox(r) {
  if (!S.mouthSel) return;
  const img = $('#screen img');
  if (!img) return;
  const ir = img.getBoundingClientRect();
  const sr = $('#screen').getBoundingClientRect();
  const [cw, ch] = r.canvas;
  const k = Math.min(ir.width / cw, ir.height / ch);
  const ox = ir.left - sr.left + (ir.width - cw * k) / 2;
  const oy = ir.top - sr.top + (ir.height - ch * k) / 2;

  const [cx, cy, bw, bh] = r.rect;
  const rot = Number.isFinite(S.mouthRot) ? S.mouthRot : 0;
  S.mouthBox = { rect: r.rect, canvas: r.canvas, k, ox, oy, rot };

  const box = $('#mbox');
  const bwPx = bw * k, bhPx = bh * k;
  const boxW = Math.max(30, bwPx), boxH = Math.max(26, bhPx);
  let left = ox + (cx - bw / 2) * k - (boxW - bwPx) / 2;
  let top = oy + (cy - bh / 2) * k - (boxH - bhPx) / 2;
  // 嘴巴被拖到画面外时，框沿最近的方向停在边缘：
  // 否则 .screen 的 overflow:hidden 会把它整个裁掉，看起来像"没出框"。
  const pad = 4;
  const maxL = Math.max(pad, sr.width - boxW - pad);
  const maxT = Math.max(pad, sr.height - boxH - pad);
  const clampedL = Math.min(Math.max(left, pad), maxL);
  const clampedT = Math.min(Math.max(top, pad), maxT);
  const off = (r.inside === false) ||
              Math.abs(clampedL - left) > 0.5 || Math.abs(clampedT - top) > 0.5;
  box.style.left = clampedL + 'px';
  box.style.top = clampedT + 'px';
  box.style.width = boxW + 'px';
  box.style.height = boxH + 'px';
  box.classList.toggle('off', !!off);
  if (!!off !== !!S.mouthOff) {
    if (off) setStatus('嘴巴在画面外：拖动这个红框把它拉回脸上', 'warn');
    else setStatus('素材就绪');
  }
  S.mouthOff = !!off;

  const th = rot * Math.PI / 180;
  const c = Math.abs(Math.cos(th)), sn = Math.abs(Math.sin(th));
  const det = c * c - sn * sn;
  let w0 = bw, h0 = bh;
  if (Math.abs(det) > 1e-3) {
    const a = (bw * c - bh * sn) / det;
    const b = (bh * c - bw * sn) / det;
    if (a > 0 && b > 0) { w0 = a; h0 = b; }
  }
  const fr = $('#mframe');
  if (fr) {
    const fw = Math.max(22, w0 * k), fh = Math.max(18, h0 * k);
    fr.style.width = fw + 'px';
    fr.style.height = fh + 'px';
    fr.style.marginLeft = (-fw / 2) + 'px';
    fr.style.marginTop = (-fh / 2) + 'px';
    fr.style.transform = `rotate(${rot}deg)`;
  }
  const ang = $('#mang');
  if (ang) ang.textContent = off ? '画面外' : Math.round(rot) + '°';
  box.classList.remove('hidden');

}

function nudge(dx, dy) {
  if (!dx && !dy) return;
  api('nudge_anchor', { dx, dy }).then(() => requestFrame(true));
}

function nudgeScale(mul) {
  if (!mul || Math.abs(mul - 1) < 1e-4) return;
  api('nudge_mouth', { scale_mul: mul }).then((r) => {
    if (r.ok) { syncMouthInputs(); refreshMouthBox(); commitDrag(400); }
    requestFrame(true);
  });
}

function nudgeRot(deg) {
  if (!deg) return;
  api('nudge_mouth', { rot_delta: deg }).then((r) => {
    if (r.ok) {
      if (typeof r.rotation === 'number') S.mouthRot = r.rotation;
      syncMouthInputs();
      refreshMouthBox();
      commitDrag(400);
    }
    requestFrame(true);
  });
}

function syncMouthInputs() {
  const sc = document.querySelector('[data-key="mouth_scale"]');
  const rt = document.querySelector('[data-key="mouth_rotation"]');
  if (S.adv.mouth_scale != null && sc) sc.value = S.adv.mouth_scale;
  if (S.adv.mouth_rotation != null && rt) rt.value = S.adv.mouth_rotation;
}

function bindMouth() {
  const box = $('#mbox');
  const screen = $('#screen');
  if (!box) return;
  let drag = null;
  let last = null;

  box.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    e.stopPropagation();
    let mode = 'move';
    if (e.target.dataset && e.target.dataset.h) mode = e.target.dataset.h;
    if (e.target.id === 'mrot') mode = 'rot';
    if (e.target.id === 'mgrip') mode = 'move';
    drag = { mode, x0: e.clientX, y0: e.clientY };
    last = { x: e.clientX, y: e.clientY, ang: null, dist: null };
    try { box.setPointerCapture(e.pointerId); } catch (err) { }
  });

  box.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const k = S.mouthBox.k || 1;
    if (drag.mode === 'move') {
      const mx = e.clientX - last.x;
      const my = e.clientY - last.y;
      last.x = e.clientX; last.y = e.clientY;
      const bs = box.style;
      bs.left = (parseFloat(bs.left) + mx) + 'px';
      bs.top = (parseFloat(bs.top) + my) + 'px';
      nudge(mx / k, my / k);
      return;
    }
    const cx = S.mouthBox.ox + S.mouthBox.rect[0] * k;
    const cy = S.mouthBox.oy + S.mouthBox.rect[1] * k;
    if (drag.mode === 'rot') {
      const ang = Math.atan2(e.clientY - cy, e.clientX - cx) * 180 / Math.PI;
      if (last.ang == null) { last.ang = ang; return; }
      let d = ang - last.ang;
      if (d > 180) d -= 360;
      if (d < -180) d += 360;
      last.ang = ang;
      nudgeRot(d);
      return;
    }
    // 四角缩放：按到中心的距离比
    const dist = Math.hypot(e.clientX - cx, e.clientY - cy);
    if (last.dist == null) { last.dist = dist; return; }
    const mul = Math.max(0.94, Math.min(1.06, dist / Math.max(last.dist, 1)));
    last.dist = dist;
    nudgeScale(mul);
  });

  const end = () => {
    if (!drag) return;
    drag = null; last = null;
    commitDrag(60);
    refreshMouthBox();
  };
  box.addEventListener('pointerup', end);
  box.addEventListener('pointercancel', end);

  // 滚轮缩放 / 右键拖动旋转
  box.addEventListener('wheel', (e) => {
    if (!S.mouthSel) return;
    e.preventDefault();
    e.stopPropagation();
    nudgeScale(e.deltaY < 0 ? 1.03 : 1 / 1.03);
  }, { passive: false });

  screen.addEventListener('contextmenu', (e) => {
    if (S.mode === 'overlay') e.preventDefault();
  });
  let rot = null;
  screen.addEventListener('pointerdown', (e) => {
    if (e.button !== 2 || S.mode !== 'overlay') return;
    rot = { ang: null };
  });
  screen.addEventListener('pointermove', (e) => {
    if (!rot) return;
    const ir = $('#screen img').getBoundingClientRect();
    const ang = Math.atan2(e.clientY - ir.top - ir.height / 2,
                           e.clientX - ir.left - ir.width / 2) * 180 / Math.PI;
    if (rot.ang == null) { rot.ang = ang; return; }
    let d = ang - rot.ang;
    if (d > 180) d -= 360;
    if (d < -180) d += 360;
    rot.ang = ang;
    nudgeRot(d);
  });
  screen.addEventListener('pointerup', (e) => {
    if (rot) { rot = null; api('save_settings'); }
  });
}

/* ================= 工程文件 ================= */

async function saveProject() {
  const r = await api('pick', { kind: 'project_save' });
  if (!r.ok || !r.path) return;
  let path = r.path;
  if (!/\.[a-z0-9]+$/i.test(path)) path += '.wtf';
  const s = await api('save_project', { path });
  if (s.ok) log('工程已保存：' + path);
  else log('保存失败：' + (s.error || ''));
}

async function openProject() {
  const r = await api('pick', { kind: 'project' });
  if (!r.ok || !r.path) return;
  const s = await api('open_project', { path: r.path });
  if (!s.ok) { log('打开失败：' + (s.error || '')); return; }
  const b = s.boot;
  S.spec = b.spec || {};
  S.adv = b.advanced || {};
  renderAssets();
  renderParams();
  log('工程已打开：' + r.path);
  await prepare();
}

function bindExtra() {
  $('#hold').onclick = () => {
    S.hold = !S.hold;
    $('#hold').setAttribute('aria-checked', String(S.hold));
  };
  $('#ov-auto').onclick = removeHere;
  $('#ov-prev').onclick = () => jumpOverride(-1);
  $('#ov-next').onclick = () => jumpOverride(1);
  $('#ov-clear').onclick = async () => {
    if (!S.overrides.length) return;
    S.undo.push(snapshot()); S.redo = [];
    const r = await api('clear_overrides');
    syncOverrides(r.overrides);
  };
  $('#undo').onclick = doUndo;
  $('#redo').onclick = doRedo;
  $('#proj-save').onclick = saveProject;
  $('#proj-open').onclick = openProject;
  $('#btn-tracks').onclick = openTracks;
  $('#btn-shapes').onclick = openShapes;
  $('#btn-modmap').onclick = openModMap;
  $('#preset-import').onclick = async () => {
    const r = await api('pick', { kind: 'preset' });
    if (!r.ok || !r.path) return;
    const im = await api('import_preset', { path: r.path });
    if (!im.ok) { log(im.error); return; }
    const p = await api('presets');
    fillPresets(p.names);
    log('预设已导入');
  };
  $('#preset-del').onclick = async () => {
    const name = $('#preset').value;
    if (!name) { log('先在下拉里选一个预设'); return; }
    if (!confirm('删除预设「' + name + '」？')) return;
    const r = await api('delete_preset', { name });
    if (!r.ok) { log(r.error); return; }
    const p = await api('presets');
    fillPresets(p.names);
    log('已删除：' + name);
  };
  bindMouth();
  bindChar();
  bindBg();
  bindDrop();
  $('#mouthsel').onclick = () => {
    S.mouthSel = !S.mouthSel;
    if (S.mouthSel) {                   // 三个模式互斥，避免框叠在一起点不到
      if (S.charSel) {
        S.charSel = false;
        $('#charsel').setAttribute('aria-checked', 'false');
        hideCBox();
      }
      if (S.bgSel) {
        S.bgSel = false;
        $('#bgsel').setAttribute('aria-checked', 'false');
        setBgPanning(false);
      }
    }
    $('#mouthsel').setAttribute('aria-checked', String(S.mouthSel));
    if (S.mouthSel) refreshMouthBox(); else { hideMBox(); api('save_settings'); }
  };
  $('#bgsel').onclick = () => {
    S.bgSel = !S.bgSel;
    if (S.bgSel) {
      if (S.charSel) {
        S.charSel = false;
        $('#charsel').setAttribute('aria-checked', 'false');
        hideCBox();
      }
      if (S.mouthSel) {
        S.mouthSel = false;
        $('#mouthsel').setAttribute('aria-checked', 'false');
        hideMBox();
      }
      log('在预览上拖动 = 移动背景，滚轮 = 缩放背景');
    } else { api('save_settings'); }
    $('#bgsel').setAttribute('aria-checked', String(S.bgSel));
    setBgPanning(S.bgSel);
  };
  $('#bg-shrink').onclick = () => scaleBg(1 / 1.06);
  $('#bg-grow').onclick = () => scaleBg(1.06);
  $('#bg-reset').onclick = async () => {
    await api('reset_bg');
    S.adv.bg_dx = '0'; S.adv.bg_dy = '0'; S.adv.bg_scale = '100';
    syncBgInputs();
    commitDrag(0);
    requestFrame(true);
    log('背景已居中并铺满');
  };
  $('#charsel').onclick = () => {
    S.charSel = !S.charSel;
    if (S.charSel) {
      if (S.mouthSel) {
        S.mouthSel = false;
        $('#mouthsel').setAttribute('aria-checked', 'false');
        hideMBox();
      }
      if (S.bgSel) {
        S.bgSel = false;
        $('#bgsel').setAttribute('aria-checked', 'false');
        setBgPanning(false);
      }
    }
    $('#charsel').setAttribute('aria-checked', String(S.charSel));
    if (S.charSel) {
      refreshCharBox();
      log('拖动立绘框移动位置，四角/滚轮缩放');
    } else { hideCBox(); api('save_settings'); }
  };
  $('#c-shrink').onclick = () => scaleChar(1 / 1.05);
  $('#c-grow').onclick = () => scaleChar(1.05);
  $('#c-reset').onclick = () => {
    S.adv.char_dx = '0';
    S.adv.char_dy = '0';
    scheduleApply(true);
    log('立绘已回到画布中央');
    setTimeout(refreshCharBox, 600);
  };
  $('#m-shrink').onclick = () => nudgeScale(1 / 1.05);
  $('#m-grow').onclick = () => nudgeScale(1.05);
  $('#m-rotl').onclick = () => nudgeRot(-5);
  $('#m-rotr').onclick = () => nudgeRot(5);
  $('#m-reset').onclick = async () => {
    const cur = Number(S.mouthRot) || 0;
    if (cur) await nudgeRot(-cur);
    api('save_settings');
  };
  window.addEventListener('keydown', (e) => {
    if (e.target && /input|select|textarea/i.test(e.target.tagName)) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      if (e.shiftKey) doRedo(); else doUndo();
    }
    if (e.key === ' ') { e.preventDefault(); if (S.playing) pause(); else play(); }
  });
}

/* ================= 弹窗系统 ================= */

function modal(title, sub, buildBody, onOk, okText = '确定') {
  const mask = el('div', 'mask');
  const box = el('div', 'modal');
  const h = el('h3', null, title);
  const s = el('div', 'sub', sub || '');
  const body = el('div', 'body');
  const foot = el('div', 'foot');
  const cancel = el('button', 'clay-btn ghost small', '取消');
  const ok = el('button', 'clay-btn small', okText);
  foot.append(cancel, ok);
  box.append(h, s, body, foot);
  mask.appendChild(box);
  document.body.appendChild(mask);
  buildBody(body);
  const close = () => mask.remove();
  cancel.onclick = close;
  mask.onclick = (e) => { if (e.target === mask) close(); };
  ok.onclick = async () => {
    ok.disabled = true;
    try { await onOk(); close(); } catch (e) { log('操作失败：' + e); ok.disabled = false; }
  };
  return { close, body };
}

/* ================= 预览扩展信息 ================= */

function applyMetaExtras(m) {
  S.hasAudio = !!m.has_audio;
  const au = $('#au');
  if (au) {
    if (S.hasAudio) {
      if (!au.src || au.dataset.key !== String(m.audio_key || m.duration)) {
        au.dataset.key = String(m.audio_key || m.duration);
        au.src = '/api/audio?v=' + Date.now();
      }
    } else {
      au.removeAttribute('src');
    }
  }
  const sc = $('#screen');
  if (sc && m.canvas) {
    sc.style.aspectRatio = `${m.canvas[0]} / ${m.canvas[1]}`;
    S.lastFrameT = -1;
  }
  const tr = $('#btn-tracks');
  if (tr) {
    tr.disabled = !(m.tracks && m.tracks.length > 1);
    tr.textContent = m.tracks && m.tracks.length > 1
      ? `轨道（${m.track_index + 1}/${m.tracks.length}）…` : '轨道…';
  }
  if (m.demo) {
    setStatus('演示模式：没有乐谱，口型循环', 'warn');
    $('#start').disabled = true;
      $('#cover-hint').textContent = '演示模式不支持帧覆盖';
  } else {
    setStatus('素材就绪');
    $('#start').disabled = false;
    }
  if (m.demo !== S.demoOld) {
    S.demoOld = m.demo;
    requestFrame(true);
  }
}

/* ================= 轨道选择 ================= */

function openTracks() {
  if (!S.meta || !S.meta.tracks || S.meta.tracks.length < 2) {
    log('这个工程只有一条轨道，不用选');
    return;
  }
  let picked = S.meta.track_index || 0;
  modal('选择轨道', '音符最多、歌词种类最多的通常是主唱；伴奏轨一般只有一两种歌词。',
    (body) => {
      S.meta.tracks.forEach((t) => {
        const item = el('div', 'track-item' + (t.index === picked ? ' on' : ''));
        const radio = el('div', null, t.index === picked ? '●' : '○');
        const mid = el('div');
        mid.append(el('div', null, `${t.index + 1}. ${t.name}`),
                   el('div', 'meta',
                      `${t.singer || '无音色'} · ${t.notes} 音符 · ${t.duration}s` +
                      ` · 力度 ${t.dynamics} 点${t.muted ? ' · 已静音' : ''}`));
        const tag = el('div', 'hint', t.notes > 200 ? '推荐' : '');
        item.append(radio, mid, tag);
        item.onclick = () => {
          picked = t.index;
          [...body.children].forEach((c) => {
            c.classList.remove('on');
            c.firstChild.textContent = '○';
          });
          item.classList.add('on');
          radio.textContent = '●';
        };
        body.appendChild(item);
      });
    },
    async () => {
      await api('set_track', { index: picked });
      const b = await api('boot');
      S.spec = b.spec;
      renderAssets();
      await prepare();
      log('已切换到轨道 ' + (picked + 1));
    }, '用这条轨道');
}

/* ================= 参数映射表 ================= */

const MOD_SRC = [['velocity', '音符力度'], ['dynamics', '力度'], ['loudness', '响度'],
                 ['pitch', '音高'], ['opening', '口型开合'], ['tension', '张力'],
                 ['breathiness', '气声'], ['accent', '重音'], ['pitchBend', '弯音']];

function openModMap() {
  const cur = (S.bootModLinks && S.bootModLinks.length) ? S.bootModLinks
    : (S.adv.mod_links ? JSON.parse(S.adv.mod_links) : []);
  let links = JSON.parse(JSON.stringify(cur));
  const params = (S.meta && S.meta.params) || [];
  const srcOpts = MOD_SRC.slice();
  params.forEach((p) => {
    if (!srcOpts.some((x) => x[0] === p)) srcOpts.push([p, SRC_LABEL[p] || p]);
  });

  modal('参数映射', '把工程里的参数映射到动画通道。幅度 0.5 ≈ 最强时放大 50%；1.0 ≈ 放大 100%。',
    (body) => {
      const list = el('div', 'body');
      const draw = () => {
        list.innerHTML = '';
        const head = el('div', 'row head');
        head.append(el('div', null, '源参数'), el('div', null, '目标通道'),
                    el('div', null, '幅度'), el('div', null, ''));
        list.appendChild(head);
        links.forEach((lk, i) => {
          const row = el('div', 'row');
          const s1 = el('select', 'clay-input');
          srcOpts.forEach(([v, t]) => {
            const o = el('option', null, t); o.value = v; s1.appendChild(o);
          });
          s1.value = lk.src;
          s1.onchange = () => { lk.src = s1.value; };
          const s2 = el('select', 'clay-input');
          Object.entries(TARGET_LABEL).forEach(([v, t]) => {
            const o = el('option', null, t); o.value = v; s2.appendChild(o);
          });
          s2.value = lk.target;
          s2.onchange = () => { lk.target = s2.value; };
          const g = el('input', 'clay-input');
          g.value = lk.gain;
          g.inputMode = 'decimal';
          g.onchange = () => { lk.gain = Number(g.value) || 0; };
          const del = el('button', 'clay-btn ghost small', '✕');
          del.onclick = () => { links.splice(i, 1); draw(); };
          row.append(s1, s2, g, del);
          list.appendChild(row);
        });
        const add = el('button', 'clay-btn ghost small', '+ 添加映射');
        add.onclick = () => { links.push({ src: 'velocity', target: 'bounce', gain: 0.5 }); draw(); };
        list.appendChild(add);
      };
      draw();
      body.appendChild(list);
    },
    async () => {
      const r = await api('set_mod_links', { links });
      S.bootModLinks = r.links;
      await api('save_settings');
      await prepare();
      log('参数映射已更新：' + (r.links.length ? r.links.length + ' 条' : '无'));
    });
}

/* ================= 口型管理（自定义 + 逐口型大小） ================= */

async function openShapes() {
  const info = await api('custom_shapes');
  const custom = info.shapes || {};
  const scales = info.scales || {};
  const auto = info.auto || [];
  let pending = JSON.parse(JSON.stringify(custom));
  let newScales = Object.assign({}, scales);
  let added = {};

  modal('口型管理', '自定义口型可以任意命名，之后会出现在覆盖按钮里；逐口型大小用于不同原图尺寸差很多的情况。',
    (body) => {
      const sec1 = el('div');
      sec1.append(el('div', 'side-title', '自定义口型'));
      const drawList = () => {
        [...sec1.querySelectorAll('.shape-grid')].forEach((n) => n.remove());
        const grid = el('div', 'shape-grid');
        Object.keys(pending).forEach((name) => {
          const chip = el('div', 'clay-btn ghost small');
          chip.style.display = 'flex';
          chip.style.gap = '8px';
          chip.append(el('span', null, name));
          const del = el('span', null, '✕');
          del.style.cursor = 'pointer';
          del.onclick = () => { delete pending[name]; drawList(); };
          chip.appendChild(del);
          grid.appendChild(chip);
        });
        if (!Object.keys(pending).length) grid.appendChild(el('span', 'hint', '还没有自定义口型'));
        sec1.appendChild(grid);
      };
      drawList();
      const form = el('div', 'row');
      form.style.gridTemplateColumns = '1fr 110px 1fr';
      const nm = el('input', 'clay-input');
      nm.placeholder = '名称（如 微笑 / wink）';
      const pickBtn = el('button', 'clay-btn ghost small', '选图片…');
      const pathLbl = el('span', 'hint', '未选择');
      let chosen = '';
      pickBtn.onclick = async () => {
        const r = await api('pick', { kind: 'mouth' });
        if (!r.ok || !r.path) return;
        chosen = r.path;
        pathLbl.textContent = shortPath(chosen);
      };
      pickBtn.style.gridColumn = '1 / 2';
      form.append(nm, pickBtn, pathLbl);
      sec1.appendChild(form);
      const addBtn = el('button', 'clay-btn ghost small', '+ 添加');
      addBtn.onclick = async () => {
        if (!nm.value.trim() || !chosen) { log('名称和图片都要有'); return; }
        const r = await api('add_custom_shape', { name: nm.value.trim(), path: chosen });
        if (r.ok) {
          pending = r.shapes;
          added[nm.value.trim()] = true;
          nm.value = '';
          chosen = '';
          pathLbl.textContent = '未选择';
          drawList();
        }
      };
      sec1.appendChild(addBtn);

      const sec2 = el('div');
      sec2.append(el('div', 'side-title', '逐口型大小（1.0 = 原样）'));
      const grid2 = el('div', 'shape-grid');
      auto.forEach((sh) => {
        const cell = el('div', 'field');
        cell.style.width = '104px';
        const lab = el('label', null, sh === 'closed' ? '闭嘴' : sh);
        const inp = el('input', 'clay-input');
        inp.value = newScales[sh] ?? '';
        inp.placeholder = '1.0';
        inp.onchange = () => {
          const v = Number(inp.value);
          if (!v || Math.abs(v - 1) < 1e-6) delete newScales[sh];
          else newScales[sh] = v;
        };
        cell.append(lab, inp);
        grid2.appendChild(cell);
      });
      sec2.appendChild(grid2);

      body.append(sec1, sec2);
    },
    async () => {
      await api('set_mouth_scales', { scales: newScales });
      await api('save_settings');
      await prepare();
      log('口型设置已更新');
    });
}

/* ================= 拖拽 / 粘贴导入 ================= */

const EXT_KIND = {
  '.png': 'image', '.jpg': 'image', '.jpeg': 'image', '.webp': 'image', '.bmp': 'image',
  '.mid': 'midi', '.midi': 'midi', '.svp': 'midi', '.vpr': 'midi',
  '.vsqx': 'midi', '.vsq': 'midi', '.ust': 'midi', '.ustx': 'midi',
  '.wav': 'audio', '.mp3': 'audio', '.flac': 'audio', '.ogg': 'audio', '.m4a': 'audio',
  '.srt': 'subtitle', '.vtt': 'subtitle', '.lrc': 'subtitle',
};

function readB64(file) {
  return new Promise((res, rej) => {
    const fr = new FileReader();
    fr.onload = () => res(String(fr.result));
    fr.onerror = rej;
    fr.readAsDataURL(file);
  });
}

/* 大文件走二进制流上传（wav 动辄几十上百 MB，base64 会顶爆内存） */
function uploadFile(file) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    const url = '/api/upload?name=' + encodeURIComponent(file.name);
    xhr.open('POST', url, true);
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.setRequestHeader('X-Filename', btoa(unescape(encodeURIComponent(file.name))));
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round(e.loaded / e.total * 100);
      if (pct !== uploadFile._last) {
        uploadFile._last = pct;
        setStatus(`导入 ${file.name} ${pct}%`, 'warn');
      }
    };
    xhr.onload = () => {
      uploadFile._last = -1;
      try { resolve(JSON.parse(xhr.responseText)); }
      catch (e) { resolve({ ok: false, error: '服务返回异常' }); }
    };
    xhr.onerror = () => resolve({ ok: false, error: '上传中断' });
    xhr.send(file);
  });
}

async function handleDrop(files) {
  if (!files || !files.length) return;
  if (files.length === 1 && files[0].webkitRelativePath !== undefined &&
      files[0].webkitRelativePath !== '') {
    log('拖文件夹在浏览器壳里拿不到完整路径，请点「选择项目文件夹」');
    return;
  }
  for (const f of files) {
    const ext = ('.' + (f.name.split('.').pop() || '')).toLowerCase();
    const kind = EXT_KIND[ext];
    if (!kind) { log('不认识的文件：' + f.name); continue; }
    log('导入 ' + f.name + `（${(f.size / 1048576).toFixed(1)} MB）…`);
    const up = await uploadFile(f);
    if (!up.ok) { log('导入失败：' + (up.error || '')); setStatus('导入失败', 'bad'); continue; }
    setStatus('素材就绪');
    if (kind === 'image') {
      const stem = f.name.replace(/\.[^.]+$/, '');
      // ① 预览帧（浏览器拖预览图产生的 frame.jpg）：直接拒绝，别动任何槽位
      if (/^frame$/i.test(stem)) {
        log('忽略：这是预览画面，不是素材文件');
        continue;
      }
      // ② 嘴零件（a1 / E2 / 闭嘴）：只登记口型文件夹，绝不占立绘
      if (/^(a|i|u|e|o|closed|闭嘴|闭口)[0-9]*$/i.test(stem)) {
        await setAsset('mouth', up.path);
        log('已作为口型零件导入（使用所在文件夹的全部口型）');
        continue;
      }
      // ③ 其余按命名找整组（睁眼/闭眼 + 张嘴a/i/u/e/o）
      const g = await api('apply_group', { path: up.path });
      if (g.ok === false) { log(g.error || '导入失败'); continue; }
      if (g.mouth_only) {
        await setAsset('mouth', up.path);
        log('已作为口型零件导入');
        continue;
      }
      if (g.grouped) {
        S.spec = g.spec;
        renderAssets();
        scheduleApply(true);
        log('已按命名自动补齐整组：' + f.name);
      } else {
        await setAsset('character', up.path);
        log('已作为立绘导入，并自动配对同目录素材');
      }
    } else if (kind === 'midi') {
      await setAsset('midi', up.path);
    } else if (kind === 'audio') {
      await setAsset('audio', up.path);
    } else if (kind === 'subtitle') {
      await setAsset('subtitle', up.path);
    }
  }
}

function bindDrop() {
  // 拖预览图 / 拖嘴巴框时，浏览器会起一次原生拖拽；松手就变成 drop 事件，
  // dataTransfer.files 里是那张预览帧（frame.jpg），会被当成素材导入。
  document.addEventListener('dragstart', (e) => {
    const t = e.target;
    const inside = t && t.closest && (t.closest('#screen') || t.closest('#mbox'));
    S.innerDrag = !!inside;
    if (inside) e.preventDefault();
  });
  document.addEventListener('dragend', () => {
    setTimeout(() => { S.innerDrag = false; }, 0);
  });
  document.addEventListener('dragover', (e) => {
    e.preventDefault();
    document.body.classList.add('dragging');
  });
  document.addEventListener('dragleave', (e) => {
    if (e.relatedTarget === null) document.body.classList.remove('dragging');
  });
  document.addEventListener('drop', (e) => {
    e.preventDefault();
    document.body.classList.remove('dragging');
    const dt = e.dataTransfer;
    // 只认"从窗口外拖进来的文件"：内部拖拽、页面内 HTML/URL 一律忽略
    const types = dt ? Array.from(dt.types || []) : [];
    const fromPage = S.innerDrag || types.includes('text/html') ||
                     types.includes('text/uri-list') || types.includes('text/plain');
    if (fromPage && !types.includes('Files')) return;
    if (S.innerDrag) { S.innerDrag = false; log('忽略：这是预览画面，不是要导入的文件'); return; }
    const items = dt ? dt.files : null;
    if (!items || !items.length) return;
    handleDrop(items);
  });
}


/* ================= 预览上拖立绘 ================= */

function hideCBox() {
  const b = $('#cbox');
  if (b) b.classList.add('hidden');
}

async function refreshCharBox() {
  if (!S.meta || S.playing || !S.charSel) { hideCBox(); return; }
  const img = $('#screen img');
  if (!img || !img.naturalWidth) { hideCBox(); return; }
  const w = S.frameW || img.naturalWidth;
  let r;
  try { r = await api('charbox', { t: S.t, w }); } catch (e) { return; }
  if (!r.ok || !r.rect) { hideCBox(); return; }
  requestAnimationFrame(() => placeCharBox(r));
  setTimeout(() => { if (S.meta) placeCharBox(r); }, 160);
}

function placeCharBox(r) {
  if (!S.charSel) return;
  const img = $('#screen img');
  if (!img) return;
  const ir = img.getBoundingClientRect();
  const sr = $('#screen').getBoundingClientRect();
  const [cw, ch] = r.canvas;
  const k = Math.min(ir.width / cw, ir.height / ch);
  const ox = ir.left - sr.left + (ir.width - cw * k) / 2;
  const oy = ir.top - sr.top + (ir.height - ch * k) / 2;
  const [cx, cy, bw, bh] = r.rect;
  S.charBox = { rect: r.rect, canvas: r.canvas, k, ox, oy };
  const box = $('#cbox');
  box.style.left = (ox + (cx - bw / 2) * k) + 'px';
  box.style.top = (oy + (cy - bh / 2) * k) + 'px';
  box.style.width = Math.max(20, bw * k) + 'px';
  box.style.height = Math.max(20, bh * k) + 'px';
  box.classList.remove('hidden');
  syncCharInputs(r);
}

function syncCharInputs() {
  const dx = document.querySelector('[data-key="char_dx"]');
  const dy = document.querySelector('[data-key="char_dy"]');
  const sc = document.querySelector('[data-key="char_scale"]');
  if (dx) dx.value = S.adv.char_dx ?? '';
  if (dy) dy.value = S.adv.char_dy ?? '';
  if (sc) sc.value = S.adv.char_scale ?? '';
}

function nudgeChar(dx, dy) {
  if (!dx && !dy) return;
  api('nudge_char', { dx, dy }).then((r) => {
    if (r.ok) { S.adv.char_dx = r.dx.toFixed ? r.dx.toFixed(1) : String(r.dx);
                S.adv.char_dy = r.dy.toFixed ? r.dy.toFixed(1) : String(r.dy);
                syncCharInputs(); }
  });
}

function scaleChar(mul) {
  if (!mul || Math.abs(mul - 1) < 1e-4) return;
  api('scale_char', { mul }).then((r) => {
    if (r.ok) { S.adv.char_scale = String(r.scale); syncCharInputs(); }
    requestFrame(true);
    commitDrag(400);
    setTimeout(refreshCharBox, 150);
  });
}

function setBgPanning(on) {
  const sc = $('#screen');
  if (sc) sc.classList.toggle('panning', !!on);
}

/* 拖动/滚轮期间的值只存在后端内存里（DRAG），松手或停手 260ms 后一次性提交，
   否则每动一下都会触发整套素材重解析，手感从 60fps 掉到 5fps。 */
let dragCommitTimer = null;
function commitDrag(delay = 260) {
  clearTimeout(dragCommitTimer);
  dragCommitTimer = setTimeout(async () => {
    const r = await api('commit_drag');
    if (!r || !r.ok) return;
    const a = r.advanced || {};
    Object.keys(a).forEach((k) => {
      if (a[k] != null) S.adv[k] = String(a[k]);
    });
    syncCharInputs();
    syncBgInputs();
    syncMouthInputs();
    api('save_settings');
    S.lastFrameT = -1;
    requestFrame(true);
  }, delay);
}

function syncBgInputs() {
  const dx = document.querySelector('[data-key="bg_dx"]');
  const dy = document.querySelector('[data-key="bg_dy"]');
  const sc = document.querySelector('[data-key="bg_scale"]');
  if (dx) dx.value = S.adv.bg_dx ?? '0';
  if (dy) dy.value = S.adv.bg_dy ?? '0';
  if (sc) sc.value = S.adv.bg_scale ?? '100';
}

function nudgeBg(dx, dy) {
  if (!dx && !dy) return;
  api('nudge_bg', { dx, dy }).then((r) => {
    if (!r.ok) return;
    S.adv.bg_dx = Number(r.dx).toFixed(1);
    S.adv.bg_dy = Number(r.dy).toFixed(1);
    syncBgInputs();
  });
}

function scaleBg(mul) {
  if (!mul || Math.abs(mul - 1) < 1e-4) return;
  api('scale_bg', { mul }).then((r) => {
    if (!r.ok) return;
    S.adv.bg_scale = String(Math.round(r.scale));
    syncBgInputs();
    requestFrame(true);
    commitDrag(400);
  });
}

/* 背景拖动：在预览画面上直接按住拖（只改背景，不动立绘） */
function bindBg() {
  const screen = $('#screen');
  if (!screen) return;
  let drag = null, last = null;

  screen.addEventListener('pointerdown', (e) => {
    if (!S.bgSel) return;
    if (e.target.closest && (e.target.closest('#mbox') || e.target.closest('#cbox'))) return;
    e.preventDefault();
    drag = true;
    last = { x: e.clientX, y: e.clientY };
    try { screen.setPointerCapture(e.pointerId); } catch (err) { }
  });

  screen.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const mx = e.clientX - last.x;
    const my = e.clientY - last.y;
    last.x = e.clientX; last.y = e.clientY;
    const k = S.frameK || 1;
    nudgeBg(mx / k, my / k);
    requestFrame(true);
  });

  const end = () => {
    if (!drag) return;
    drag = null; last = null;
    commitDrag(60);
    requestFrame(true);
  };
  screen.addEventListener('pointerup', end);
  screen.addEventListener('pointercancel', end);

  screen.addEventListener('wheel', (e) => {
    if (!S.bgSel) return;
    e.preventDefault();
    scaleBg(e.deltaY < 0 ? 1.06 : 1 / 1.06);
  }, { passive: false });
}

function bindChar() {
  const box = $('#cbox');
  const screen = $('#screen');
  if (!box || !screen) return;
  let drag = null, last = null, center = null;

  box.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    e.stopPropagation();
    let mode = 'move';
    if (e.target.dataset && e.target.dataset.h) mode = e.target.dataset.h;
    if (e.target.id === 'cgrip') mode = 'move';
    drag = { mode };
    last = { x: e.clientX, y: e.clientY, dist: null };
    const k = (S.charBox && S.charBox.k) || 1;
    const r = (S.charBox && S.charBox.rect) || [0, 0, 1, 1];
    center = { x: S.charBox.ox + r[0] * k, y: S.charBox.oy + r[1] * k };
    try { box.setPointerCapture(e.pointerId); } catch (err) { }
  });

  box.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const k = (S.charBox && S.charBox.k) || 1;
    if (drag.mode === 'move') {
      const mx = e.clientX - last.x;
      const my = e.clientY - last.y;
      last.x = e.clientX; last.y = e.clientY;
      box.style.left = (parseFloat(box.style.left) + mx) + 'px';
      box.style.top = (parseFloat(box.style.top) + my) + 'px';
      nudgeChar(mx / k, my / k);
      requestFrame(true);
      return;
    }
    const dist = Math.hypot(e.clientX - center.x, e.clientY - center.y);
    if (last.dist == null) { last.dist = dist; return; }
    const mul = Math.max(0.94, Math.min(1.06, dist / Math.max(last.dist, 1)));
    last.dist = dist;
    scaleChar(mul);
  });

  const end = () => {
    if (!drag) return;
    drag = null; last = null;
    commitDrag(60);
    refreshCharBox();
  };
  box.addEventListener('pointerup', end);
  box.addEventListener('pointercancel', end);

  box.addEventListener('wheel', (e) => {
    if (!S.charSel) return;
    e.preventDefault();
    e.stopPropagation();
    scaleChar(e.deltaY < 0 ? 1.04 : 1 / 1.04);
  }, { passive: false });
}
