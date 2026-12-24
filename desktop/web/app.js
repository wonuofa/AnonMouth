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
  notes: [], eyeOverrides: [], noteSel: null, textPhrase: 0,
  view: { t0: 0, t1: 0, vzoom: 1, vcenter: null },    // 卷帘视窗；t1<=t0 表示全曲
};

let BACKEND_DEAD = false;
async function api(fn, args = {}) {
  if (BACKEND_DEAD) return { ok: false, error: '后台已断开' };
  let r;
  try {
    r = await fetch('/api/call', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fn, args }),
    });
  } catch (e) {
    backendGone();
    return { ok: false, error: '后台已断开' };
  }
  if (!r.ok) {
    // HTTP 4xx/5xx 只说明「这次接口调用抛错了」，后端进程本身还活着：
    // 把后端返回的 error 原样透出，绝不能置 BACKEND_DEAD 把整个界面锁死
    // （以前一次 500 就永久显示「后台已断开」、所有按钮禁用，只能重开）。
    try {
      const j = await r.json();
      if (j && typeof j === 'object') {
        return Object.assign({ ok: false }, j, { ok: false });
      }
    } catch (e) { }
    return { ok: false, error: '后台返回 ' + r.status };
  }
  try {
    return await r.json();
  } catch (e) {
    backendGone();
    return { ok: false, error: '后台返回异常' };
  }
}

/* 后端进程没了（启动器窗口被关、或渲染中进程被杀）：界面不能一直装死 */
function backendGone() {
  if (BACKEND_DEAD) return;
  BACKEND_DEAD = true;
  const st = document.querySelector('#status');
  if (st) {
    st.textContent = '后台已断开：请重开「AnonMouth.exe」';
    st.className = 'status-pill bad';
  }
  const last = document.querySelector('#log-last');
  if (last) last.textContent = '后台服务已退出（启动器窗口可能被关掉了）。渲染不会继续，请重开启动器。';
  const box = document.querySelector('#log');
  if (box) box.textContent += '\n⚠ 后台服务已退出。请关闭本窗口，重新运行「AnonMouth.exe」。';
  try { document.querySelectorAll('.clay-btn').forEach((b) => { b.disabled = true; }); } catch (e) { }
  try { if (S.tickTimer) { clearInterval(S.tickTimer); S.tickTimer = null; } } catch (e) { }
  try { if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; } } catch (e) { }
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
  if (S.meta && S.meta.source === 'text') bits.push('✓台词');
  else if (nt) bits.push(`✓乐谱${nt}轨`);
  else if (S.spec.midi) bits.push('✓乐谱');
  else if (S.spec.subtitle) bits.push('✓字幕');
  else bits.push('✗台词/乐谱');
  if (S.spec.audio) bits.push('✓音频');
  sum.textContent = bits.join(' ');
}

function baseName(p) {
  if (!p) return '';
  const parts = String(p).split(/[\\/]/);
  return parts[parts.length - 1] || p;
}

function shortPath(p) {
  return baseName(p);
}

/* 调系统文件对话框；没选到东西一定要说出来，别让用户以为按钮坏了 */
async function pickPath(kind) {
  const r = await api('pick', { kind });
  if (r && r.ok && r.path) return r.path;
  if (r && r.error) { log('打开选择框失败：' + r.error); return null; }
  log('没选到文件。如果对话框没弹出来，多半是被窗口挡住了：'
      + '再点一次「选择...」，或者按 Alt+Tab 找一下「选择文件」那个窗口');
  return null;
}

function renderAssets() {
  const box = $('#asset-rows');
  if (!box) return;  box.innerHTML = '';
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
      const p = await pickPath(key);
      if (!p) return;
      await setAsset(key, p);
      log(`已选择${label}：` + baseName(p));
    };
    if (key === 'mouth') {
      // 口型是一整个文件夹的事，直接选目录比"选某一张图再反推父目录"清楚
      const dirBtn = el('button', 'clay-btn ghost small', '文件夹…');
      dirBtn.title = '直接选装 a/i/u/e/o 的那个文件夹';
      dirBtn.onclick = async () => {
        const p = await pickPath('folder');
        if (!p) return;
        await setAsset('mouth', p);
        log('口型文件夹：' + baseName(p));
      };
      ops.appendChild(dirBtn);
    }
    ops.appendChild(pick);

    const clr = el('button', 'clay-btn ghost small', '✕');
    clr.title = '清除';
    clr.onclick = () => setAsset(key, '');
    ops.appendChild(clr);

    if (ops.children.length >= 3) row.classList.add('ops2');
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
  renderTextRow();
  syncCanvasButtons();
  syncMouthExportBtn();
}

const CANVAS_PRESETS = {
  auto: ['0', '0'],
  portrait: ['1080', '1920'],
  landscape: ['1920', '1080'],
};

function syncCanvasButtons() {
  const cw = String(S.adv.canvas_w ?? '0').trim() || '0';
  const ch = String(S.adv.canvas_h ?? '0').trim() || '0';
  const cur = (cw === '0' && ch === '0') ? 'auto'
    : (cw === '1080' && ch === '1920') ? 'portrait'
    : (cw === '1920' && ch === '1080') ? 'landscape' : 'custom';
  document.querySelectorAll('[data-canvas]').forEach((b) => {
    b.classList.toggle('on', b.dataset.canvas === cur);
  });
}

function setCanvasPreset(kind) {
  const v = CANVAS_PRESETS[kind];
  if (!v) return;
  S.adv.canvas_w = v[0];
  S.adv.canvas_h = v[1];
  const a = document.querySelector('[data-key="canvas_w"]');
  const b = document.querySelector('[data-key="canvas_h"]');
  if (a) a.value = v[0];
  if (b) b.value = v[1];
  syncCanvasButtons();
  scheduleApply(true);
  log(kind === 'auto' ? '画幅：跟随立绘'
    : (kind === 'portrait' ? '画幅：竖屏 1080×1920' : '画幅：横屏 1920×1080'));
}

/* 只导出嘴：只有真的有口型素材（贴嘴模式的 a/i/u/e/o 小图）时按钮才可用 */
function syncMouthExportBtn() {
  const btn = $('#mouth-export');
  if (!btn) return;
  const meta = S.meta || null;
  const mode = (meta && meta.mode) || S.spec.mode || 'overlay';
  const n = (meta && meta.shapes) ? meta.shapes.length : 0;
  const ok = !!(meta && mode !== 'swap' && n > 0);
  btn.disabled = !ok;
  let why;
  if (ok) why = '只导出嘴巴这一层的动画（透明底 / 绿幕），给 AE / 剪映 / PR 合成';
  else if (mode === 'swap') why = '当前是整图切换：嘴和身体在同一张图里，导出不了单独的嘴；先切回「① 贴嘴模式」';
  else if (!S.spec.character) why = '需要立绘 + 口型素材才能启用「只导出嘴」';
  else why = '还没有口型素材：先导入贴嘴模式的口型小图（a/i/u/e/o/闭嘴）才能启用「只导出嘴」';
  btn.title = why;
}

function renderTextRow() {
  const sum = $('#text-sum');
  const sw = $('#text-mode-sw');
  if (!sum) return;
  const txt = (S.spec.lyrics_text || '').trim();
  const on = !!S.spec.text_mode && !!txt;
  if (!txt) {
    sum.textContent = '未输入';
    sum.classList.add('empty');
    sum.title = '';
  } else {
    const rawLines = txt.split(/\r?\n/).filter((x) => x.trim()).length;
    const ti = (S.meta && S.meta.source === 'text' && S.meta.text_info) || null;
    // 一句长台词会被自动按句末标点断成多句，这里以后端的实际句数为准
    const lines = (ti && ti.phrases) ? ti.phrases : rawLines;
    sum.textContent = `${lines}句` + (ti ? `·${ti.syllables}音` : '') + (on ? '' : '（关）');
    sum.classList.remove('empty');
    sum.title = txt.slice(0, 300);
  }
  if (sw) sw.setAttribute('aria-checked', String(on));
  const row = $('#text-row');
  const noScore = !S.spec.midi && !S.spec.subtitle;
  if (row) {
    row.classList.toggle('on', on);
    row.classList.toggle('primary', noScore);   // 没乐谱/字幕时，台词文本就是主入口
  }
  const rec = $('#text-rec');
  if (rec) rec.hidden = !noScore;
}

function openTextEdit() {
  let text = S.spec.lyrics_text || '';
  let ta = null, stat = null, timer = null;
  const refresh = async () => {
    if (!stat) return;
    if (!text.trim()) { stat.textContent = '还没有内容'; return; }
    const r = await api('text_preview', { text });
    if (!stat) return;
    if (!r || r.ok === false) {
      stat.style.color = '#c0392b';
      stat.textContent = '解析失败：' + ((r && r.error) || '');
      return;
    }
    stat.style.color = '';
    stat.textContent = `预览：${r.phrases} 句 · ${r.syllables} 个音节`
      + (S.spec.audio ? '（导出时按音频包络对齐）'
                      : `（没有音频，按节奏估算约 ${r.seconds} 秒）`);
  };
  modal('台词文本（直接输入文字对口型）',
    '一行一句；整段直接粘贴会自动按句号/问号/感叹号断句（标点、空行也会留停顿）。'
    + '有音频时按音频总长和声音包络（换气/静音）分配时间；没有音频按每音节约 0.28 秒估算。'
    + '中文每字、日文假名/汉字（词级读音）、英文按单词、罗马音都能直接输入。',
    (body) => {
      ta = el('textarea', 'clay-input text-lyrics');
      ta.placeholder = '直接粘贴整段台词或歌词也可以，例如：\n今天天气很好，我们出去走走吧！\nあめのにおいになつかしくなるのはなぜでしょうか\nNever gonna give you up\n（罗马音也支持：a me no ni o i ...）';
      ta.value = text;
      ta.oninput = () => {
        text = ta.value;
        clearTimeout(timer);
        timer = setTimeout(refresh, 260);
      };
      body.appendChild(ta);
      stat = el('div', 'hint text-stat', '');
      body.appendChild(stat);
      refresh();
    },
    async () => {
      const val = text || '';
      const r = await api('set_text', { text: val, enabled: !!val.trim() });
      if (!r || r.ok === false) { log('保存台词失败：' + ((r && r.error) || '')); return; }
      S.spec = r.spec;
      renderAssets();
      scheduleApply(true);
      log(val.trim() ? '台词文本已保存，台词模式已开启' : '台词文本已清空，台词模式已关闭');
    }, '保存并启用');
}

async function toggleTextMode() {
  const txt = (S.spec.lyrics_text || '').trim();
  if (!txt) { openTextEdit(); return; }
  const on = !!S.spec.text_mode;
  const r = await api('set_text', { text: S.spec.lyrics_text, enabled: !on });
  if (!r || r.ok === false) { log('切换台词模式失败：' + ((r && r.error) || '')); return; }
  S.spec = r.spec;
  renderAssets();
  scheduleApply(true);
  log(!on ? '台词模式：已开启（用台词文本驱动口型）'
          : '台词模式：已关闭（改用乐谱/字幕）');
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
        sw.dataset.key = ln.key;   // 建议值一键应用要能找到这个开关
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
            sw.dataset.key = pt.key;
            sw.setAttribute('aria-checked', String(!!S.adv[pt.key]));
            sw.onclick = (e) => {
              e.preventDefault();
              S.adv[pt.key] = sw.getAttribute('aria-checked') !== 'true';
              sw.setAttribute('aria-checked', String(!!S.adv[pt.key]));
              scheduleApply();
            };
            lab.append(sw, el('span', null, pt.label));
            r.appendChild(lab);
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
        const sum2 = el('div', 'mod-sum', modSummaryText());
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

function updateFormatHint() {
  const n = $('#format-hint');
  if (n) n.textContent = S.format || '—';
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
    const r = await api('set_format', { fmt: sel.value });
    if (!r.ok) { log('切换格式失败：' + (r.error || '')); sel.value = S.format; return; }
    S.format = r.format || sel.value;
    updateFormatHint();
    $('#out-path').textContent = r.output;
    await api('save_settings');
    log('输出格式：' + S.format);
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
    } else if (kind === 'fb') {
      if (sug.fb_rise == null) { b.textContent = ''; return; }
      b.textContent = `发力闭眼：按这首歌建议 至少上升 ${sug.fb_rise} 半音 / `
        + `高音持续 ${sug.fb_hold} 秒（约 ${sug.fb_count} 段、共 ${sug.fb_seconds} 秒，点这里应用）`;
      b.onclick = () => applySuggestions({
        fb_enabled: true, fb_rise: sug.fb_rise, fb_hold: sug.fb_hold,
      });
    } else if (kind === 'pitch') {
      if (sug.pitch_center == null) { b.textContent = ''; return; }
      b.textContent = `音高基准：整轨中位音 ${sug.pitch_name}（${sug.pitch_center}）`
        + `，跨度 ±${sug.pitch_span} 半音（点这里应用）`;
      b.onclick = () => {
        const oldC = Number(S.adv.pitch_center) || 0;
        const oldS = Number(S.adv.pitch_span) || 0;
        S.adv.pitch_center = String(Math.round(sug.pitch_center));
        S.adv.pitch_span = String(sug.pitch_span);
        const a = document.querySelector('[data-key="pitch_center"]');
        const c = document.querySelector('[data-key="pitch_span"]');
        if (a) a.value = S.adv.pitch_center;
        if (c) c.value = S.adv.pitch_span;
        scheduleApply(true);
        // 空值 = 自动基准，和「整轨中位音」本来就是一回事：提示一下，免得以为没生效
        const same = (!oldC && !oldS)
          || (Math.abs(oldC - Math.round(sug.pitch_center)) < 0.51
              && Math.abs(oldS - sug.pitch_span) < 0.051);
        log(`音高基准已设为 ${sug.pitch_name}（${sug.pitch_center}），`
            + `跨度 ±${sug.pitch_span} 半音`
            + (same ? '；和自动基准一致，画面变化可能不明显（映射照旧生效）' : ''));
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

/* 一次套用多个值（带布尔开关），比如「发力闭眼」的建议会同时勾上开关 */
function applySuggestions(kv) {
  const bits = [];
  for (const [k, raw] of Object.entries(kv)) {
    const v = typeof raw === 'boolean' ? raw : String(raw);
    S.adv[k] = v;
    const node = document.querySelector(`[data-key="${k}"]`);
    if (node) {
      if (node.tagName === 'BUTTON') node.setAttribute('aria-checked', String(!!v));
      else node.value = String(v);
    }
    bits.push(`${k}=${v}`);
  }
  scheduleApply(true);
  log('已套用建议值：' + bits.join('，'));
}

function scheduleApply(immediate = false) {
  clearTimeout(S.dirtyTimer);
  S.dirtyTimer = setTimeout(() => applyParams(), immediate ? 60 : 650);
}

async function applyParams() {
  setStatus('正在重建时间轴…', 'warn');
  const a = await api('set_adv', { patch: S.adv });
  if (a && a.advanced) S.adv = a.advanced;   // 以后端为准，防止前端快照滞后
  // 这里不再整份回传 S.spec：素材/模式都有各自的接口（set_spec / set_track /
  // scan / apply_group）。整份回传会把"切换立绘"刚写进去的新路径用旧快照覆盖掉，
  // 表现就是「换了个立绘，画面还是原来那个」。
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
    const scr = $('#screen');
    // 注意：这里绝不能 scr.innerHTML = ... —— 那会把 #cbox / #mbox 一并删掉，
    // 之后在同一页面里加载好素材，预览能出图但「调整立绘 / 调整嘴巴」的变换框
    // 永远弹不出来（首次打开空项目时 100% 触发）。只更新占位提示本身。
    const oldImg = scr.querySelector('img');
    if (oldImg) oldImg.remove();
    hideMBox();
    hideCBox();
    let ph = scr.querySelector('.placeholder');
    if (!ph) {
      ph = el('div', 'placeholder');
      scr.insertBefore(ph, scr.firstChild);
    }
    ph.innerHTML = '';
    ph.appendChild(document.createTextNode(
      '还差素材：' + (m.error || '需要立绘 + 口型 + 台词（或乐谱）')));
    if (!S.spec.midi && !S.spec.subtitle) {
      // 没有乐谱/字幕：把「粘贴台词」放在最显眼的占位区，作为主入口
      ph.appendChild(el('div', 'hint', '没有乐谱也可以：粘贴台词、选好音频就能对口型'));
      const btn = el('button', 'clay-btn small', '粘贴台词…');
      btn.onclick = openTextEdit;
      ph.appendChild(btn);
    }
    $('#modbar').innerHTML = '';
    drawStrip();
    syncMouthExportBtn();
    return;
  }
  S.meta = m;
  const fb = m.force_blink;
  if (fb) {
    const key = `${fb.enabled}|${fb.count}|${fb.seconds}`;
    if (S.fbKey !== key) {
      S.fbKey = key;
      if (fb.enabled) {
        log(fb.count
          ? `发力闭眼：找到 ${fb.count} 段，共 ${fb.seconds} 秒（第一段 ${fb.first}s）`
          : '发力闭眼：这首歌没找到符合条件的段落，可调小「至少上升」或「高音至少持续」');
      }
    }
  }
  S.duration = m.duration;
  S.fps = m.fps || 30;
  S.overrides = m.overrides || [];
  S.shapes = m.shapes || [];
  S.notes = m.notes || [];
  S.eyeOverrides = m.eye_overrides || [];
  S.mode = m.mode || 'overlay';
  if (S.mode !== 'overlay' && S.mouthSel) {
    S.mouthSel = false;
    const msw = $('#mouthsel');
    if (msw) msw.setAttribute('aria-checked', 'false');
    hideMBox();
  }
  S.textPhrases = m.text_phrases || [];
  S.textInfo = m.text_info || null;
  if (m.source === 'text' || m.source === 'subtitle') {
    const n = S.textPhrases.length;
    if (!Number.isInteger(S.textPhrase) || S.textPhrase < 0 || S.textPhrase >= n) S.textPhrase = 0;
    const key = JSON.stringify([S.textInfo, n, m.source]);
    if (S.textKey !== key) {
      S.textKey = key;
      const ti = S.textInfo || {};
      if (m.source === 'subtitle') {
        log(`字幕时间轴：${ti.phrases || n} 句 · ${ti.syllables || 0} 个音节（逐字按字幕时间显示）`);
      } else {
        log(`台词文本：${ti.phrases || n} 句 · ${ti.syllables || 0} 音节（`
            + (ti.aligned ? '按音频包络对齐' : '没有音频，按节奏估算') + '）');
      }
    }
  } else {
    S.textPhrase = 0;
    S.textKey = null;
  }
  // 后端可能把素材自愈过（比如贴嘴 → 整图切换），用它回来的 spec 对齐，
  // 否则素材卡还显示「贴嘴」、模式按钮不亮，和实际画面不一致。
  if (m.spec) {
    const changed = !S.spec || m.spec.mode !== S.spec.mode
      || m.spec.character !== S.spec.character;
    S.spec = m.spec;
    if (changed) renderAssets();
  }
  if (m.mouth && typeof m.mouth.rotation === 'number') S.mouthRot = m.mouth.rotation;
  S.demo = !!m.demo;
  S.tracks = m.tracks || [];
  renderShapes();
  applyMetaExtras(m);
  updateAssetSummary();
  renderTextRow();
  syncCanvasButtons();
  syncMouthExportBtn();
  refreshSuggestions();
  if ((m.warnings || []).length) {
    m.warnings.forEach((w) => log('⚠ ' + w));
    setStatus(m.warnings[0], 'warn');
    // 素材有问题时自动展开「素材」卡片，否则用户只看到一条收起的标题
    const ab = $('#asset-body'), at = $('#asset-toggle');
    if (ab && ab.classList.contains('collapsed')) {
      ab.classList.remove('collapsed');
      if (at) at.textContent = '收起 ▴';
    }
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

/* 参数面板里的映射摘要（以前 S.modSummary 从未赋值，一直显示「未设置」） */
function modSummaryText() {
  const links = currentModLinks();
  if (!links.length) return '没有映射（动画不受工程参数影响）';
  const bits = links.slice(0, 6).map((l) => {
    const src = SRC_LABEL[l.src] || l.src;
    const tgt = TARGET_LABEL[l.target] || l.target;
    const pct = Math.round((Number(l.gain) || 0) * 100);
    return `${src}→${tgt} ${pct}%`;
  });
  return bits.join('；') + (links.length > 6 ? ' 等' : '');
}

function refreshModSummary() {
  const t = modSummaryText();
  S.modSummary = t;
  document.querySelectorAll('.mod-sum').forEach((n) => { n.textContent = t; });
}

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
  // 卷帘拉高后舞台会变矮：这里必须用真实可用高度，否则预览图比格子大、
  // 被 overflow:hidden 裁掉一截（人物下半身看不见）
  const boxW = Math.max(180, stage.clientWidth || 900);
  const boxH = Math.max(90, stage.clientHeight || 420);
  const [cw, ch] = S.meta.canvas || [16, 9];
  const fit = Math.min(boxW / cw, boxH / ch);
  const w = Math.max(120, Math.min(1600, Math.round(cw * fit)));
  const h = Math.max(80, Math.round(ch * fit));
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

const NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];
const SHAPE_FILL = {
  A: '#f7b6d2', I: '#b9d4f7', U: '#cbb6f7', E: '#f7e0a6', O: '#f7c3a6',
  closed: '#dcd0d7',
};
const ROLL_PAD = { l: 34, r: 10, t: 12, b: 18 };

function shapeFill(shape) {
  if (!shape) return '#e8dce3';
  return SHAPE_FILL[String(shape)[0].toUpperCase()] || '#e8dce3';
}

function noteLabel(n) {
  if (n && n[3]) return n[3];
  return (n && n[2] > 0) ? noteName(n[2]) : '音节';
}

function noteName(p) {
  const n = Math.round(Number(p) || 0);
  return NOTE_NAMES[((n % 12) + 12) % 12] + (Math.floor(n / 12) - 1);
}

/* 视窗：S.view = {t0,t1}；无效或全曲时返回整段 */
function rollRange() {
  const dur = S.duration || 0;
  if (!dur) return { v0: 0, v1: 1 };
  const v = S.view || {};
  let t0 = Number(v.t0) || 0, t1 = Number(v.t1) || 0;
  if (!(t1 > t0 + 0.05) || t1 > dur + 0.01) return { v0: 0, v1: dur };
  const span = Math.max(1.0, Math.min(t1 - t0, dur));   // 最小视窗 1 秒
  const v0 = Math.max(0, Math.min(t0, dur - span));
  return { v0, v1: v0 + span };
}

/* 视窗写回：横向 t0/t1、纵向 vzoom/vcenter 都要保留，别被覆盖丢字段 */
function setView(patch) {
  S.view = Object.assign({ t0: 0, t1: 0, vzoom: 1, vcenter: null }, S.view || {}, patch || {});
}

/* 纵向布局：整首音域铺满；vzoom 控制行高，vcenter 控制纵向中心（音高） */
function pitchLayout(innerH) {
  const ps = (S.notes || []).filter((n) => n[2] > 0).map((n) => n[2]);
  let lo = 0, hi = 1;
  if (ps.length) { lo = Math.min(...ps) - 1; hi = Math.max(...ps) + 1; }
  const rows = hi - lo + 1;
  const v = S.view || {};
  const z = Math.max(1, Math.min(12, Number(v.vzoom) || 1));   // 1 = 整首塞满
  let rowH = (innerH / rows) * z;
  rowH = Math.max(2.5, Math.min(90, rowH));
  const mid = ROLL_PAD.t + innerH / 2;
  const visRows = innerH / rowH;
  let center = (lo + hi) / 2;
  if (visRows < rows - 0.001) {                 // 放大了才允许纵向平移
    const c = Number(v.vcenter);
    if (Number.isFinite(c)) center = Math.min(hi, Math.max(lo, c));
  }
  const top = mid + (center - hi - 0.5) * rowH;
  return {
    lo, hi, rows, rowH, top, mid, center, visRows,
    yOf: (p) => top + (hi - p) * rowH,                     // 行上边界（画布 y）
    pitchAt: (y) => center - 0.5 - (y - mid) / rowH,       // 画布 y → 连续音高
  };
}

/* 某个时刻的口型（来自自动时间轴） */
function shapeAtTime(t) {
  const segs = (S.meta && S.meta.segments) || [];
  let lo = 0, hi = segs.length - 1, hit = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const seg = segs[mid];
    if (t < seg[0]) hi = mid - 1;
    else if (t >= seg[1]) lo = mid + 1;
    else { hit = seg[2]; break; }
  }
  return hit;
}

/* 音符上已有的手改标记（覆盖点会按帧对齐，跟音符起点差几毫秒） */
function mouthOverrideAt(note) {
  const tol = Math.min(0.06, Math.max(0.012, (note[1] - note[0]) / 2));
  for (const o of S.overrides || []) {
    if (Math.abs(Number(o.t) - note[0]) <= tol) return o;
  }
  return null;
}

function eyeOverrideAt(note) {
  const tol = Math.min(0.06, Math.max(0.012, (note[1] - note[0]) / 2));
  for (const o of S.eyeOverrides || []) {
    if (Math.abs(Number(o.start) - note[0]) <= tol) return o;
  }
  return null;
}

/* ---------------- 文本时间轴（文本模式） ---------------- */

function isSubtitleMode() {
  return !!(S.meta && S.meta.source === 'subtitle');
}

// 字幕模式（SRT/VTT/LRC）也走同一套「文本时间轴」可视化：
// 句条 + 逐字/逐词音节带，直接显示原文汉字，可点字改口型
function isTextMode() {
  return !!(S.meta && (S.meta.source === 'text' || S.meta.source === 'subtitle'));
}

function textPhrases() {
  return (S.meta && S.meta.text_phrases) || [];
}

function phraseAtTime(t) {
  const ps = textPhrases();
  if (!ps.length) return -1;
  // 落在句间空隙/前奏/尾奏时归到最近的前一句（而不是返回 -1），
  // 这样拖动进度条到字幕间隙时高亮句也会跟着走，不会停在旧句上
  let lo = 0, hi = ps.length - 1, best = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (ps[mid].start <= t) { best = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return best;
}

function textGeometry() {
  const c = $('#strip');
  if (!c) return null;
  const W = c.clientWidth, H = c.clientHeight;
  if (!W || !H) return null;
  const innerL = ROLL_PAD.l, innerR = W - ROLL_PAD.r;
  const innerW = Math.max(1, innerR - innerL);
  const dur = Math.max(0.001, S.duration || 0);
  const ovTop = 6, ovH = 22;
  const ps = textPhrases();
  if (!ps.length) return null;
  const pi = Math.max(0, Math.min(ps.length - 1,
    Number.isInteger(S.textPhrase) ? S.textPhrase : 0));
  const P = ps[pi];
  const pSpan = Math.max(0.001, P.end - P.start);
  const mapFull = (t) => innerL + Math.max(0, Math.min(1, t / dur)) * innerW;
  const mapT = (t) => innerL + Math.max(0, Math.min(1, (t - P.start) / pSpan)) * innerW;
  const timeAtX = (x) => P.start +
    Math.max(0, Math.min(1, (x - innerL) / innerW)) * pSpan;
  const mainTop = ovTop + ovH + 14;
  const ribbonH = Math.max(28, Math.min(76, (H - mainTop - 18) * 0.72));
  const ribbonY = mainTop + Math.max(0, (H - mainTop - 18 - ribbonH) / 2);
  return { W, H, innerL, innerR, innerW, dur, ovTop, ovH, ps, pi, P,
           mapFull, mapT, timeAtX, mainTop, ribbonY, ribbonH };
}

function pathRoundRect(g, x, y, w, h, r) {
  r = Math.max(0, Math.min(r, w / 2, h / 2));
  g.beginPath();
  g.moveTo(x + r, y);
  g.lineTo(x + w - r, y);
  g.quadraticCurveTo(x + w, y, x + w, y + r);
  g.lineTo(x + w, y + h - r);
  g.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  g.lineTo(x + r, y + h);
  g.quadraticCurveTo(x, y + h, x, y + h - r);
  g.lineTo(x, y + r);
  g.quadraticCurveTo(x, y, x + r, y);
  g.closePath();
}

function drawTextStrip(g, W, H) {
  const ps = textPhrases();
  if (!ps.length) {
    g.fillStyle = '#c9b6c0';
    g.textAlign = 'center';
    g.font = '600 13px Nunito, sans-serif';
    g.fillText('台词文本还没有内容：点「粘贴台词…」输入', W / 2, H / 2);
    return;
  }
  // 播放时自动跟着当前句走
  if (S.playing) {
    const at = phraseAtTime(S.t);
    if (at >= 0 && at !== S.textPhrase) {
      S.textPhrase = at;
      S.noteSel = null;
      const neEl = $('#note-edit');
      if (neEl) neEl.classList.remove('on');
    }
  }
  const geo = textGeometry();
  if (!geo) return;
  const { innerL, innerR, innerW, ovTop, ovH, pi, P, mapFull, mapT } = geo;

  // ---- 顶部：全曲句条 / 进度条（点或拖动它自由跳转，当前句自动跟着走） ----
  ps.forEach((p, i) => {
    const x0 = mapFull(p.start);
    const x1 = mapFull(p.end);
    const w = Math.max(2, x1 - x0 - 1.5);
    const on = i === pi;
    if (on) {
      g.fillStyle = '#f3a9d2';
      pathRoundRect(g, x0, ovTop, w, ovH, 5);
      g.fill();
      g.strokeStyle = '#a25f86'; g.lineWidth = 1.5; g.stroke();
    } else {
      g.fillStyle = (i % 2) ? '#efe1ea' : '#f6ecf2';
      g.fillRect(x0, ovTop + 2, w, ovH - 4);
    }
    if (w >= 16) {
      g.fillStyle = on ? '#5c2c45' : '#b3a0ab';
      g.font = '700 10px Nunito, sans-serif';
      g.textAlign = 'left';
      g.fillText(String(i + 1), x0 + 3, ovTop + ovH - 5);
    }
  });
  // 全曲播放位置（顶栏细线）
  const fx = mapFull(S.t);
  g.strokeStyle = 'rgba(162,95,134,.65)';
  g.lineWidth = 1.5;
  g.beginPath(); g.moveTo(fx, ovTop - 2); g.lineTo(fx, ovTop + ovH + 2); g.stroke();

  // ---- 主区：当前句的音节带 ----
  const ribbonY = geo.ribbonY;
  const ribbonH = geo.ribbonH;
  g.fillStyle = '#a08a97';
  g.font = '700 11px Nunito, sans-serif';
  g.textAlign = 'left';
  g.fillText(`第 ${pi + 1} / ${ps.length} 句 · ${(P.end - P.start).toFixed(2)}s`, innerL, ribbonY - 7);
  g.textAlign = 'right';
  g.fillText('点 / 拖上方进度条自由跳转 · 点字改口型', innerR, ribbonY - 7);

  g.fillStyle = '#fbf4f8';
  pathRoundRect(g, innerL, ribbonY, innerW, ribbonH, Math.min(14, ribbonH / 3));
  g.fill();

  const blocks = (S.notes || []).filter((n) => n[0] >= P.start - 0.003 && n[0] < P.end - 0.0005);
  const showShape = ribbonH >= 34;
  for (const n of blocks) {
    const [a, b, , text] = n;
    const x0 = mapT(a);
    const x1 = mapT(b);
    const w = Math.max(2, x1 - x0);
    const shape = shapeAtTime((a + b) / 2);
    g.fillStyle = shapeFill(shape);
    const r = Math.min(8, ribbonH / 4, w / 2);
    pathRoundRect(g, x0, ribbonY, w, ribbonH, r);
    g.fill();

    // 手改标记（与卷帘一致：左上红点、右上眼睛）
    if (mouthOverrideAt(n)) {
      g.fillStyle = '#e0524a';
      g.beginPath(); g.arc(x0 + 4, ribbonY + 4.5, 2.1, 0, Math.PI * 2); g.fill();
    }
    const eo = eyeOverrideAt(n);
    if (eo) {
      const cx = x0 + w - 5.5, cy = ribbonY + 5;
      g.strokeStyle = '#6b4a80'; g.lineWidth = 1.4;
      g.beginPath(); g.arc(cx, cy, 2.5, 0, Math.PI * 2);
      if (eo.state === 'closed') { g.fillStyle = '#6b4a80'; g.fill(); } else g.stroke();
    }

    if (w >= 10 && text) {
      const label = String(text);
      const maxFs = Math.min(14, Math.max(8, ribbonH * (showShape ? 0.36 : 0.42)));
      const fs = Math.max(7, Math.min(maxFs, (w - 6) / Math.max(1, label.length * 0.62)));
      g.font = `800 ${fs.toFixed(1)}px Nunito, sans-serif`;
      g.textAlign = 'center';
      g.fillStyle = 'rgba(70,40,60,.82)';
      g.fillText(label, x0 + w / 2, ribbonY + ribbonH * (showShape ? 0.44 : 0.55));
      if (showShape && w >= 20) {
        g.font = '700 9px Nunito, sans-serif';
        g.fillStyle = 'rgba(90,60,80,.55)';
        g.fillText(shape === 'closed' ? '闭' : String(shape || '').slice(0, 2),
                   x0 + w / 2, ribbonY + ribbonH - 6);
      }
    }

    if (S.noteSel && Math.abs(S.noteSel[0] - a) < 1e-4) {
      g.strokeStyle = '#a25f86';
      g.lineWidth = 2;
      pathRoundRect(g, x0 - 1, ribbonY - 1, w + 2, ribbonH + 2, r + 1);
      g.stroke();
    }
  }

  // 当前句内的播放头
  if (S.t >= P.start - 0.001 && S.t <= P.end + 0.001) {
    const px = mapT(Math.max(P.start, Math.min(P.end, S.t)));
    g.strokeStyle = '#a25f86';
    g.lineWidth = 2;
    g.beginPath();
    g.moveTo(px, ribbonY - 6);
    g.lineTo(px, ribbonY + ribbonH + 6);
    g.stroke();
    g.fillStyle = '#a25f86';
    g.beginPath();
    g.moveTo(px - 5, ribbonY - 10); g.lineTo(px + 5, ribbonY - 10);
    g.lineTo(px, ribbonY - 2); g.closePath(); g.fill();
  }

  // 句起止时间
  g.fillStyle = '#b9a2ae';
  g.font = '600 10px Nunito, sans-serif';
  g.textAlign = 'left';
  g.fillText(P.start.toFixed(2) + 's', innerL, H - 4);
  g.textAlign = 'right';
  g.fillText(P.end.toFixed(2) + 's', innerR, H - 4);
}

function drawStrip() {
  const c = $('#strip');
  if (!c) return;
  const dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth;
  const H = c.clientHeight;
  if (!W || !H) return;   // 卷帘收起时没有尺寸，别把画布压成 0
  c.width = Math.round(W * dpr);
  c.height = Math.round(H * dpr);
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.font = '600 12px Nunito, sans-serif';

  if (!S.meta || !S.duration) {
    g.fillStyle = '#c9b6c0';
    g.textAlign = 'center';
    g.fillText('素材就绪后这里显示钢琴卷帘', W / 2, H / 2);
    return;
  }

  if (isTextMode()) { drawTextStrip(g, W, H); return; }

  // 播放时视窗自动跟随（播放头快到右边缘就把窗口往前推）
  if (S.playing && S.view && S.view.t1 > S.view.t0 && S.duration) {
    const vr = rollRange();
    const vs = Math.max(0.001, vr.v1 - vr.v0);
    if (S.t > vr.v1 - vs * 0.08 && vr.v1 < S.duration - 0.01) {
      const t0 = Math.min(S.duration - vs, Math.max(0, S.t - vs * 0.12));
      setView({ t0, t1: t0 + vs });
    }
  }
  const { v0, v1 } = rollRange();
  const span = Math.max(0.001, v1 - v0);
  const innerW = W - ROLL_PAD.l - ROLL_PAD.r;
  const innerH = H - ROLL_PAD.t - ROLL_PAD.b;
  const mapX = (t) => ROLL_PAD.l + ((t - v0) / span) * innerW;
  const notes = (S.notes || []).filter((n) => n[2] > 0 && n[1] > v0 && n[0] < v1);

  // ---- 时间刻度与网格 ----
  const rawStep = span / Math.max(3, Math.floor(innerW / 90));
  const nice = [0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300];
  const step = nice.find((x) => x >= rawStep) || 600;
  g.textAlign = 'center';
  for (let t = Math.ceil(v0 / step) * step; t <= v1 + 1e-6; t += step) {
    const px = mapX(t);
    g.strokeStyle = 'rgba(124,63,88,.10)';
    g.lineWidth = 1;
    g.beginPath(); g.moveTo(px, ROLL_PAD.t); g.lineTo(px, H - ROLL_PAD.b); g.stroke();
    g.fillStyle = '#b9a2ae';
    g.fillText((Math.round(t * 100) / 100) + 's', px, H - 4);
  }

  // ---- 音域：用整首歌的全部音符算，缩放时行高不会跳 ----
  const allP = (S.notes || []).filter((n) => n[2] > 0).map((n) => n[2]);
  if (!allP.length) {
    g.fillStyle = '#a08a97';
    g.textAlign = 'center';
    g.font = '600 13px Nunito, sans-serif';
    g.fillText('这首歌没有音符（字幕/纯音频模式），只能按时间覆盖口型', W / 2, H / 2 - 4);
    g.font = '600 12px Nunito, sans-serif';
    return;
  }
  const lo = Math.min(...allP) - 1;
  const hi = Math.max(...allP) + 1;
  const rows = hi - lo + 1;
  const lay = pitchLayout(innerH);
  const rowH = lay.rowH;
  const yOf = lay.yOf;

  // 行可能被纵向缩放推到画布外，统一裁到卷帘区域内
  g.save();
  g.beginPath();
  g.rect(ROLL_PAD.l, ROLL_PAD.t, innerW, innerH);
  g.clip();

  for (let p = lo; p <= hi; p++) {
    if (p % 12 !== 0) continue;
    g.fillStyle = 'rgba(124,63,88,.045)';
    g.fillRect(ROLL_PAD.l, yOf(p), innerW, rowH);
  }

  // ---- 发力闭眼段（背景淡色带）----
  const fb = (S.meta && S.meta.force_blink) || {};
  for (const [a, b] of (fb.windows || [])) {
    if (b < v0 || a > v1) continue;
    g.fillStyle = 'rgba(160,140,200,.13)';
    g.fillRect(mapX(Math.max(a, v0)), ROLL_PAD.t, mapX(Math.min(b, v1)) - mapX(Math.max(a, v0)),
               innerH);
  }

  // ---- 音符块 ----
  const fontPx = Math.max(8, Math.min(11, rowH - 3));
  g.font = `700 ${fontPx}px Nunito, sans-serif`;
  g.textAlign = 'left';
  const sel = S.noteSel;
  for (const n of notes) {
    const [a, b, p, text] = n;
    const x = mapX(a);
    const w = Math.max(1.5, mapX(b) - x);
    const y = yOf(p);
    const shape = shapeAtTime((a + b) / 2);
    g.fillStyle = shapeFill(shape);
    const r = Math.min(4, rowH / 3);
    g.beginPath();
    if (w > 2 * r) {
      g.moveTo(x + r, y);
      g.lineTo(x + w - r, y); g.quadraticCurveTo(x + w, y, x + w, y + r);
      g.lineTo(x + w, y + rowH - r); g.quadraticCurveTo(x + w, y + rowH, x + w - r, y + rowH);
      g.lineTo(x + r, y + rowH); g.quadraticCurveTo(x, y + rowH, x, y + rowH - r);
      g.lineTo(x, y + r); g.quadraticCurveTo(x, y, x + r, y);
    } else {
      g.rect(x, y, w, rowH);
    }
    g.fill();

    // 被手改过口型的音符：左上角标红点
    if (mouthOverrideAt(n)) {
      g.fillStyle = '#e0524a';
      g.beginPath();
      g.arc(x + 3.5, y + 3.5, 2.2, 0, Math.PI * 2);
      g.fill();
    }
    // 眼睛覆盖：右上角实心=闭眼、空心=睁眼
    const eo = eyeOverrideAt(n);
    if (eo) {
      const cx = x + w - 4.5, cy = y + 4;
      g.strokeStyle = '#6b4a80';
      g.lineWidth = 1.4;
      g.beginPath(); g.arc(cx, cy, 2.6, 0, Math.PI * 2);
      if (eo.state === 'closed') { g.fillStyle = '#6b4a80'; g.fill(); }
      else g.stroke();
    }

    // 歌词
    if (w > 9 && text) {
      g.fillStyle = 'rgba(70,40,60,.78)';
      const label = String(text).slice(0, Math.max(1, Math.floor(w / (fontPx * 0.62))));
      g.fillText(label, x + 2.5, y + rowH - 2.5);
    }

    if (sel && Math.abs(sel[0] - a) < 1e-4 && sel[2] === p) {
      g.strokeStyle = '#a25f86';
      g.lineWidth = 2;
      g.strokeRect(x - 1, y - 1, w + 2, rowH + 2);
    }
  }

  g.restore();   // 结束卷帘区域的裁剪

  // ---- 音名（左侧）：行高够才画，否则只标 C ----
  g.fillStyle = '#b9a2ae';
  g.textAlign = 'right';
  for (let p = lo; p <= hi; p++) {
    if (rowH < 9 && p % 12 !== 0) continue;
    g.fillText(noteName(p), ROLL_PAD.l - 5, yOf(p) + rowH - Math.max(1, rowH * 0.2));
  }

  // ---- 播放头 ----
  const tNow = Math.max(v0, Math.min(v1, S.t || 0));
  const px = mapX(tNow);
  g.strokeStyle = '#a25f86';
  g.lineWidth = 2;
  g.beginPath(); g.moveTo(px, ROLL_PAD.t - 4); g.lineTo(px, H - ROLL_PAD.b); g.stroke();
  g.fillStyle = '#a25f86';
  g.beginPath();
  g.moveTo(px - 5, ROLL_PAD.t - 4); g.lineTo(px + 5, ROLL_PAD.t - 4);
  g.lineTo(px, ROLL_PAD.t + 4); g.closePath(); g.fill();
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
  if (isTextMode()) {
    const idx = phraseAtTime(S.t);
    if (idx >= 0) S.textPhrase = idx;
  }
  const au = $('#au');
  if (S.hasAudio && au) { try { au.currentTime = S.t; } catch (e) { } }
  S.lastFrameT = -1;
  requestFrame(true);
  updateInfo();
  drawStrip();
  updateMod(S.t);
}

/* ---------------- 导出 ---------------- */

async function start(force = false, extra = null) {
  const args = Object.assign({ force }, extra || {});
  const r = await api('start', args);
  if (r.ok === false && r.conflict) {
    const yes = confirm('输出文件已存在：\n' + r.output + '\n\n要覆盖它吗？取消 = 自动改名');
    if (yes) return start(true, extra);
    await api('set_output', { path: '' });
    return start(true);
  }
  if (!r.ok) { log('无法开始：' + r.error); return; }
  $('#out-path').textContent = r.output;
  $('#start').disabled = true;
  $('#cancel').disabled = false;
  $('#bar').style.width = '0%';
  log(extra && extra.mouth_only
    ? ('开始导出嘴（' + (extra.fmt === 'mp4' ? 'MP4 绿幕底' : 'MOV 透明底') + '）…')
    : '开始生成…');
  S.pollTimer = setInterval(pollJob, 500);
}

async function pollJob() {
  if (BACKEND_DEAD) { if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; } return; }
  const r = await api('poll', { since: S.logAt || 0 });
  if (BACKEND_DEAD) { if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; } return; }
  if (r.lines && r.lines.length) {
    r.lines.forEach(log);
    S.logAt = r.next;
  }
  if (typeof r.progress === 'number') {
    $('#bar').style.width = Math.round(r.progress * 100) + '%';
  }
  if (!r.running) {
    if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; }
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
  if (selMouth) selMouth.onclick = () => setMouthSel(!S.mouthSel);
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

  /* ---------------- 钢琴卷帘：缩放 / 平移 / 点音符编辑 ---------------- */
  const roll = $('#strip');
  const ne = $('#note-edit');
  const rollGrip = $('#roll-grip');
  const rollCollapseBtn = $('#roll-collapse');
  S.notePos = null;

  const rollMetrics = () => {
    const rect = roll.getBoundingClientRect();
    const { v0, v1 } = rollRange();
    const innerW = Math.max(1, rect.width - ROLL_PAD.l - ROLL_PAD.r);
    const innerH = Math.max(1, rect.height - ROLL_PAD.t - ROLL_PAD.b);
    const lay = pitchLayout(innerH);
    return { rect, v0, v1, innerW, innerH, lo: lay.lo, hi: lay.hi, rowH: lay.rowH, lay };
  };

  const rollTimeAt = (clientX) => {
    const m = rollMetrics();
    const r = (clientX - m.rect.left - ROLL_PAD.l) / m.innerW;
    const k = Math.max(0, Math.min(1, r));
    return m.v0 + k * (m.v1 - m.v0);
  };

  const textNoteAt = (clientX, clientY) => {
    const geo = textGeometry();
    if (!geo || !geo.P) return null;
    const rect = roll.getBoundingClientRect();
    const y = clientY - rect.top;
    if (y < geo.ribbonY - 3 || y > geo.ribbonY + geo.ribbonH + 3) return null;
    const t = geo.timeAtX(clientX - rect.left);
    for (const n of (S.notes || [])) {
      if (n[0] < geo.P.start - 0.003 || n[0] >= geo.P.end - 0.0005) continue;
      if (t >= n[0] && t < n[1]) return n;
    }
    return null;
  };

  const textPhraseAtPoint = (clientX, clientY) => {
    const geo = textGeometry();
    if (!geo) return -1;
    const rect = roll.getBoundingClientRect();
    const y = clientY - rect.top;
    if (y < geo.ovTop - 5 || y > geo.ovTop + geo.ovH + 5) return -1;
    const x = Math.max(0, Math.min(geo.innerW, clientX - rect.left - geo.innerL));
    const t = (x / geo.innerW) * geo.dur;
    let best = -1, bd = Infinity;
    geo.ps.forEach((p, i) => {
      const d = t < p.start ? p.start - t : (t > p.end ? t - p.end : 0);
      if (d < bd) { bd = d; best = i; }
    });
    return best;
  };

  const rollNoteAt = (clientX, clientY) => {
    const t = rollTimeAt(clientX);
    const m = rollMetrics();
    const py = clientY - m.rect.top;
    let best = null, bestD = Infinity;
    for (const n of (S.notes || [])) {
      if (n[2] <= 0 || t < n[0] || t >= n[1]) continue;
      const y = m.lay.yOf(n[2]);
      if (py >= y - m.rowH * 0.65 && py <= y + m.rowH * 0.65) {
        const d = Math.abs(py - (y + m.rowH / 2));
        if (d < bestD) { bestD = d; best = n; }
      }
    }
    return best;
  };

  function zoomRoll(factor) {
    const { v0, v1 } = rollRange();
    const dur = S.duration || 1;
    const mid = (v0 + v1) / 2;
    let span = Math.max(1.0, Math.min(dur, (v1 - v0) * factor));
    let a = Math.max(0, Math.min(dur - span, mid - span / 2));
    setView(span >= dur - 0.02 ? { t0: 0, t1: 0 } : { t0: a, t1: a + span });
    hideNoteEdit();
    drawStrip();
  }

  /* 横向平移（滚轮）：按视窗比例走，滚一格约 18% 视窗 */
  function panTime(notches) {
    const { v0, v1 } = rollRange();
    const dur = S.duration || 1;
    const span = v1 - v0;
    if (span >= dur - 0.02) return false;
    const t0 = Math.max(0, Math.min(dur - span, v0 + notches * span * 0.18));
    setView({ t0, t1: t0 + span });
    return true;
  }

  /* 纵向平移（Shift+滚轮）：滚一格走 2 个半音 */
  function panPitch(notches) {
    const lay = pitchLayout(Math.max(1, roll.getBoundingClientRect().height
      - ROLL_PAD.t - ROLL_PAD.b));
    if (lay.visRows >= lay.rows - 0.001) return false;   // 整首都看得见，不用平移
    const c = Math.max(lay.lo, Math.min(lay.hi, lay.center + notches * 2));
    setView({ vcenter: c });
    return true;
  }

  /* 横向缩放（Ctrl+滚轮）：以鼠标所在时刻为锚点 */
  function zoomTimeAt(clientX, factor) {
    const m = rollMetrics();
    const t = rollTimeAt(clientX);
    const dur = S.duration || 1;
    const span = Math.max(1.0, Math.min(dur, (m.v1 - m.v0) * factor));
    let a = t - (t - m.v0) * (span / Math.max(0.001, m.v1 - m.v0));
    a = Math.max(0, Math.min(dur - span, a));
    setView(span >= dur - 0.02 ? { t0: 0, t1: 0 } : { t0: a, t1: a + span });
  }

  /* 纵向缩放（Alt+滚轮）：以鼠标所在音高为锚点，缩放后它仍停在原处 */
  function zoomPitchAt(clientY, factor) {
    const rect = roll.getBoundingClientRect();
    const innerH = Math.max(1, rect.height - ROLL_PAD.t - ROLL_PAD.b);
    const lay = pitchLayout(innerH);
    const y = Math.max(ROLL_PAD.t, Math.min(ROLL_PAD.t + innerH, clientY - rect.top));
    const p = lay.pitchAt(y);
    const z = Math.max(1, Math.min(12, (Number((S.view || {}).vzoom) || 1) * factor));
    setView({ vzoom: z });
    const lay2 = pitchLayout(innerH);
    const c = p + 0.5 + (y - lay2.mid) / lay2.rowH;
    setView({ vcenter: Math.max(lay2.lo, Math.min(lay2.hi, c)) });
  }

  function hideNoteEdit() {
    S.noteSel = null;
    if (ne) { ne.classList.remove('on'); ne.innerHTML = ''; }
    drawStrip();
  }

  async function applyNoteMouth(note, v) {
    const before = snapshot();
    const r = (v === 'auto')
      ? await api('remove_override', { t: note[0] })
      : await api('set_override', { t: note[0], shape: v, hold: false, end: note[1] });
    if (!r || !r.ok) { log('改口型失败：' + ((r && r.error) || '')); return; }
    if (v === 'auto' && !r.replaced && !(r.overrides || []).length) {
      log('这个音符本来就没有手动口型');
    }
    S.overrides = r.overrides || [];
    if (v !== 'auto') {
      S.undo.push(before);
      if (S.undo.length > 100) S.undo.shift();
      S.redo = [];
    }
    await prepare();
    log(`${isTextMode() ? '音节' : '音符'}「${noteLabel(note)}」口型 → ${v === 'auto' ? '自动' : v}`);
    if (S.notePos) openNoteEdit(note, S.notePos.x, S.notePos.y);
  }

  async function applyNoteEye(note, v) {
    const r = (v === 'auto')
      ? await api('remove_eye_override', { start: note[0] })
      : await api('set_eye_override', { start: note[0], end: note[1], state: v });
    if (!r || !r.ok) { log('改眼睛失败：' + ((r && r.error) || '')); return; }
    S.eyeOverrides = r.eye_overrides || [];
    await prepare();
    log(`${isTextMode() ? '音节' : '音符'}「${noteLabel(note)}」眼睛 → `
        + (v === 'auto' ? '自动' : (v === 'closed' ? '闭眼' : '睁眼')));
    if (S.notePos) openNoteEdit(note, S.notePos.x, S.notePos.y);
  }

  function openNoteEdit(note, cx, cy) {
    if (!ne) return;
    S.noteSel = note;
    S.notePos = { x: cx, y: cy };
    const [a, b, p, text] = note;
    const curM = mouthOverrideAt(note);
    const curE = eyeOverrideAt(note);
    ne.innerHTML = '';
    const head = el('div', 'ne-head');
    head.appendChild(el('b', null, `${text || '音节'}${p > 0 ? ' · ' + noteName(p) : ''}`));
    head.appendChild(el('span', 'ne-meta', `${(b - a).toFixed(2)}s · ${a.toFixed(2)}s 起`));
    const close = el('button', 'ne-close', '✕');
    close.onclick = hideNoteEdit;
    head.appendChild(close);
    ne.appendChild(head);

    const rowM = el('div', 'ne-row');
    rowM.appendChild(el('span', 'ne-k', '口型'));
    const btnsM = el('div', 'ne-btns');
    const curShape = curM ? curM.shape : 'auto';
    [['auto', '自动'], ['closed', '闭嘴'], ['A', 'A'], ['I', 'I'],
     ['U', 'U'], ['E', 'E'], ['O', 'O']].forEach(([v, lab]) => {
      const btn = el('button', curShape === v ? 'on' : '', lab);
      btn.onclick = () => applyNoteMouth(note, v);
      btnsM.appendChild(btn);
    });
    rowM.appendChild(btnsM);
    ne.appendChild(rowM);

    const rowE = el('div', 'ne-row');
    rowE.appendChild(el('span', 'ne-k', '眼睛'));
    const btnsE = el('div', 'ne-btns');
    const curEye = curE ? curE.state : 'auto';
    [['auto', '自动'], ['open', '睁眼'], ['closed', '闭眼']].forEach(([v, lab]) => {
      const btn = el('button', curEye === v ? 'on' : '', lab);
      btn.onclick = () => applyNoteEye(note, v);
      btnsE.appendChild(btn);
    });
    rowE.appendChild(btnsE);
    ne.appendChild(rowE);
    ne.appendChild(el('div', 'hint', '只改这一个音符；「自动」= 用时间轴 / 发力闭眼的结果'));
    ne.classList.add('on');

    const bar = $('#timeline-bar');
    const barRect = bar.getBoundingClientRect();
    const rollRect = roll.getBoundingClientRect();
    const relX = cx - barRect.left;
    const relY = cy - barRect.top;
    const h = ne.offsetHeight || 130;
    const rollTopRel = rollRect.top - barRect.top;
    // 优先放在音符上方，放不下就放下方；始终留在卷帘区域里，别去盖参数卡
    let top = relY - h - 12;
    if (top < rollTopRel + 4) top = relY + 16;
    top = Math.max(rollTopRel + 4,
                   Math.min(rollTopRel + rollRect.height - h - 4, top));
    if (top < 4) top = 4;
    ne.style.left = Math.max(8, Math.min(barRect.width - 330, relX - 50)) + 'px';
    ne.style.top = top + 'px';
    drawStrip();
  }

  let rollDrag = null;
  roll.addEventListener('pointerdown', (e) => {
    if (!S.meta) return;
    pause();
    if (isTextMode()) {
      const geo = textGeometry();
      const rect = roll.getBoundingClientRect();
      const y = e.clientY - rect.top;
      let zone = 'body';
      if (geo && geo.P) {
        if (y >= geo.ovTop - 6 && y <= geo.ovTop + geo.ovH + 6) zone = 'bar';
        else if (y < geo.ribbonY - 4 || y > geo.ribbonY + geo.ribbonH + 4) zone = 'body';
        else zone = 'ribbon';
      }
      S.textDown = { x: e.clientX, y: e.clientY, zone, moved: false, id: e.pointerId };
      try { roll.setPointerCapture(e.pointerId); } catch (err) { }
      if (zone === 'bar' || zone === 'body') {
        // 顶部进度条 / 时间轴空白处：按下就跳到鼠标所在时间，按住拖动连续跳转
        hideNoteEdit();
        const geo2 = textGeometry();
        if (geo2 && geo2.P) {
          const rect2 = roll.getBoundingClientRect();
          const x = Math.max(0, Math.min(geo2.innerW, e.clientX - rect2.left - geo2.innerL));
          seek((x / geo2.innerW) * geo2.dur);
        }
      }
      return;
    }
    const r = rollRange();
    rollDrag = { x: e.clientX, v0: r.v0, v1: r.v1, moved: false };
    try { roll.setPointerCapture(e.pointerId); } catch (err) { }
  });
  roll.addEventListener('pointermove', (e) => {
    if (isTextMode()) {
      const d = S.textDown;
      if (!d) return;
      const dx = e.clientX - d.x, dy = e.clientY - d.y;
      const geo = textGeometry();
      if (!geo || !geo.P) return;
      const rect = roll.getBoundingClientRect();
      const x = Math.max(0, Math.min(geo.innerW, e.clientX - rect.left - geo.innerL));
      if (d.zone === 'bar' || d.zone === 'body') {
        if (!d.moved && Math.abs(dx) + Math.abs(dy) < 2) return;
        d.moved = true;
        seek((x / geo.innerW) * geo.dur);        // 全曲进度条：自由拖动跳转
        return;
      }
      if (d.zone === 'ribbon') {
        if (!d.moved && Math.abs(dx) < 6) return;
        d.moved = true;                           // 在音节带上拖动 = 当前句内拖动跳转
        hideNoteEdit();
        seek(geo.P.start + (x / geo.innerW) * (geo.P.end - geo.P.start));
      }
      return;
    }
    if (!rollDrag) return;
    const dx = e.clientX - rollDrag.x;
    if (!rollDrag.moved && Math.abs(dx) < 5) return;
    rollDrag.moved = true;
    const m = rollMetrics();
    const span = rollDrag.v1 - rollDrag.v0;
    const dt = (-dx / m.innerW) * span;
    const dur = S.duration || 1;
    let t0 = rollDrag.v0 + dt;
    t0 = Math.max(0, Math.min(dur - span, t0));
    setView({ t0, t1: t0 + span });
    ne.classList.remove('on');
    drawStrip();
  });
  roll.addEventListener('pointerup', (e) => {
    if (isTextMode()) {
      const d = S.textDown;
      S.textDown = null;
      if (!d) return;
      try { roll.releasePointerCapture(d.id); } catch (err) { }
      if (d.zone === 'bar' || d.zone === 'body') return;  // 进度条：按下/拖动时已跳转
      if (d.moved) return;                                 // 拖动跳转完，不弹编辑框
      if (d.zone === 'ribbon') {
        const note = textNoteAt(e.clientX, e.clientY);
        if (note) { openNoteEdit(note, e.clientX, e.clientY); return; }
        hideNoteEdit();
        const geo = textGeometry();
        if (geo && geo.P) {
          const rect = roll.getBoundingClientRect();
          const x = Math.max(0, Math.min(geo.innerW, e.clientX - rect.left - geo.innerL));
          seek(geo.P.start + (x / geo.innerW) * (geo.P.end - geo.P.start));
        }
      }
      return;
    }
    if (!rollDrag) return;
    const moved = rollDrag.moved;
    rollDrag = null;
    if (moved) return;
    const note = rollNoteAt(e.clientX, e.clientY);
    if (note) openNoteEdit(note, e.clientX, e.clientY);
    else { hideNoteEdit(); seek(rollTimeAt(e.clientX)); }
  });
  roll.addEventListener('pointercancel', () => { S.textDown = null; });
  roll.addEventListener('wheel', (e) => {
    if (!S.meta) return;
    if (isTextMode()) return;      // 文本模式：让页面正常滚动，不抢滚轮
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : (e.deltaMode === 2 ? 100 : 1);
    const notches = (e.deltaY * unit) / 100;
    if (!notches) return;
    let changed = true;
    if (e.ctrlKey || e.metaKey) {
      zoomTimeAt(e.clientX, notches < 0 ? 0.82 : 1 / 0.82);   // 向上滚=放大（视窗变窄）
    } else if (e.altKey) {
      zoomPitchAt(e.clientY, notches < 0 ? 1.25 : 1 / 1.25);
    } else if (e.shiftKey) {
      changed = panPitch(-notches);
    } else {
      // 触控板横向滑动也认：deltaX 更大就按横向算
      const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      changed = panTime((d * unit) / 100);   // 向下滚 / 右滑 = 往时间后面走
    }
    if (!changed) return;
    ne.classList.remove('on');
    drawStrip();
  }, { passive: false });
  // 双击音符 = 选中它（不再双击回到全曲；要复位用「全曲」按钮）
  roll.addEventListener('dblclick', (e) => {
    if (isTextMode()) {
      const note = textNoteAt(e.clientX, e.clientY);
      if (note) openNoteEdit(note, e.clientX, e.clientY);
      return;
    }
    const note = rollNoteAt(e.clientX, e.clientY);
    if (note) openNoteEdit(note, e.clientX, e.clientY);
  });
  const fitBtn = $('#roll-fit');
  if (fitBtn) fitBtn.onclick = () => {
    if (isTextMode()) {
      S.textPhrase = 0;
      hideNoteEdit();
      seek(0);
      return;
    }
    setView({ t0: 0, t1: 0, vzoom: 1, vcenter: null });
    hideNoteEdit();
  };
  const zin = $('#roll-zoom-in');
  if (zin) zin.onclick = () => zoomRoll(0.65);
  const zout = $('#roll-zoom-out');
  if (zout) zout.onclick = () => zoomRoll(1.55);

  /* ---------------- 卷帘高度：拖把手调高矮 / 一键收起 ---------------- */
  const ROLL_MIN = 140;
  const ROLL_DEF = 280;
  const ROLL_CHROME = 96;        // 卡片头部 + 把手 + 内边距（实测值，量不到时兜底）
  const WORKSPACE_MIN = 230;     // 顶栏下方至少留给「素材行 + 预览」

  /* 上限按窗口实测算：把顶栏/底栏/内边距/间距/工作区最小高度都扣掉，
     剩下的才给卷帘。窗口拉高可以拖更大，窗口变矮会自动收回。 */
  const rollMax = () => {
    const app = $('.app');
    const top = $('.topbar');
    const dock = $('.dock');
    const card = $('#timeline-bar');
    const cw = roll.getBoundingClientRect().height;
    const chrome = cw > 8
      ? Math.max(ROLL_CHROME, card.getBoundingClientRect().height - cw)
      : ROLL_CHROME;
    const cs = app ? getComputedStyle(app) : null;
    const pad = cs ? parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) : 30;
    const gap = cs ? (parseFloat(cs.rowGap) || 0) : 12;
    const topH = top ? top.getBoundingClientRect().height : 74;
    const dockH = dock ? dock.getBoundingClientRect().height : 176;
    const avail = window.innerHeight - topH - dockH - pad - gap * 3 - WORKSPACE_MIN - chrome;
    return Math.max(ROLL_MIN, Math.round(Math.min(700, avail)));
  };
  const rollStore = () => {
    try { return JSON.parse(localStorage.getItem('lipsync.roll') || '{}') || {}; } catch (err) { return {}; }
  };
  const rollSave = (obj) => {
    try {
      localStorage.setItem('lipsync.roll', JSON.stringify(Object.assign({}, rollStore(), obj)));
    } catch (err) { }
  };
  const rollPref = rollStore();
  let rollH = Math.max(ROLL_MIN, Math.min(rollMax(), Number(rollPref.h) || ROLL_DEF));
  let rollFolded = !!rollPref.collapsed;

  function syncRollHeight() {
    rollH = Math.max(ROLL_MIN, Math.min(rollMax(), Number(rollH) || ROLL_DEF));
    roll.style.height = rollFolded ? '0px' : rollH + 'px';
    $('#timeline-bar').classList.toggle('collapsed', rollFolded);
    if (rollCollapseBtn) rollCollapseBtn.textContent = rollFolded ? '展开 ▴' : '收起 ▾';
    if (!rollFolded) drawStrip();
    requestFrame(true);   // 舞台高度变了，预览图重新按新空间缩放
  }

  let gripDrag = null;
  if (rollGrip) {
    rollGrip.addEventListener('pointerdown', (e) => {
      if (rollFolded) return;
      pause();
      gripDrag = { y: e.clientY, h: rollH };
      rollGrip.classList.add('dragging');
      try { rollGrip.setPointerCapture(e.pointerId); } catch (err) { }
      e.preventDefault();
    });
    rollGrip.addEventListener('pointermove', (e) => {
      if (!gripDrag) return;
      const dy = e.clientY - gripDrag.y;
      if (!dy) return;
      rollH = Math.max(ROLL_MIN, Math.min(rollMax(), gripDrag.h - dy));   // 往上拖 = 变高
      roll.style.height = rollH + 'px';
      ne.classList.remove('on');   // 浮层位置会失效，先收掉
      drawStrip();
    });
    const endGrip = () => {
      if (!gripDrag) return;
      gripDrag = null;
      rollGrip.classList.remove('dragging');
      rollSave({ h: rollH });
      drawStrip();
      requestFrame(true);
    };
    rollGrip.addEventListener('pointerup', endGrip);
    rollGrip.addEventListener('pointercancel', endGrip);
    // 双击把手 = 收起/展开（和右上角按钮一样）
    rollGrip.addEventListener('dblclick', () => {
      if (rollCollapseBtn) rollCollapseBtn.click();
    });
  }
  if (rollCollapseBtn) {
    rollCollapseBtn.onclick = () => {
      rollFolded = !rollFolded;
      hideNoteEdit();
      syncRollHeight();
      rollSave({ collapsed: rollFolded, h: rollH });
      log(rollFolded ? '卷帘已收起；点「展开」随时打开' : '卷帘已展开');
    };
  }
  syncRollHeight();
  // 窗口尺寸变化时重新夹紧高度（拖动窗口会连发 resize，做点防抖）
  let rollResizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(rollResizeTimer);
    rollResizeTimer = setTimeout(syncRollHeight, 140);
  });

  $('#save-as').onclick = async () => {
    const r = await api('pick', { kind: 'output' });
    if (!r.ok || !r.path) return;
    const s = await api('set_output', { path: r.path });
    $('#out-path').textContent = s.output;
    if (s.note) log('输出路径：' + s.note);
  };
  const srtBtn = $('#srt-export');
  if (srtBtn) srtBtn.onclick = () => openSrtExport();
  const mouthBtn = $('#mouth-export');
  if (mouthBtn) mouthBtn.onclick = () => openMouthExport();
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
  // 后台窗口的定时器会被浏览器降频（最慢一分钟一次），服务端看门狗会误判成
  // 「窗口已关」把进程杀掉 —— 渲染跑到一半界面就卡死了。所以这些都补一次心跳。
  let lastBeat = 0;
  const beatSoon = () => {
    const now = Date.now();
    if (now - lastBeat < 1500) return;
    lastBeat = now;
    beat();
  };
  document.addEventListener('visibilitychange', beatSoon);
  window.addEventListener('focus', beatSoon);
  ['pointerdown', 'keydown', 'wheel'].forEach((ev) =>
    window.addEventListener(ev, beatSoon, { passive: true }));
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
  updateFormatHint();
  $('#out-path').textContent = b.output || '—';
  $('#title').textContent = b.title || 'AnonMouth';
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

function setMouthSel(on) {
  if (on && S.mode !== 'overlay') {
    S.mouthSel = false;
    const sw0 = $('#mouthsel');
    if (sw0) sw0.setAttribute('aria-checked', 'false');
    hideMBox();
    log('整图切换模式没有独立嘴巴层：要调整嘴巴请先切回「贴嘴模式」');
    setStatus('整图切换模式不能单独调嘴巴', 'warn');
    return;
  }
  S.mouthSel = !!on;
  if (S.mouthSel) {                   // 三个模式互斥，避免框叠在一起点不到
    if (S.charSel) {
      S.charSel = false;
      const cs = $('#charsel');
      if (cs) cs.setAttribute('aria-checked', 'false');
      hideCBox();
    }
    if (S.bgSel) {
      S.bgSel = false;
      const bs = $('#bgsel');
      if (bs) bs.setAttribute('aria-checked', 'false');
      setBgPanning(false);
    }
  }
  const sw = $('#mouthsel');
  if (sw) sw.setAttribute('aria-checked', String(S.mouthSel));
  if (S.mouthSel) {
    refreshMouthBox();
    log('已出现变换框：拖 ✥ 移动，四角缩放，圆点旋转');
  } else {
    hideMBox();
    api('save_settings');
  }
}

async function refreshMouthBox() {
  if (!S.meta || S.mode !== 'overlay' || S.playing || !S.mouthSel) { hideMBox(); return; }
  const img = $('#screen img');
  if (!img || !img.naturalWidth) { hideMBox(); return; }
  const w = S.frameW || img.naturalWidth;
  let r;
  try { r = await api('mouthbox', { t: S.t, w }); } catch (e) { hideMBox(); return; }
  if (!r.ok || !r.rect) {
    hideMBox();
    if (r && r.error) log('嘴巴变换框取不到位置：' + r.error);
    return;
  }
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
  if (!box) return;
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
  S.format = b.format || S.format;   // 工程里存了格式，别让底部提示与高级区下拉对不上
  updateFormatHint();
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
  const teBtn = $('#text-edit');
  if (teBtn) teBtn.onclick = openTextEdit;
  const tsw = $('#text-mode-sw');
  if (tsw) tsw.onclick = toggleTextMode;
  document.querySelectorAll('[data-canvas]').forEach((b) => {
    b.onclick = () => setCanvasPreset(b.dataset.canvas);
  });
  const chip = $('#cur-track');
  if (chip) chip.onclick = openTracks;   // 顶栏轨道标签也能点开选择
  $('#btn-shapes').onclick = openShapes;
  const bm = $('#btn-manual');
  if (bm) bm.onclick = openManual;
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
  $('#mouthsel').onclick = () => setMouthSel(!S.mouthSel);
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
    S.adv.bg_fit = '铺满';   // 后端也改了，不回写会在下次改参数时被打回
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
  // 右侧三个开关的文字标签也当作点击区域（很多人会直接点「调整嘴巴」四个字）
  document.querySelectorAll('.side-tool').forEach((row) => {
    const sw = row.querySelector('.clay-switch');
    const hint = row.querySelector('.hint');
    if (!sw || !hint) return;
    hint.style.cursor = 'pointer';
    hint.title = '点击开关：' + hint.textContent.trim();
    hint.addEventListener('click', () => sw.click());
  });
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
  updateTrackChip(m);
  const isSub = (m.source === 'subtitle');
  const isTxt = (m.source === 'text' || isSub);
  const rt = $('#roll-title');
  if (rt) rt.textContent = isSub ? '字幕时间轴' : (isTxt ? '文本时间轴' : '钢琴卷帘');
  const rh = $('#roll-hint');
  if (rh) {
    rh.textContent = isTxt
      ? '点/拖上方进度条自由跳转 · 点音节块改口型/眼睛 · 空格播放'
      : '滚轮平移 · Ctrl+滚轮 横向缩放 · Alt+滚轮 纵向缩放 · 双击音符编辑';
  }
  ['#roll-zoom-in', '#roll-zoom-out'].forEach((id) => {
    const b = $(id);
    if (b) b.style.display = isTxt ? 'none' : '';
  });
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

/* 顶栏「当前轨道」：选完轨道立刻能看见，点一下还能再换 */
function updateTrackChip(m) {
  const chip = $('#cur-track');
  if (!chip) return;
  const list = (m && m.tracks) || [];
  if (!list.length) {
    chip.hidden = true;
    chip.textContent = '';
    return;
  }
  const idx = Number(m.track_index) || 0;
  const t = list.find((x) => x.index === idx) || {};
  const nm = t.name || `轨道 ${idx + 1}`;
  chip.hidden = false;
  chip.textContent = list.length > 1
    ? `当前轨道：${nm}（${idx + 1}/${list.length}）`
    : `当前轨道：${nm}`;
  const tip = [m.track, t.singer, t.notes ? `${t.notes} 个音符` : '']
    .filter(Boolean).join(' · ');
  chip.title = list.length > 1 ? `${tip}（点这里切换）` : tip;
}


/* 只导出嘴：给 AE / 剪映 / PR 当合成素材。逐项关掉我们这边的动画。 */
async function openMouthExport() {
  const info = await api('mouth_export_info');
  if (!info || info.ok === false) { log('导不出：' + ((info && info.error) || '未知错误')); return; }
  if (!info.available) {
    log('导不出单独的嘴：' + (info.reason || '需要口型素材'));
    setStatus('只导出嘴未启用', 'warn');
    return;
  }

  const effects = info.effects || [];
  const checked = {};
  effects.forEach((e) => { checked[e.key] = !!e.on; });
  let crop = false;
  let codec = 'prores';
  let fmt = 'mov';              // mov=透明底；mp4=绿幕底（H.264 不支持 alpha）
  let cropInfo = info.crop || null;

  const stem = (() => {
    const cur = ($('#out-path') || {}).textContent || '';
    const base = cur.split(/[\\/]/).pop() || '成片';
    return base.replace(/\.[^.]+$/, '').replace(/_对口型$/, '') || '成片';
  })();
  const outName = () => {
    let n = stem + '_嘴';
    if (crop && cropInfo) {
      const w = cropInfo[2] - cropInfo[0], h = cropInfo[3] - cropInfo[1];
      n += `_${w}x${h}_x${cropInfo[0]}_y${cropInfo[1]}`;
    }
    return n + (fmt === 'mp4' ? '.mp4' : '.mov');
  };

  let outLine = null;
  let refreshInfo = null;
  let fmtHint = null;

  modal('只导出嘴（透明底 / 绿幕，给 AE / 剪映 / PR 合成）',
    '只导出嘴这一层，立绘和背景都不出。只有检测到口型素材（贴嘴模式的 a/i/u/e/o 小图）才能启用。'
    + '下面每一项是「现在会烘焙进嘴里的动画」，关掉它这次导出就不带——你在 AE 里自己做动作时，'
    + '应该把跟随身体的都关掉。',
    (body) => {
      const list = el('div', 'mouth-fx');
      effects.forEach((e) => {
        const row = el('div', 'mouth-fx-row');
        const left = el('div', 'mouth-fx-k');
        left.append(el('div', 't', e.label), el('div', 'd', e.detail || ''));
        const sw = el('button', 'clay-switch tiny');
        sw.setAttribute('aria-checked', String(checked[e.key]));
        sw.onclick = () => {
          checked[e.key] = !checked[e.key];
          sw.setAttribute('aria-checked', String(checked[e.key]));
          row.classList.toggle('off', !checked[e.key]);
          if (refreshInfo) refreshInfo();
        };
        row.classList.toggle('off', !checked[e.key]);
        row.append(left, sw);
        list.appendChild(row);
      });
      body.appendChild(list);

      const quick = el('div', 'srt-row');
      quick.appendChild(el('span', 'k', '快捷'));
      const qbtns = el('div', 'srt-btns');
      const allOff = el('button', '', '全部关闭');
      allOff.onclick = () => {
        effects.forEach((e, i) => {
          checked[e.key] = false;
          const row = list.children[i];
          row.classList.add('off');
          row.querySelector('.clay-switch').setAttribute('aria-checked', 'false');
        });
        if (refreshInfo) refreshInfo();
      };
      const allOn = el('button', '', '恢复工程设置');
      allOn.onclick = () => {
        effects.forEach((e, i) => {
          checked[e.key] = !!e.on;
          const row = list.children[i];
          row.classList.toggle('off', !e.on);
          row.querySelector('.clay-switch').setAttribute('aria-checked', String(!!e.on));
        });
        if (refreshInfo) refreshInfo();
      };
      qbtns.append(allOff, allOn);
      quick.appendChild(qbtns);
      body.appendChild(quick);

      const r2 = el('div', 'srt-row');
      r2.appendChild(el('span', 'k', '范围'));
      const rbtns = el('div', 'srt-btns');
      const mkRange = (v, lab) => {
        const b = el('button', v === (crop ? 'crop' : 'full') ? 'on' : '', lab);
        b.dataset.range = v;
        b.onclick = () => {
          crop = v === 'crop';
          rbtns.querySelectorAll('button').forEach((x) => {
            x.classList.toggle('on', x.dataset.range === (crop ? 'crop' : 'full'));
          });
          if (outLine) outLine.textContent = '输出：' + outName();
        };
        rbtns.appendChild(b);
      };
      mkRange('full', `全画布 ${info.canvas ? info.canvas[0] + '×' + info.canvas[1] : ''}`);
      if (cropInfo) {
        const w = cropInfo[2] - cropInfo[0], h = cropInfo[3] - cropInfo[1];
        mkRange('crop', `裁到嘴部 ${w}×${h} @ (${cropInfo[0]},${cropInfo[1]})`);
      }
      r2.appendChild(rbtns);
      body.appendChild(r2);

      const r3 = el('div', 'srt-row');
      r3.appendChild(el('span', 'k', '编码'));
      const cbtns = el('div', 'srt-btns');
      [['prores', 'ProRes 4444（AE/PR 稳）'], ['qtrle', 'qtrle（体积小）']].forEach(([v, lab]) => {
        const b = el('button', v === codec ? 'on' : '', lab);
        b.dataset.codec = v;
        b.onclick = () => {
          codec = v;
          cbtns.querySelectorAll('button').forEach((x) => {
            x.classList.toggle('on', x.dataset.codec === v);
          });
        };
        cbtns.appendChild(b);
      });
      r3.appendChild(cbtns);
      body.appendChild(r3);

      // 输出格式：MOV 保留透明通道；MP4 只能绿幕底（H.264 无 alpha）
      const rfmt = el('div', 'srt-row');
      rfmt.appendChild(el('span', 'k', '格式'));
      const fbtns = el('div', 'srt-btns');
      [['mov', 'MOV（透明底）'], ['mp4', 'MP4（绿幕底）']].forEach(([v, lab]) => {
        const b = el('button', v === fmt ? 'on' : '', lab);
        b.dataset.fmt = v;
        b.onclick = () => {
          fmt = v;
          fbtns.querySelectorAll('button').forEach((x) => {
            x.classList.toggle('on', x.dataset.fmt === v);
          });
          if (v === 'mp4') r3.style.display = 'none';
          else r3.style.display = '';
          if (fmtHint) {
            fmtHint.textContent = v === 'mp4'
              ? 'MP4（H.264）不支持透明通道：会导出纯绿幕底（#00FF00），在 AE/PR/剪映里抠掉绿色即可；要真透明请选 MOV。'
              : 'MOV 保留透明通道（ProRes 4444 / qtrle），可直接叠在 AE / PR / 剪映上。';
          }
          if (outLine) outLine.textContent = '输出：' + outName();
        };
        fbtns.appendChild(b);
      });
      rfmt.appendChild(fbtns);
      body.appendChild(rfmt);
      fmtHint = el('div', 'hint', 'MOV 保留透明通道（ProRes 4444 / qtrle），可直接叠在 AE / PR / 剪映上。');
      body.appendChild(fmtHint);

      let infoTimer = null;
      refreshInfo = () => {
        clearTimeout(infoTimer);
        infoTimer = setTimeout(async () => {
          const dis = effects.filter((e) => !checked[e.key]).map((e) => e.key);
          const ni = await api('mouth_export_info', { disable: dis });
          if (ni && ni.ok && ni.available && ni.crop) {
            cropInfo = ni.crop;
            const w = cropInfo[2] - cropInfo[0], h = cropInfo[3] - cropInfo[1];
            const cb = [...rbtns.querySelectorAll('button')].find(
              (b) => b.dataset.range === 'crop');
            if (cb) cb.textContent = `裁到嘴部 ${w}×${h} @ (${cropInfo[0]},${cropInfo[1]})`;
          }
          if (outLine) outLine.textContent = '输出：' + outName();
        }, 260);
      };

      outLine = el('div', 'hint mouth-out', '输出：' + outName());
      body.appendChild(outLine);
      if (!cropInfo) {
        body.appendChild(el('div', 'hint', '（这条时间轴算不出嘴部范围，只能导全画布）'));
      }
      body.appendChild(el('div', 'hint',
        '提示：要自己在 AE 里动身体，就「全部关闭」——嘴只做口型开合、位置固定，'
        + '你在那边把它 parent 到脸上；如果 AE 里身体是静止立绘，就保持开启，位置就是对的。'));
    },
    async () => {
      const disable = effects.filter((e) => !checked[e.key]).map((e) => e.key);
      await start(false, { mouth_only: true, disable, crop, codec, fmt });
    }, '开始导出');
}

function openSrtExport() {
  if (!S.meta || !S.duration) { log('还没有素材/乐谱，导不出字幕'); return; }
  const isTxt = isTextMode();
  const tracks = isTxt
    ? [{ index: 0, name: isSubtitleMode() ? '字幕文件' : '台词文本', singer: '',
         notes: (S.notes || []).length, duration: S.duration }]
    : (S.meta.tracks || []);
  if (!tracks.length) { log('这个工程没有可导出的轨道'); return; }

  let mode = 'line';        // line=按句合并；syllable=每个音符一条
  let gap = '0.3';
  let space = false;
  let track = (typeof S.meta.track_index === 'number' ? S.meta.track_index : 0);
  let box = null;
  let caseEl = null;
  let gapTimer = null;

  const trackLabel = (i) => {
    const t = tracks.find((x) => x.index === i);
    if (!t) return '轨道 ' + (i + 1);
    return `${t.name}${(!isTxt && t.singer) ? ' · ' + t.singer : ''}（${t.notes} ${isTxt ? '音节' : '音符'} · ${Math.round(t.duration)}s）`;
  };

  const refresh = async () => {
    if (!caseEl) return;
    caseEl.style.color = '';
    caseEl.textContent = '正在算…';
    const r = await api('srt_preview', {
      track, mode, gap: parseFloat(gap) || 0.3, space,
    });
    if (!caseEl) return;
    if (!r.ok) {
      caseEl.style.color = '#c0392b';
      caseEl.textContent = '这条轨道导不出字幕：' + (r.error || '没有歌词');
      return;
    }
    const sample = (r.sample && r.sample[0]) ? `，例如「${r.sample[0]}」` : '';
    caseEl.textContent = `${trackLabel(track)} → ${r.count} 条（${r.first}s–${r.last}s）${sample}`;
  };

  const pickMode = (val) => {
    mode = val;
    if (box) {
      box.querySelectorAll('[data-srt-mode]').forEach((b) => {
        b.classList.toggle('on', b.dataset.srtMode === val);
      });
    }
    refresh();
  };

  modal('导出字幕 SRT',
    '歌词一律用工程里写的原文（罗马音就是罗马音），时间和成片用同一套校准结果。',
    (body) => {
      box = body;
      const r1 = el('div', 'srt-row');
      r1.appendChild(el('span', 'k', '模式'));
      const btns = el('div', 'srt-btns');
      [['line', '按句合并（推荐）'], ['syllable', '逐音节（每音符一条）']].forEach(([v, lab]) => {
        const b = el('button', v === mode ? 'on' : '', lab);
        b.dataset.srtMode = v;
        b.onclick = () => pickMode(v);
        btns.appendChild(b);
      });
      r1.appendChild(btns);
      body.appendChild(r1);

      const r0 = el('div', 'srt-row srt-row-top');
      r0.appendChild(el('span', 'k', '轨道'));
      const list = el('div', 'srt-tracks');
      tracks.forEach((t) => {
        const item = el('div', 'track-item' + (t.index === track ? ' on' : ''));
        const radio = el('div', null, t.index === track ? '●' : '○');
        const mid = el('div');
        mid.append(el('div', null, `${t.index + 1}. ${t.name}`),
                   el('div', 'meta',
                      `${isTxt ? '台词模式' : (t.singer || '无音色')} · ${t.notes} ${isTxt ? '音节' : '音符'} · ${Math.round(t.duration)}s` +
                      (!isTxt && t.index === S.meta.track_index ? ' · 当前轨道' : '')));
        item.append(radio, mid, el('div', 'hint', ''));
        item.onclick = () => {
          track = t.index;
          [...list.children].forEach((c) => {
            c.classList.remove('on');
            c.firstChild.textContent = '○';
          });
          item.classList.add('on');
          radio.textContent = '●';
          refresh();
        };
        list.appendChild(item);
      });
      r0.appendChild(list);
      body.appendChild(r0);
      // 选中的那条如果在列表外面，先滚到可见位置（否则不知道在导哪条轨道）
      requestAnimationFrame(() => {
        const on = list.querySelector('.track-item.on');
        if (on) on.scrollIntoView({ block: 'nearest' });
      });

      const r2 = el('div', 'srt-row');
      r2.appendChild(el('span', 'k', '断句'));
      const gi = el('input', 'clay-input');
      gi.type = 'text'; gi.value = gap; gi.style.width = '70px';
      gi.oninput = () => {
        gap = gi.value;
        clearTimeout(gapTimer);
        gapTimer = setTimeout(refresh, 400);
      };
      r2.append(gi, el('span', 'hint', isTxt
        ? '台词模式按行导出（逐音节模式才拆到音节）'
        : '停顿超过这么多秒就断成下一条（按句模式有效）'));
      body.appendChild(r2);

      const r3 = el('label', 'ck-row');
      const sw = el('button', 'clay-switch tiny');
      sw.setAttribute('aria-checked', 'false');
      sw.onclick = () => {
        space = !space;
        sw.setAttribute('aria-checked', String(space));
        refresh();
      };
      r3.append(sw, el('span', null, '音节之间加空格（交给 AI 再匹配时建议开）'));
      body.appendChild(r3);

      caseEl = el('div', 'hint srt-case', '');
      body.appendChild(caseEl);
      refresh();
    },
    async () => {
      const p = await pickPath('subtitle_out');
      if (!p) return;
      const r = await api('export_srt', {
        path: p, mode, gap: parseFloat(gap) || 0.3, space, track,
      });
      if (!r.ok) { log('导出字幕失败：' + (r.error || '')); return; }
      log(`已导出字幕 ${r.count} 条（${r.mode === 'syllable' ? '逐音节' : '按句'}，`
          + `轨道「${trackLabel(track)}」，${r.first}s–${r.last}s）：` + r.path);
      setStatus('字幕已导出');
    }, '选择位置并导出');
}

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
      const r = await api('set_track', { index: picked });
      const b = await api('boot');
      S.spec = b.spec;
      renderAssets();
      await prepare();
      if (r && r.output) $('#out-path').textContent = r.output;
      log(`已切换到轨道 ${picked + 1}${r && r.track ? `「${r.track}」` : ''}`
          + '，输出名已跟着轨道改');
    }, '用这条轨道');
}

/* ================= 参数映射表 ================= */

const MOD_SRC = [['velocity', '音符力度'], ['dynamics', '力度'], ['loudness', '响度'],
                 ['pitch', '音高'], ['opening', '口型开合'], ['tension', '张力'],
                 ['breathiness', '气声'], ['accent', '重音'], ['pitchBend', '弯音']];

/* 前端的 S.adv 会被 applyParams() 全量提交给后端，所以任何「后端改了 advanced」
   的操作都必须回写 S.adv，否则下一次点任何参数（比如应用建议值）就会把它覆盖回去。 */
function currentModLinks() {
  const raw = S.adv ? S.adv.mod_links : null;
  if (Array.isArray(raw)) return raw;
  if (typeof raw === 'string' && raw.trim()) {
    try { return JSON.parse(raw); } catch (e) { /* 坏 JSON 当空 */ }
  }
  return Array.isArray(S.bootModLinks) ? S.bootModLinks : [];
}

function openModMap() {
  const cur = currentModLinks();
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
      // 关键：回写 S.adv，否则下一次 applyParams() 会用旧映射覆盖掉刚设的
      S.adv.mod_links = JSON.stringify(r.links);
      await api('save_settings');
      await prepare();
      refreshModSummary();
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
          // 后端已改 spec，前端跟着改，否则下次 set_spec() 会把新口型覆盖掉
          S.spec.custom_shapes = r.shapes;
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
      // 删掉的自定义口型要真的落到后端（否则只在弹窗里消失）
      for (const name of Object.keys(custom)) {
        if (!(name in pending)) await api('remove_custom_shape', { name });
      }
      const ms = await api('set_mouth_scales', { scales: newScales });
      if (ms.ok) S.adv.mouth_scales = JSON.stringify(ms.scales);
      S.spec.custom_shapes = pending;
      await api('save_settings');
      await prepare();
      log('口型设置已更新');
    });
}

/* ================= 逐个手动导入（自动识别不动，只覆盖手动槽位） ================= */

async function openManual() {
  const info = await api('manual_info');
  if (!info.ok) { log('打开「逐个手动导入」失败：' + (info.error || '')); return; }
  const drafts = JSON.parse(JSON.stringify(info.drafts || {}));
  ['overlay', 'swap'].forEach((m) => {
    if (!drafts[m]) drafts[m] = { character: '', blink: '', mouths: {} };
    drafts[m].mouths = drafts[m].mouths || {};
  });
  let active = info.mode === 'swap' ? 'swap' : 'overlay';
  let errMsg = '';

  const VOWELS = ['A', 'I', 'U', 'E', 'O'];
  const VARIANTS = ['A2', 'I2', 'U2', 'E2', 'O2'];
  const VLABEL = { A: 'a', I: 'i', U: 'u', E: 'e', O: 'o' };

  modal('逐个手动导入', '自动识别保持原样；这里指定的文件会覆盖对应槽位。睁眼立绘必选，闭眼立绘与口型变体可选。',
    (body) => {
      const draw = () => {
        body.innerHTML = '';
        const tabs = el('div', 'seg manual-tabs');
        [['overlay', '贴嘴模式 · 小嘴图'], ['swap', '整图切换 · 完整立绘']].forEach(([m, label]) => {
          const b = el('button', 'seg-btn' + (active === m ? ' on' : ''), label);
          b.type = 'button';
          b.onclick = () => { active = m; errMsg = ''; draw(); };
          tabs.appendChild(b);
        });
        body.appendChild(tabs);

        const d = drafts[active];
        d.mouths = d.mouths || {};
        body.appendChild(el('div', 'manual-note', active === 'swap'
          ? '睁眼立绘 = 睁眼闭嘴的完整立绘；各口型 = 张嘴的完整立绘；闭眼立绘可选（眨眼时用这一张闭眼闭嘴兜底）。'
          : '睁眼立绘 = 没有嘴的立绘；各口型 = 小嘴 PNG（a/i/u/e/o）；闭嘴与闭眼立绘可选。'));

        const get = (slot) => slot === 'character' ? (d.character || '')
          : slot === 'blink' ? (d.blink || '') : (d.mouths[slot] || '');
        const set = (slot, v) => {
          if (slot === 'character') d.character = v;
          else if (slot === 'blink') d.blink = v;
          else if (v) d.mouths[slot] = v;
          else delete d.mouths[slot];
        };
        const addSec = (title) => { body.appendChild(el('div', 'manual-sec-title', title)); };
        const addRow = (slot, label, badge, badgeCls) => {
          const row = el('div', 'manual-row');
          const k = el('div', 'mk');
          k.appendChild(el('span', null, label));
          if (badge) k.appendChild(el('span', 'mbadge ' + (badgeCls || ''), badge));
          const val = get(slot);
          const v = el('div', 'mv' + (val ? '' : ' empty'), val ? baseName(val) : '未指定');
          v.title = val || '';
          const ops = el('div', 'mops');
          const pick = el('button', 'clay-btn ghost small', '选择…');
          pick.type = 'button';
          pick.onclick = async () => {
            const r = await api('pick', { kind: 'image' });
            if (!r.ok || !r.path) return;
            set(slot, r.path);
            errMsg = '';
            draw();
          };
          ops.appendChild(pick);
          if (val) {
            const clr = el('button', 'clay-btn ghost small', '✕');
            clr.type = 'button';
            clr.title = '清除';
            clr.onclick = () => { set(slot, ''); errMsg = ''; draw(); };
            ops.appendChild(clr);
          }
          row.append(k, v, ops);
          body.appendChild(row);
        };

        addSec('立绘');
        addRow('character', active === 'swap' ? '睁眼立绘（闭嘴整图）' : '睁眼立绘（无嘴）', '必选', 'req');
        addRow('blink', active === 'swap' ? '闭眼立绘（闭眼闭嘴）' : '闭眼立绘（无嘴闭眼）', '可选', 'opt');

        addSec('口型（至少填一个元音，建议 a / i / u / e / o 全填）');
        const mouthSlots = VOWELS.map((k) => [k, '口型 ' + VLABEL[k]]);
        if (active === 'overlay') mouthSlots.push(['closed', '闭嘴 closed']);
        mouthSlots.forEach(([slot, label]) => addRow(slot, label,
          slot === 'closed' ? '可选' : '', slot === 'closed' ? 'opt' : ''));

        addSec('口型变体（可选）');
        const extraVars = Object.keys(d.mouths).filter((k) =>
          /^[AIUEO]\d+$/.test(k) && !VARIANTS.includes(k));
        [...VARIANTS, ...extraVars].forEach((slot) =>
          addRow(slot, '变体 ' + slot.toLowerCase(), '可选', 'opt'));

        if (errMsg) body.appendChild(el('div', 'manual-err', errMsg));
      };
      draw();
    },
    async () => {
      const d = drafts[active];
      errMsg = '';
      if (!d.character) { errMsg = '请先指定「睁眼立绘」'; draw(); throw new Error(errMsg); }
      const r = await api('set_manual_slots', {
        mode: active, character: d.character, blink: d.blink || '',
        mouths: d.mouths || {},
      });
      if (!r.ok) { errMsg = r.error || '保存失败'; draw(); throw new Error(errMsg); }
      S.spec = r.spec;
      renderAssets();
      await api('save_settings');
      await prepare();
      log('已按手动指定的立绘/口型更新：' + baseName(r.spec.character || ''));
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
  // 第一步：整批全部上传完。一次拖 15 张整图时如果上传一张就立刻 group_from_file，
  // 最先到的是「睁眼张嘴X」而没有基础立绘，会被当成不完整组甚至把识别弄崩。
  const batch = [];
  for (const f of files) {
    const ext = ('.' + (f.name.split('.').pop() || '')).toLowerCase();
    const kind = EXT_KIND[ext];
    if (!kind) { log('不认识的文件：' + f.name); continue; }
    log('导入 ' + f.name + `（${(f.size / 1048576).toFixed(1)} MB）…`);
    const up = await uploadFile(f);
    if (!up.ok) { log('导入失败：' + (up.error || '')); setStatus('导入失败', 'bad'); continue; }
    batch.push({ f, kind, up });
  }
  if (!batch.length) return;
  setStatus('素材就绪');
  // 第二步：全部落盘后再逐个套用识别（此时同组 15 张都在 .uploads 里，一次就能认全）
  for (const { f, kind, up } of batch) {
    if (kind === 'image') {
      const stem = f.name.replace(/\.[^.]+$/, '');
      // ① 预览帧（浏览器拖预览图产生的 frame.jpg）：直接拒绝，别动任何槽位
      if (/^frame$/i.test(stem)) {
        log('忽略：这是预览画面，不是素材文件');
        continue;
      }
      // ② 嘴零件（a1 / E2 / 闭嘴）：交给后端统一收进「口型」文件夹，绝不占立绘
      if (/^(a|i|u|e|o|closed|闭嘴|闭口)[0-9]*$/i.test(stem)) {
        const gm = await api('apply_group', { path: up.path });
        if (gm && gm.ok !== false) {
          S.spec = gm.spec;
          renderAssets();
          scheduleApply(true);
          log('已收进口型文件夹（当前共 ' + (gm.mouth_count || 0) + ' 个口型）');
        }
        continue;
      }
      // ③ 其余按命名找整组（睁眼/闭眼 + 张嘴a/i/u/e/o）
      const g = await api('apply_group', { path: up.path });
      if (!g || g.ok === false) {
        log((g && g.error) || '导入失败（服务没返回结果，看看启动器窗口里的报错）');
        continue;
      }
      if (g.mouth_only) {
        await setAsset('mouth', up.path);
        log('已收进口型文件夹（当前共 ' + (g.mouth_count || 0) + ' 个口型）');
        continue;
      }
      if (g.grouped) {
        S.spec = g.spec;
        renderAssets();
        scheduleApply(true);
        log('已按命名自动补齐整组：' + f.name);
      } else {
        await setAsset('character', up.path);
        log('已换成立绘：' + f.name + '（这张没配成套的整图，自动用贴嘴模式）');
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
    const t = Array.from((e.dataTransfer && e.dataTransfer.types) || []);
    if (t.includes('Files')) S.innerDrag = false;   // 真有文件进来，内部拖拽标记作废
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
    const hasFiles = types.includes('Files');
    if (!hasFiles && (S.innerDrag || types.includes('text/html') ||
                      types.includes('text/uri-list') || types.includes('text/plain'))) return;
    // 真有文件进来：之前"拖了预览图"的标记一律作废。
    // 以前这个标记一旦因为 dragend 没触发而卡住，后面所有拖入都会被当成
    // 「这是预览画面」静默丢掉 —— 表现就是「换了立绘没反应」。
    S.innerDrag = false;
    const items = dt ? dt.files : null;
    if (!items || !items.length) {
      // 拖的是文件夹：浏览器不给完整路径，只能引导去用文件夹选择
      let hasDir = false;
      try {
        hasDir = Array.from(dt.items || []).some((it) => {
          const en = it && it.webkitGetAsEntry && it.webkitGetAsEntry();
          return en && en.isDirectory;
        });
      } catch (err) { hasDir = false; }
      if (hasDir) {
        log('拖文件夹拿不到里面的路径：口型请点「口型」那一行的「文件夹…」，'
            + '整套素材请点顶部「① 选择项目文件夹」');
      } else {
        log('没有收到文件：拖的时候选图片/音频/midi 文件本身，不要拖文件夹');
      }
      return;
    }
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
  if (!box) return;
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
