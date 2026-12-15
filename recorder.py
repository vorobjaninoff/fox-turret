"""Ночной регистратор: пишет с камеры только события — движение или зверь — и репетирует выстрел (только лог).

Запуск (на переднем плане, для проверки):
    .venv/bin/python recorder.py
Запуск как служба (переживает закрытие терминала, перезапускается при падении):
    systemd-run --user --unit=fox-recorder -p Restart=always -p RestartSec=10 \\
        --working-directory=$PWD $PWD/.venv/bin/python recorder.py
    journalctl --user -u fox-recorder -f        # смотреть лог
    systemctl --user stop fox-recorder          # остановить

Как устроено:
  * Одно подключение к камере (stream1, 2K): ffmpeg пишет поток кусками по 5 с в буфер без перекодирования
    и одновременно отдаёт сюда кадры 1280×720, 10 в секунду.
  * На каждом кадре: детектор движения (вычитание фона) + модель с трекером + правило выстрела.
  * Событие (движение или зверь) → куски буфера от «за 10 с до» до «через 10 с после» склеиваются в клип
    footage/live/<дата>/<время>_<метки>.mp4, рядом .json (детекции, «выстрелы») и .jpg (лучший кадр).
  * Папка footage/live не больше --max-gb: лишнее удаляется — сначала старые клипы «только движение», лиса — последней.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from camera import load_camera_url, masked
from detect import pick_device
from autofire import AutoFire, env
from nofire import NoFire

ROOT = Path(__file__).parent
W, H, FPS = 1280, 720, 10
CAM_FPS = 15  # столько отдаёт камера (stream1); прореживаем до FPS сами — фильтр ffmpeg fps копил кадры (+0.25 с)
STALL_S = 10  # столько секунд без кадров — поток считаем зависшим
SEG = 5  # секунд в куске буфера
LIVE_JPG = Path("/dev/shm/fox_live.jpg")  # последний кадр для calibrate.py (второе подключение к камере не нужно)
PRIORITY = {"motion": 0, "person": 1, "dog": 1, "fox": 2, "fire": 3}  # что удалять первым при нехватке места


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def share_live(frame):
    """Последний кадр — в память (/dev/shm): из него calibrate.py показывает видео на телефоне.
    Камера не любит второе подключение к stream1. Пишем во временный файл и переименовываем, чтобы не отдать половину."""
    ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if ok:
        LIVE_JPG.with_suffix(".tmp").write_bytes(jpg.tobytes())
        os.replace(LIVE_JPG.with_suffix(".tmp"), LIVE_JPG)


class Camera:
    """ffmpeg: кольцевой буфер на диске + кадры в pipe. Одно RTSP-подключение на всё."""

    def __init__(self, url, buf):
        self.url, self.buf = url, buf

    def start(self):
        self.buf.mkdir(parents=True, exist_ok=True)
        # -timeout: сеть молчит 5 с — ffmpeg выходит сам (иначе висит вечно, а регистратор молча слепнет).
        # nobuffer/low_delay — не копить кадры в буфере (поток отставал до 16 с).
        cmd = ["ffmpeg", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "5000000",
               "-fflags", "nobuffer", "-flags", "low_delay", "-i", self.url,
               "-map", "0:v", "-c", "copy", "-f", "segment", "-segment_time", str(SEG), "-reset_timestamps", "1",
               "-strftime", "1", str(self.buf / "%Y%m%d_%H%M%S.ts"),
               "-map", "0:v", "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
        self.last = time.time()
        self.frame, self.seq, self.got, self.dropped = None, 0, 0, 0
        self.cv = threading.Condition()
        threading.Thread(target=self._reader, args=(self.p,), daemon=True).start()
        threading.Thread(target=self._watchdog, args=(self.p,), daemon=True).start()

    def _reader(self, p):
        """Выбирает кадры из ffmpeg без остановки и держит только последний. Сеть отдаёт кадры пачками (Wi-Fi):
        если разбирать очередь по одному, нейросеть смотрит на старьё (+0.2 с к задержке, замер 13.12.2026)."""
        n = 0
        while True:
            buf = p.stdout.read(W * H * 3)
            n += 1
            if len(buf) == W * H * 3 and n * FPS // CAM_FPS == (n - 1) * FPS // CAM_FPS:
                continue  # прореживание 15 → 10 к/с: правила считают в кадрах (движение 8 из 10, голоса 3 из 5)
            with self.cv:
                if len(buf) < W * H * 3:
                    self.frame = None
                    self.seq = -1  # поток кончился
                else:
                    self.frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
                    self.seq += 1
                    self.last = time.time()
                self.cv.notify()
            if self.seq < 0:
                return

    def _watchdog(self, p):
        """Вторая страховка: кадров нет STALL_S секунд — убить ffmpeg, read() вернёт None → переподключение."""
        while p.poll() is None:
            if time.time() - self.last > STALL_S:
                log(f"камера: {STALL_S} с без кадров — перезапускаю поток")
                p.kill()
                return
            time.sleep(1)

    def read(self):
        """Самый свежий кадр (ждёт новый, если свежего ещё нет). Пропущенные считаются в dropped. None — поток кончился."""
        with self.cv:
            self.cv.wait_for(lambda: self.seq != self.got)
            if self.seq < 0:
                return None
            self.dropped += self.seq - self.got - 1
            self.got = self.seq
            return self.frame

    def stop(self):
        self.p.kill()
        self.p.wait()


class Motion:
    """Движение = заметное пятно переднего плана в k из последних n кадров. Ветер в плюще и шум ИК дают короткие
    вспышки; на ночи 02–03.12 требование 8 из 10 убрало ~3/4 пустых клипов, а все клипы с собаками остались."""

    def __init__(self, min_area, k=8, n=10):
        self.bg = cv2.createBackgroundSubtractorMOG2(history=300, varThreshold=32, detectShadows=False)
        self.min_area, self.k, self.hist, self.n = min_area, k, deque(maxlen=n), 0

    def __call__(self, frame):
        g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2GRAY), (5, 5), 0)
        fg = cv2.morphologyEx(self.bg.apply(g), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        self.n += 1
        if self.n < 50 or (fg > 0).mean() > 0.4:  # фон ещё учится / сменился свет (день↔ИК) — не считаем
            self.hist.append(False)
            return False
        cnts, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        self.hist.append(any(cv2.contourArea(c) >= self.min_area for c in cnts))
        return sum(self.hist) >= self.k


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i + 1e-9)


class FireRule:
    """Онлайн-версия track_eval.fire_events с защитами из живых ночей (02–03.12):
      * лиса уверенно в k из n кадров трека, рамка не мельче min_side;
      * сидящая лиса — законная (и лучшая) цель. Движения (move px) требуем только в «вечных местах» (static):
        там модель годами видит «лису» в кирпиче, туйке, гриле. Список пополняется сам: «лиса», простоявшая
        на месте learn_s секунд, — не лиса, её рамка становится вечным местом (new_static → сохранить);
      * рамка не выше/шире max_frac кадра — лиса на этом ракурсе максимум ~0.3 кадра; огромная «лиса» —
        человек вплотную к камере или засвет при смене день↔ИК;
      * трек почти чистая лиса: «собака» не больше dog_share от голосов «лиса» — шпица модель то и дело зовёт
        лисой, но в том же треке у него всегда мелькает собака; у настоящей лисы собаки 0;
      * условие держится confirm секунд — за это время успевает опознаться человек, который сначала размыт;
      * человека не было в кадре person_gap секунд и в самом треке он не мелькал никогда;
      * память о собаке: модель порой даёт на одном шпице две рамки, «собака» и «лиса», и трекер ведёт их
        отдельными треками — все собачьи голоса уходят в соседний трек (05.12 18:21: шпиц сел у гриля,
        «лиса» 0.4–0.6, выстрел). Поэтому рамка «собаки» в этом же кадре поверх трека — голос «собака»
        этому треку, а трек, родившийся там, где последние dog_mem секунд была собака, — наследник собаки
        и не стреляет никогда. Настоящую лису рядом со шпицем всё равно не обливаем.
    Запреты (собака в треке, человек, огромная рамка) сбрасывают подтверждение сразу. Мягкие условия
    (уверенность, размер) — только если не выполняются дольше grace: иначе один пропущенный кадр обнуляет
    подтверждение, и лиса в мерцающем треке не набирает секунду (fox_v3 на 01.12, 05:42).
    «Сдвинулся» — по максимальному смещению: лиса, ушедшая и вернувшаяся, всё равно двигалась.
    Не чаще раза на трек — если вода вылетела. Не вылетела (турель отказала, потеряла, не дождалась, занята) —
    rearm(): через retry_s пауза снова набираем подтверждение, до retries раз (14.12: плата отказала, а лиса
    потом 10 с стояла на месте, и никто не попробовал снова)."""

    def __init__(self, t, k=3, n=5, move=10, min_side=30, max_frac=0.45, dog_share=0.5, confirm=1.0,
                 person_gap=5.0, grace=0.5, static=(), learn_s=300, dog_mem=10.0, nofire=None,
                 retries=3, retry_s=1.0):
        self.t, self.k, self.move, self.min_side, self.max_frac = t, k, move, min_side, max_frac
        self.dog_share, self.confirm, self.person_gap, self.grace = dog_share, confirm, person_gap, grace
        self.hist = defaultdict(lambda: deque(maxlen=n))
        self.votes = defaultdict(lambda: {"fox": 0, "dog": 0, "person": 0})
        self.start, self.since, self.last_ok, self.moved, self.fired = {}, {}, {}, set(), set()
        self.last_person = -1e9
        self.static, self.learn_s, self.new_static = list(static), learn_s, []
        self.first = {}
        self.dog_mem, self.dogs, self.heirs = dog_mem, deque(), set()  # dogs: (время, рамка) собак
        self.nofire, self.zoned, self.new_zoned = nofire, set(), []  # зона «не стрелять» (nofire.py)
        self.retries, self.retry_s, self.tries, self.hold = retries, retry_s, defaultdict(int), {}
        self.state, self.trace, self.stats = {}, [], {}  # почему трек стреляет / не стреляет (для лога)

    def rearm(self, tid, now):
        """Вода не вылетела — трек снова может стрелять (после паузы и нового подтверждения). False — попытки кончились."""
        self.tries[tid] += 1
        if self.tries[tid] > self.retries:
            return False
        self.fired.discard(tid)
        self.since.pop(tid, None)
        self.hold[tid] = now + self.retry_s
        return True

    def _note(self, tid, st, cls, conf, now):
        """Состояние трека в этом кадре. В trace — только смены (с уверенностью «лисы»); в stats — сколько
        времени трек провёл в каждом состоянии. Треки, где лисы не было ни разу, не пишем."""
        s = self.stats.get(tid)
        if s is None:
            if cls != "fox":
                return
            s = self.stats[tid] = {"t0": now, "last": now, "max": 0.0, "dur": defaultdict(float), "st": st}
        s["dur"][s["st"]] += now - s["last"]
        s["last"], s["st"] = now, st
        if cls == "fox":
            s["max"] = max(s["max"], conf)
        if self.state.get(tid) != st:
            self.state[tid] = st
            self.trace.append((now, tid, st, round(conf, 2) if cls == "fox" else None))

    def summaries(self, now, gone=3.0):
        """Треки, которых не видно gone секунд: (tid, строка-итог). Только где «лиса» была уверенной (≥ порога)."""
        out = []
        for tid in [t for t, s in self.stats.items() if now - s["last"] > gone]:
            s = self.stats.pop(tid)
            self.state.pop(tid, None)
            if s["max"] < self.t:
                continue
            total = max(s["last"] - s["t0"], 1e-6)
            why = ", ".join(f"{WHY[k]} {100 * v / total:.0f}%" for k, v in sorted(s["dur"].items(), key=lambda kv: -kv[1])
                            if v / total >= 0.05)
            head = "был выстрел" if tid in self.fired or "fire" in s["dur"] else "без выстрела"
            out.append((tid, f"трек {tid}: {total:.1f} с, лиса макс {s['max']:.2f} — {head}: {why or '—'}"))
        return out

    def __call__(self, dets, now):
        if self.nofire is not None:
            self.nofire.reload()
        if any(c == "person" and cf >= 0.3 for _, c, cf, _ in dets):
            self.last_person = now
        while self.dogs and now - self.dogs[0][0] > self.dog_mem:
            self.dogs.popleft()
        dets = [(tid, "dog" if c == "cat" else c, cf, b) for tid, c, cf, b in dets]  # кошка не цель — как собака
        dog_now = [b for _, c, cf, b in dets if c == "dog" and cf >= 0.3]
        out = []
        for tid, cls, conf, (x1, y1, x2, y2) in dets:
            c = ((x1 + x2) / 2, (y1 + y2) / 2)
            box = [x1, y1, x2, y2]
            if tid not in self.first and any(iou(box, b) > 0.3 for _, b in self.dogs):
                self.heirs.add(tid)
            self.start.setdefault(tid, c)
            self.first.setdefault(tid, now)
            big = y2 - y1 > self.max_frac * H or x2 - x1 > self.max_frac * W
            fox = cls == "fox" and conf >= self.t and not big
            self.hist[tid].append(fox)
            v = self.votes[tid]
            if fox:
                v["fox"] += 1
            elif cls in ("dog", "person") and conf >= 0.3:
                v[cls] += 1
            if cls != "dog" and any(iou(box, b) > 0.5 for b in dog_now):
                v["dog"] += 1  # вторая рамка на том же звере — собака
            if abs(c[0] - self.start[tid][0]) + abs(c[1] - self.start[tid][1]) >= self.move:
                self.moved.add(tid)
            safe = (not big and tid not in self.heirs and v["dog"] <= self.dog_share * v["fox"] and not v["person"]
                    and now - self.last_person >= self.person_gap)
            if (tid not in self.moved and now - self.first[tid] >= self.learn_s and v["fox"] >= self.learn_s
                    and not any(iou(box, z) > 0.5 for z in self.static)):
                # «лиса» 5 минут на месте (и хоть кадр в секунду «лиса») — это кирпич
                self.static.append(box)
                self.new_static.append(box)
            at_static = any(iou(box, z) > 0.5 for z in self.static)
            ok = (sum(self.hist[tid]) >= self.k and (tid in self.moved or not at_static)
                  and min(x2 - x1, y2 - y1) >= self.min_side)
            if not safe or tid in self.fired or now < self.hold.get(tid, 0):
                self.since.pop(tid, None)
                why = ("big" if big else "dog_heir" if tid in self.heirs else "person_track" if v["person"]
                       else "person" if now - self.last_person < self.person_gap else "done" if tid in self.fired
                       else "hold" if now < self.hold.get(tid, 0) else "dog")
                self._note(tid, why, cls, conf, now)
                continue
            if ok:
                self.since.setdefault(tid, now)
                self.last_ok[tid] = now
            elif tid in self.since and now - self.last_ok[tid] > self.grace:
                del self.since[tid]
            if ok and now - self.since[tid] >= self.confirm:
                if self.nofire is not None and self.nofire.blocks(box):
                    # лиса подтверждена, но на стене/за забором — не стреляем; спрыгнет к нам — выстрел
                    if tid not in self.zoned:
                        self.zoned.add(tid)
                        self.new_zoned.append((tid, box))
                    self._note(tid, "zone", cls, conf, now)
                    continue
                self.fired.add(tid)
                out.append((tid, [x1, y1, x2, y2]))
                self._note(tid, "fire", cls, conf, now)
                continue
            self._note(tid, ("zone" if tid in self.zoned else "confirming") if tid in self.since else "low_conf" if sum(self.hist[tid]) < self.k
                       else "static" if at_static and tid not in self.moved else "small", cls, conf, now)
        self.dogs.extend((now, b) for b in dog_now)
        return out


WHY = {"confirming": "подтверждаем", "low_conf": "уверенность ниже порога", "static": "вечное место, ждём движения",
       "small": "рамка мала", "big": "рамка огромная", "dog_heir": "родился на месте собаки",
       "person_track": "в треке мелькал человек", "person": "человек в кадре недавно",
       "dog": "в треке голоса «собака»", "done": "уже облит", "hold": "пауза перед повтором",
       "zone": "зона «не стрелять»", "fire": "огонь"}


def load_static(out_root):
    """Вечные места (рамки, где модель видит «лису» в неподвижных вещах) — footage/live/static.json."""
    try:
        return json.loads((out_root / "static.json").read_text())
    except (OSError, ValueError):
        return []


def save_static(out_root, zones):
    (out_root / "static.json").write_text(json.dumps([[round(v) for v in z] for z in zones]))


def save_event(ev, buf, out_root):
    """Склеивает куски буфера, перекрывающие [начало-pre, конец+post], в один клип + json + jpg."""
    t0, t1 = ev["start"] - ev["pre"], ev["end"] + ev["post"]
    segs = []
    for p in sorted(buf.glob("*.ts"))[:-1]:  # последний ещё пишется — ffmpeg его не прочтёт
        ts = datetime.strptime(p.stem, "%Y%m%d_%H%M%S").timestamp()
        if ts + SEG >= t0 and ts <= t1:
            segs.append(p)
    if not segs:
        log("событие без кусков буфера?", ev["tags"])
        return
    tags = sorted(ev["tags"], key=lambda t: -PRIORITY[t])
    day = datetime.fromtimestamp(ev["start"]).strftime("%Y%m%d")
    dst = out_root / day
    dst.mkdir(parents=True, exist_ok=True)
    name = datetime.fromtimestamp(ev["start"]).strftime("%H%M%S") + "_" + "-".join(tags)
    lst = dst / (name + ".txt")
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(dst / (name + ".mp4"))], check=False)
    lst.unlink()
    if ev["best"] is not None:
        cv2.imwrite(str(dst / (name + ".jpg")), ev["best"], [cv2.IMWRITE_JPEG_QUALITY, 85])
    meta = {k: ev[k] for k in ("start", "end", "tags", "fires", "zoned", "shots", "max_conf", "dets", "trace", "turret",
                               "summary")}
    meta["tags"] = tags
    meta["clip_start"] = datetime.strptime(segs[0].stem, "%Y%m%d_%H%M%S").timestamp()
    (dst / (name + ".json")).write_text(json.dumps(meta))
    log(f"сохранено {day}/{name}.mp4 ({ev['end'] - ev['start']:.0f} с, {len(segs)} кусков)")


def enforce_limit(out_root, max_bytes):
    """Удаляет события, пока папка больше лимита: сначала низкий приоритет (только движение), внутри — самые старые."""
    clips = []
    days = [d for d in out_root.iterdir() if d.is_dir() and d.name != ".buffer"]
    for mp4 in (m for d in days for m in d.glob("*.mp4")):
        tags = mp4.stem.split("_", 1)[1].split("-") if "_" in mp4.stem else ["motion"]
        prio = max(PRIORITY.get(t, 0) for t in tags)
        clips.append((prio, mp4.stat().st_mtime, mp4))
    total = sum(f.stat().st_size for d in days for f in d.iterdir() if f.is_file())
    for prio, _, mp4 in sorted(clips):
        if total <= max_bytes:
            break
        for f in (mp4, mp4.with_suffix(".json"), mp4.with_suffix(".jpg")):
            if f.exists():
                total -= f.stat().st_size
                f.unlink()
        log(f"место: удалён {mp4.parent.name}/{mp4.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "runs/fox_m1/weights/best.pt"))
    ap.add_argument("--fire-conf", type=float, default=0.4, help="порог правила выстрела (верхняя камера: 0.4)")
    ap.add_argument("--det-conf", type=float, default=0.3, help="с какой уверенности зверь начинает событие")
    ap.add_argument("--motion-area", type=int, default=200, help="мин. площадь пятна движения, px на кадре 640×360")
    ap.add_argument("--pre", type=float, default=10)
    ap.add_argument("--post", type=float, default=10)
    ap.add_argument("--max-event", type=float, default=300, help="длинное событие режется на куски, с")
    ap.add_argument("--max-gb", type=float, default=50)
    ap.add_argument("--out", default=str(ROOT / "footage/live"))
    ap.add_argument("--turret", choices=("off", "dry", "wet"), default=None,
                    help="турель: off — только лог, dry — наводиться без воды, wet — стрелять (по умолчанию TURRET_MODE из .env, иначе off)")
    args = ap.parse_args()

    url = load_camera_url().replace("/stream2", "/stream1")
    out_root = Path(args.out)
    buf = out_root / ".buffer"
    shutil.rmtree(buf, ignore_errors=True)
    cam = Camera(url, buf)
    model = YOLO(args.model)
    device = pick_device()
    max_bytes = args.max_gb * 1e9
    log(f"камера {masked(url)}, модель {args.model}, лимит {args.max_gb:g} ГБ → {out_root}")
    turret_mode = args.turret or env("TURRET_MODE", "off")
    if turret_mode not in ("off", "dry", "wet"):
        sys.exit(f"TURRET_MODE={turret_mode}: нужно off, dry или wet")
    log(f"турель: {turret_mode}" + {"off": " (выстрел только в логе)", "dry": " (наводимся без воды)",
                                     "wet": " — БОЕВОЙ РЕЖИМ, стреляем водой"}[turret_mode])

    while True:
        cam.start()
        motion, rule = Motion(args.motion_area), FireRule(args.fire_conf, static=load_static(out_root),
                                                             nofire=NoFire(W, H))
        turret = AutoFire(env("TURRET_URL", "http://turret.local"), turret_mode, W, H, rule, log)
        model.predictor = None  # трекер с нуля после переподключения
        ev, last_clean, frames = None, time.time(), 0
        while (frame := cam.read()) is not None:
            now = time.time()
            frames += 1
            share_live(frame)
            moving = motion(frame)
            r = model.track(frame, persist=True, tracker="bytetrack.yaml", conf=0.1, imgsz=W,
                            device=device, verbose=False)[0]
            dets = []
            if r.boxes.id is not None:
                for b, tid in zip(r.boxes, r.boxes.id):
                    dets.append((int(tid), r.names[int(b.cls)], round(float(b.conf), 3),
                                 [round(v) for v in b.xyxy[0].tolist()]))
            fires = rule(dets, now)
            turret.update(dets, now)
            turret.preaim({t: s for t, s in rule.since.items() if t not in rule.zoned}, now)
            if rule.new_static:
                log(f"вечное место: {rule.new_static} — «лиса» стоит 5 минут, запоминаю")
                save_static(out_root, rule.static)
                rule.new_static = []
            zoned, rule.new_zoned = rule.new_zoned, []
            animals = [d for d in dets if d[2] >= args.det_conf]
            trigger = moving or bool(animals)

            if trigger and ev is None:
                ev = {"start": now, "end": now, "pre": args.pre, "post": args.post, "tags": set(), "fires": [], "zoned": [], "shots": [],
                      "trace": [], "turret": [], "summary": [], "max_conf": {}, "dets": [], "best": None, "best_score": -1}
            if ev is not None:
                if trigger:
                    ev["end"] = now
                if moving:
                    ev["tags"].add("motion")
                score = 0
                for tid, cls, conf, xyxy in animals:
                    ev["tags"].add(cls)
                    ev["max_conf"][cls] = max(ev["max_conf"].get(cls, 0), conf)
                    ev["dets"].append([round(now - ev["start"], 1), tid, cls, conf, xyxy])
                    score = max(score, conf + (1 if cls == "fox" else 0))
                for tid, xyxy in fires:
                    ev["tags"].add("fire")
                    ev["fires"].append([round(now - ev["start"], 1), tid, xyxy])
                    went = turret.engage(tid, xyxy)
                    log(f"🦊💦 ВЫСТРЕЛ ({turret_mode if went else 'только лог'}): трек {tid}, рамка {xyxy}")
                    if not went and turret_mode != "off" and rule.rearm(tid, now):
                        log(f"↻ турель занята — трек {tid} попробуем ещё раз")
                    score += 10
                for tid, res in turret.results():
                    ev["shots"].append([round(now - ev["start"], 1), tid, res])
                    log(f"🎯 турель, трек {tid}: {res}")
                    if res.get("result") not in ("fired", "dry") and rule.rearm(tid, now):
                        log(f"↻ вода не вылетела — трек {tid} попробуем ещё раз (попытка {rule.tries[tid] + 1})")
                for tid, xyxy in zoned:
                    ev["zoned"].append([round(now - ev["start"], 1), tid, xyxy])
                    log(f"🚫 лиса в зоне «не стрелять»: трек {tid}, рамка {xyxy}")
                ev["trace"] += [[round(t - ev["start"], 2), tid, st, cf] for t, tid, st, cf in rule.trace]
            rule.trace = []
            for t, tid, step in turret.steps():  # что делала турель (наводка заранее, доехал, клапан…)
                log(f"   турель, трек {tid}: {step}")
                if ev is not None:
                    ev["turret"].append([round(t - ev["start"], 2), tid, step])
            for tid, line in rule.summaries(now):
                log(f"📋 {line}")
                if ev is not None:
                    ev["summary"].append(line)
            if ev is not None:
                if score > ev["best_score"]:
                    ev["best_score"], ev["best"] = score, r.plot() if animals else frame.copy()
                quiet = now - ev["end"] > args.post
                if quiet or now - ev["start"] > args.max_event:
                    time.sleep(0 if not quiet else 1)  # дать ffmpeg дописать последний кусок
                    save_event(ev, buf, out_root)
                    enforce_limit(out_root, max_bytes)
                    ev = None
            # буфер: держим только последние ~минуту (и всё, что нужно текущему событию)
            if now - last_clean > 10:
                last_clean = now
                keep_from = min(now - 60, ev["start"] - args.pre - SEG) if ev else now - 60
                segs = sorted(buf.glob("*.ts"))
                for p in segs[:-1]:  # последний ещё пишется
                    if datetime.strptime(p.stem, "%Y%m%d_%H%M%S").timestamp() + SEG < keep_from:
                        p.unlink(missing_ok=True)
            if frames % (FPS * 600) == 0:
                log(f"работаю: {frames} кадров (пропущено {cam.dropped}), буфер {len(list(buf.glob('*.ts')))} кусков")
        log("поток оборвался — переподключаюсь через 5 с")
        cam.stop()
        if ev is not None:
            ev["end"] = time.time() - args.post
            save_event(ev, buf, out_root)
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
