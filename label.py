"""Разметка кадров: лиса / шпиц / кошка — в браузере.

Запуск:
    .venv/bin/python label.py                  # потом открыть http://localhost:8000
    .venv/bin/python label.py --only 20261111  # только кадры за 11 ноября

Берёт кадры из dataset/candidates/ (их делает mine.py), рамки уже нарисованы
моделью — надо только сказать, кто в каждой рамке. Ответы сохраняются сразу
в dataset/labels.json, можно закрыть и продолжить потом.

Клавиши:
    F — лиса   D — собака (шпиц)   C — кошка   X — не животное (убрать рамку)
    Tab — следующая рамка          мышью тянуть — нарисовать пропущенную рамку
    Пробел — кадр готов, дальше    ← — назад
    A — весь клип = собаки (все остальные кадры этого клипа разом)
    S — кадр мусорный, пропустить
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent / "dataset"
CAND = ROOT / "candidates"
LABELS = ROOT / "labels.json"


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    return inter / (area(a) + area(b) - inter + 1e-9)


def load_frames(only=""):
    """Кадры по порядку + стартовые рамки (модель часто даёт на одного зверя и dog, и cat — оставляем одну)."""
    frames, seen = [], set()
    for line in open(CAND / "candidates.jsonl"):
        d = json.loads(line)
        if not d["img"].startswith(only) or d["img"] in seen:
            continue
        boxes = []
        for b in sorted(d["boxes"], key=lambda b: -b["conf"]):
            if b["cls"] == "person" or any(iou(b["xyxy"], k["xyxy"]) > 0.6 for k in boxes):
                continue
            # «dog» модели почти всегда правда шпиц; fox/cat — под вопросом, решаешь ты
            boxes.append({"xyxy": b["xyxy"], "cls": "dog" if b["cls"] == "dog" else "?", "guess": f"{b['cls']} {b['conf']:.2f}"})
        seen.add(d["img"])
        frames.append({"img": d["img"], "clip": d["clip"], "boxes": boxes})
    return frames


FRAMES = []
DONE = json.loads(LABELS.read_text()) if LABELS.exists() else {}


def save():
    tmp = LABELS.with_suffix(".tmp")
    tmp.write_text(json.dumps(DONE, ensure_ascii=False, indent=0))
    tmp.replace(LABELS)


PAGE = r"""<!doctype html><meta charset=utf-8><title>Fox labeler</title>
<style>
body{margin:0;background:#111;color:#ddd;font:15px system-ui;display:flex;flex-direction:column;height:100vh}
#bar{padding:8px 12px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}
#bar b{color:#fff} .k{background:#333;border-radius:4px;padding:1px 6px;color:#fff;font-family:monospace}
#wrap{flex:1;position:relative;display:flex;justify-content:center;align-items:center;min-height:0}
canvas{max-width:100%;max-height:100%;cursor:crosshair}
#msg{color:#fc4}
</style>
<div id=bar>
 <span><b id=pos></b></span><span id=clip></span>
 <span><span class=k>F</span> лиса <span class=k>D</span> собака <span class=k>C</span> кошка <span class=k>X</span> убрать
 <span class=k>Tab</span> след. рамка <span class=k>Пробел</span> готово <span class=k>←</span> назад
 <span class=k>A</span> весь клип = собаки <span class=k>S</span> мусор</span>
 <span id=msg></span>
</div>
<div id=wrap><canvas id=cv></canvas></div>
<script>
const COL={fox:'#ff3b30',dog:'#34c759',cat:'#0a84ff','?':'#ffd60a'};
const NAME={fox:'ЛИСА',dog:'собака',cat:'кошка','?':'???'};
let frames=[],done={},i=0,boxes=[],sel=0,img=new Image(),drag=null;
const cv=document.getElementById('cv'),ctx=cv.getContext('2d');
async function init(){const r=await (await fetch('/api/state')).json();frames=r.frames;done=r.done;
  i=frames.findIndex(f=>!done[f.img]);if(i<0)i=frames.length-1;show();}
function show(){const f=frames[i];const d=done[f.img];
  boxes=JSON.parse(JSON.stringify(d&&!d.skip?d.boxes:f.boxes));sel=Math.max(0,boxes.findIndex(b=>b.cls=='?'));
  img.onload=()=>{cv.width=img.width;cv.height=img.height;draw()};img.src='/img/'+f.img;
  const n=Object.keys(done).length;
  document.getElementById('pos').textContent=`${i+1} / ${frames.length}  (размечено ${n})`;
  document.getElementById('clip').textContent=f.img.slice(0,11).replace('_',' ')+'ч '+(d?(d.skip?'· мусор':'· ✓'):'');msg('');}
function draw(){ctx.drawImage(img,0,0);boxes.forEach((b,k)=>{const[x1,y1,x2,y2]=b.xyxy,c=COL[b.cls];
  ctx.lineWidth=k==sel?5:2;ctx.strokeStyle=c;ctx.setLineDash(k==sel?[]:[8,5]);ctx.strokeRect(x1,y1,x2-x1,y2-y1);
  ctx.setLineDash([]);ctx.font='bold 22px system-ui';const t=`${k+1}: ${NAME[b.cls]}`+(b.guess?`  (модель: ${b.guess})`:'');
  ctx.fillStyle='rgba(0,0,0,.6)';ctx.fillRect(x1,Math.max(0,y1-28),ctx.measureText(t).width+10,26);
  ctx.fillStyle=c;ctx.fillText(t,x1+5,Math.max(20,y1-8));});
  if(drag){ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.strokeRect(drag.x,drag.y,drag.w,drag.h);}}
function msg(t){document.getElementById('msg').textContent=t}
async function post(body){await fetch('/api/save',{method:'POST',body:JSON.stringify(body)})}
async function finish(skip){const f=frames[i];
  if(!skip&&boxes.some(b=>b.cls=='?')){msg('Есть рамки с ??? — скажи, кто там (F/D/C/X)');return}
  const rec=skip?{skip:true}:{boxes:boxes.map(b=>({xyxy:b.xyxy,cls:b.cls}))};
  done[f.img]=rec;await post({[f.img]:rec});if(i<frames.length-1)i++;show();}
async function clipDogs(){const c=frames[i].clip,batch={};
  for(const f of frames)if(f.clip==c&&!done[f.img]){
    const bs=f.img==frames[i].img?boxes:f.boxes;batch[f.img]={boxes:bs.map(b=>({xyxy:b.xyxy,cls:'dog'}))}}
  Object.assign(done,batch);await post(batch);const j=frames.findIndex(f=>!done[f.img]);i=j<0?i:j;show();}
document.onkeydown=e=>{const k=e.key.toLowerCase();
  if(k==='tab'){e.preventDefault();if(boxes.length)sel=(sel+1)%boxes.length;draw();return}
  if(boxes[sel]&&'fdc'.includes(k)&&k.length==1){boxes[sel].cls={f:'fox',d:'dog',c:'cat'}[k];
    const nx=boxes.findIndex(b=>b.cls=='?');if(nx>=0)sel=nx;draw();return}
  if(k==='x'&&boxes[sel]){boxes.splice(sel,1);sel=Math.max(0,boxes.findIndex(b=>b.cls=='?'));draw();return}
  if(k===' '){e.preventDefault();finish(false)} else if(k==='s')finish(true);
  else if(k==='a')clipDogs(); else if(e.key==='ArrowLeft'&&i>0){i--;show()} else if(e.key==='ArrowRight'&&i<frames.length-1){i++;show()}};
function pt(e){const r=cv.getBoundingClientRect();return[(e.clientX-r.left)*cv.width/r.width,(e.clientY-r.top)*cv.height/r.height]}
cv.onmousedown=e=>{const[x,y]=pt(e);drag={x0:x,y0:y,x,y,w:0,h:0}};
cv.onmousemove=e=>{if(!drag)return;const[x,y]=pt(e);Object.assign(drag,{x:Math.min(x,drag.x0),y:Math.min(y,drag.y0),w:Math.abs(x-drag.x0),h:Math.abs(y-drag.y0)});draw()};
cv.onmouseup=e=>{if(!drag)return;const d=drag;drag=null;
  if(d.w>8&&d.h>8){boxes.push({xyxy:[d.x,d.y,d.x+d.w,d.y+d.h].map(Math.round),cls:'?'});sel=boxes.length-1;}
  else{const[x,y]=pt(e);const k=boxes.findIndex(b=>x>=b.xyxy[0]&&x<=b.xyxy[2]&&y>=b.xyxy[1]&&y<=b.xyxy[3]);if(k>=0)sel=k}draw()};
init();
</script>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.send(PAGE.encode(), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            self.send(json.dumps({"frames": FRAMES, "done": DONE}).encode(), "application/json")
        elif self.path.startswith("/img/"):
            p = CAND / Path(self.path[5:]).name
            self.send(p.read_bytes(), "image/jpeg") if p.exists() else self.send_error(404)
        else:
            self.send_error(404)

    def do_POST(self):
        DONE.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        save()
        self.send(b"ok", "text/plain")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--only", default="", help="показывать только кадры, чьё имя начинается так (ГГГГММДД или ГГГГММДД_ЧЧ)")
    args = ap.parse_args()
    port = args.port
    FRAMES[:] = load_frames(args.only)
    print(f"Кадров: {len(FRAMES)}, уже размечено: {len(DONE)}\nОткрой http://localhost:{port}  (Ctrl+C — выйти)")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
