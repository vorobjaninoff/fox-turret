// Страница управления турелью для телефона. Плата отдаёт её по адресу http://turret.local/
// Всё в одном файле, без интернета: HTML + CSS + JS.
#pragma once
#include <Arduino.h>

const char WEB_UI_HTML[] PROGMEM = R"rawliteral(<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<meta name="theme-color" content="#14110f">
<title>Fox Turret</title>
<style>
:root{
  --bg:#f6f3ee; --card:#fffdf9; --ink:#1d1a17; --muted:#7a7068; --line:#e3ddd4;
  --accent:#e0661b; --accent-ink:#fff; --ok:#2f8a4c; --bad:#c23b2b; --pad:#efe9e0; --grid:#d9d1c5;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#14110f; --card:#1d1916; --ink:#f1ebe3; --muted:#9c9187; --line:#2e2823;
    --accent:#f07a2c; --accent-ink:#1a0f07; --ok:#5cc27d; --bad:#ef6a57; --pad:#231e1a; --grid:#3a322b;
  }
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.35 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:460px;margin:0 auto;padding:12px 16px 28px;display:flex;flex-direction:column;gap:12px}
header{display:flex;align-items:center;justify-content:space-between}
h1{font-size:19px;margin:0;letter-spacing:.2px}
.link{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--bad)}
.dot.on{background:var(--ok)}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:12px}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px}
.stat .v{font-size:17px;font-variant-numeric:tabular-nums;margin-top:2px}
#pad{position:relative;width:100%;aspect-ratio:1;border-radius:14px;background:var(--pad);
  touch-action:none;overflow:hidden;cursor:crosshair;
  background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);
  background-size:25% 25%;background-position:-1px -1px}
.mk{position:absolute;transform:translate(-50%,-50%);pointer-events:none}
#tgt{width:34px;height:34px;border:2px solid var(--accent);border-radius:50%}
#tgt::before,#tgt::after{content:"";position:absolute;background:var(--accent)}
#tgt::before{left:50%;top:-8px;bottom:-8px;width:2px;margin-left:-1px}
#tgt::after{top:50%;left:-8px;right:-8px;height:2px;margin-top:-1px}
#cur{width:14px;height:14px;border-radius:50%;background:var(--ink);opacity:.8}
#park{width:10px;height:10px;border:2px dashed var(--muted);border-radius:50%}
.padhint{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-top:6px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--ink);
  border-radius:12px;padding:10px 12px;min-height:44px;touch-action:manipulation}
button:active{transform:scale(.97)}
button.sel{background:var(--ink);color:var(--bg);border-color:var(--ink)}
button:disabled{opacity:.4}
.dpad{display:grid;grid-template-columns:repeat(3,56px);grid-template-rows:repeat(3,48px);gap:6px}
.dpad button{padding:0;font-size:20px}
.ctl{display:flex;gap:14px;align-items:center;justify-content:space-between}
.side{display:flex;flex-direction:column;gap:8px;flex:1}
.lbl{font-size:12px;color:var(--muted);margin-bottom:4px}
input[type=range]{width:100%;accent-color:var(--accent)}
.fire{display:flex;flex-direction:column;gap:10px}
#fireBtn{background:var(--accent);color:var(--accent-ink);border:none;font-size:18px;font-weight:600;min-height:56px}
#armBtn.sel{background:var(--bad);border-color:var(--bad);color:#fff}
.toggles{display:flex;gap:16px;font-size:13px;color:var(--muted)}
.toggles label{display:flex;gap:6px;align-items:center}
#toast{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);background:var(--ink);color:var(--bg);
  padding:10px 14px;border-radius:12px;font-size:14px;opacity:0;transition:opacity .2s;pointer-events:none;max-width:90vw}
#toast.show{opacity:1}
</style>
</head>
<body>
<main>
  <header>
    <h1>🦊 Fox Turret</h1>
    <div class="link"><span id="linkDot" class="dot"></span><span id="linkTxt">нет связи</span></div>
  </header>

  <section class="card stats">
    <div class="stat"><div class="k">Поворот</div><div class="v" id="sPan">—</div></div>
    <div class="stat"><div class="k">Наклон</div><div class="v" id="sTilt">—</div></div>
    <div class="stat"><div class="k">Сервы</div><div class="v" id="sServo">—</div></div>
    <div class="stat"><div class="k">Клапан</div><div class="v" id="sValve">—</div></div>
    <div class="stat"><div class="k">Пауза</div><div class="v" id="sCool">—</div></div>
    <div class="stat"><div class="k">Темп.</div><div class="v" id="sTemp">—</div></div>
  </section>

  <section class="card">
    <div id="pad">
      <div class="mk" id="park"></div>
      <div class="mk" id="cur"></div>
      <div class="mk" id="tgt"></div>
    </div>
    <div class="padhint"><span>Веди пальцем — турель едет следом</span><span>⦿ — парковка</span></div>
  </section>

  <section class="card ctl">
    <div class="dpad">
      <span></span><button data-d="up">▲</button><span></span>
      <button data-d="left">◀</button><button id="parkBtn" title="В парковку">⌂</button><button data-d="right">▶</button>
      <span></span><button data-d="down">▼</button><span></span>
    </div>
    <div class="side">
      <div>
        <div class="lbl">Шаг</div>
        <div class="row" id="steps"><button data-s="1">1°</button><button data-s="5" class="sel">5°</button><button data-s="10">10°</button></div>
      </div>
      <div>
        <div class="lbl">Скорость: <span id="spdTxt">—</span> °/с</div>
        <input type="range" id="spd" min="10" max="600" step="10">
      </div>
    </div>
  </section>

  <section class="card fire">
    <div class="row" id="durs"><span class="lbl" style="margin:0 6px 0 0">Длительность</span>
      <button data-ms="300" class="sel">0.3 с</button><button data-ms="800">0.8 с</button><button data-ms="1500">1.5 с</button></div>
    <div class="row">
      <button id="armBtn" style="flex:1">Взвести</button>
      <button id="fireBtn" style="flex:2" disabled>💦 Огонь</button>
    </div>
    <div class="row"><button id="valveBtn" style="flex:1">Клапан (тест): открыть</button></div>
  </section>

  <section class="toggles">
    <label><input type="checkbox" id="invPan"> зеркально ⇄</label>
    <label><input type="checkbox" id="invTilt"> зеркально ⇅</label>
  </section>
</main>
<div id="toast"></div>

<script>
const $ = id => document.getElementById(id);
const store = { get(k){ try{ return localStorage.getItem(k) }catch(e){ return null } },
                set(k,v){ try{ localStorage.setItem(k,v) }catch(e){} } };
let st = null, tgt = null, step = 5, fireMs = 300, armed = false;
let dragging = false, lastUserCmd = 0, inflight = false;
const inv = { pan: store.get('invPan') === '1', tilt: store.get('invTilt') === '1' };
$('invPan').checked = inv.pan; $('invTilt').checked = inv.tilt;

const REASONS = {
  refused_cooldown: 'Пауза между выстрелами — подожди',
  refused_frost: 'Мороз: стрельба заблокирована',
  refused_sector: 'Вне сектора: туда вода уйдёт к соседям',
  refused_already_firing: 'Уже стреляет',
  refused_servos_off: 'Сервы отпущены — сначала наведись',
  refused_servos_settling: 'Сервы только что взяты — секунду',
};

function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show');
  clearTimeout(toast.h); toast.h=setTimeout(()=>t.classList.remove('show'),2200); }

function setLink(ok){ $('linkDot').classList.toggle('on',ok); $('linkTxt').textContent = ok ? 'на связи' : 'нет связи'; }

async function api(path){
  const c = new AbortController(); const h = setTimeout(()=>c.abort(), 2500);
  try {
    const r = await fetch(path, {signal:c.signal, cache:'no-store'});
    const j = await r.json(); onStatus(j); return j;
  } catch(e){ setLink(false); return null; }
  finally { clearTimeout(h); }
}

const clamp = (v,a,b) => Math.min(b, Math.max(a, v));
function toPad(pan, tilt){
  let fx = (pan - st.pan_min) / (st.pan_max - st.pan_min);
  let fy = (st.tilt_max - tilt) / (st.tilt_max - st.tilt_min);
  if (inv.pan) fx = 1 - fx; if (inv.tilt) fy = 1 - fy;
  return [clamp(fx,0,1)*100, clamp(fy,0,1)*100];
}
function fromPad(fx, fy){
  if (inv.pan) fx = 1 - fx; if (inv.tilt) fy = 1 - fy;
  return [Math.round(st.pan_min + fx*(st.pan_max - st.pan_min)),
          Math.round(st.tilt_max - fy*(st.tilt_max - st.tilt_min))];
}
function place(el, pan, tilt){ const [x,y] = toPad(pan,tilt); el.style.left = x+'%'; el.style.top = y+'%'; }

function draw(){
  if (!st) return;
  place($('park'), st.park_pan, st.park_tilt);
  place($('cur'), st.pan, st.tilt);
  if (tgt) place($('tgt'), tgt[0], tgt[1]);
}

function onStatus(j){
  st = j; setLink(true);
  if (j.rssi !== undefined) {  // сила Wi-Fi, dBm: ближе к нулю — лучше
    const q = j.rssi >= -60 ? 'отлично' : j.rssi >= -70 ? 'хорошо' : j.rssi >= -80 ? 'слабо' : 'очень слабо';
    $('linkTxt').textContent = `на связи · ${j.rssi} dBm (${q})`;
  }
  // Цель с платы (например, сторож отправил в парковку) — если пользователь сейчас не управляет.
  if (!dragging && Date.now() - lastUserCmd > 1500) tgt = [j.target_pan, j.target_tilt];
  $('sPan').textContent = j.pan.toFixed(0)+'°';
  $('sTilt').textContent = j.tilt.toFixed(0)+'°';
  $('sServo').textContent = j.servos_on ? 'держат' : 'отпущены';
  $('sValve').textContent = j.valve_open ? 'ОТКРЫТ' : 'закрыт';
  $('sCool').textContent = j.cooldown_ms > 0 ? (j.cooldown_ms/1000).toFixed(1)+' с' : '—';
  $('sTemp').textContent = j.temp_c === null ? 'нет датч.' : j.temp_c.toFixed(1)+'°';
  if (document.activeElement !== $('spd')) { $('spd').min = Math.max(10, j.speed_min); $('spd').max = j.speed_max; $('spd').value = j.speed; }
  $('spdTxt').textContent = j.speed;
  $('fireBtn').disabled = !armed || j.cooldown_ms > 0 || j.valve_open || j.frost_block;
  $('valveBtn').textContent = j.valve_open ? 'Клапан (тест): ЗАКРЫТЬ' : 'Клапан (тест): открыть';
  if (j.result && REASONS[j.result]) toast(REASONS[j.result]);
  draw();
}

// Наведение: шлём не чаще, чем раз в 120 мс, всегда последнюю цель.
let pending = null;
function aim(pan, tilt){
  if (!st) return;
  tgt = [clamp(pan, st.pan_min, st.pan_max), clamp(tilt, st.tilt_min, st.tilt_max)];
  lastUserCmd = Date.now(); pending = tgt; draw(); flush();
}
async function flush(){
  if (inflight || !pending) return;
  const [p,t] = pending; pending = null; inflight = true;
  await api(`/aim?pan=${p}&tilt=${t}`);
  inflight = false;
  if (pending) setTimeout(flush, 120);
}

const pad = $('pad');
function padEvent(e){
  const r = pad.getBoundingClientRect();
  const fx = clamp((e.clientX - r.left) / r.width, 0, 1), fy = clamp((e.clientY - r.top) / r.height, 0, 1);
  const [p,t] = fromPad(fx, fy); aim(p, t);
}
pad.addEventListener('pointerdown', e => { if(!st) return; dragging = true; pad.setPointerCapture(e.pointerId); padEvent(e); });
pad.addEventListener('pointermove', e => { if (dragging) padEvent(e); });
['pointerup','pointercancel'].forEach(n => pad.addEventListener(n, () => { dragging = false; lastUserCmd = Date.now(); }));

document.querySelectorAll('[data-d]').forEach(b => b.addEventListener('click', () => {
  if (!st) return;
  const base = tgt || [st.target_pan, st.target_tilt];
  const sp = inv.pan ? -1 : 1, stl = inv.tilt ? -1 : 1;
  const d = b.dataset.d;
  aim(base[0] + (d==='right' ? step*sp : d==='left' ? -step*sp : 0),
      base[1] + (d==='up' ? step*stl : d==='down' ? -step*stl : 0));
}));
$('parkBtn').addEventListener('click', () => { lastUserCmd = 0; api('/park'); });

function pick(groupId, attr, cb){
  document.querySelectorAll(`#${groupId} [data-${attr}]`).forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll(`#${groupId} [data-${attr}]`).forEach(x => x.classList.remove('sel'));
    b.classList.add('sel'); cb(Number(b.dataset[attr]));
  }));
}
pick('steps', 's', v => step = v);
pick('durs', 'ms', v => fireMs = v);

$('spd').addEventListener('input', e => $('spdTxt').textContent = e.target.value);
$('spd').addEventListener('change', e => api(`/config?speed=${e.target.value}`));

function setArmed(v){ armed = v; $('armBtn').classList.toggle('sel', v); $('armBtn').textContent = v ? 'Взведено' : 'Взвести';
  if (st) onStatus(st); else $('fireBtn').disabled = true; }
$('armBtn').addEventListener('click', () => setArmed(!armed));
$('fireBtn').addEventListener('click', async () => {
  if (!armed) return;
  setArmed(false);  // после каждого выстрела предохранитель снова включается
  const j = await api(`/fire?ms=${fireMs}`);
  if (j && j.result === 'fired') toast(`Выстрел ${fireMs} мс`);
});

// ВРЕМЕННО: клапан тогглом (до 30 с), для отладки MOSFET.
$('valveBtn').addEventListener('click', () => api(`/valve?open=${st && st.valve_open ? 0 : 1}`));

$('invPan').addEventListener('change', e => { inv.pan = e.target.checked; store.set('invPan', inv.pan ? '1':'0'); draw(); });
$('invTilt').addEventListener('change', e => { inv.tilt = e.target.checked; store.set('invTilt', inv.tilt ? '1':'0'); draw(); });

// Опрос раз в секунду: показывает состояние и заодно не даёт сторожу запарковать турель.
async function poll(){
  if (inflight || document.hidden) return;
  inflight = true; await api('/status'); inflight = false;
  if (pending) flush();  // команда наведения, пришедшая во время опроса
}
setInterval(poll, 1000); poll();
</script>
</body>
</html>
)rawliteral";
