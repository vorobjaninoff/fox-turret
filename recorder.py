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
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from camera import load_camera_url, masked
from detect import pick_device

ROOT = Path(__file__).parent
W, H, FPS = 1280, 720, 10
SEG = 5  # секунд в куске буфера
PRIORITY = {"motion": 0, "person": 1, "dog": 1, "fox": 2, "fire": 3}  # что удалять первым при нехватке места


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


class Camera:
    """ffmpeg: кольцевой буфер на диске + кадры в pipe. Одно RTSP-подключение на всё."""

    def __init__(self, url, buf):
        self.url, self.buf = url, buf

    def start(self):
        self.buf.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-v", "error", "-rtsp_transport", "tcp", "-i", self.url,
               "-map", "0:v", "-c", "copy", "-f", "segment", "-segment_time", str(SEG), "-reset_timestamps", "1",
               "-strftime", "1", str(self.buf / "%Y%m%d_%H%M%S.ts"),
               "-map", "0:v", "-vf", f"fps={FPS},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)

    def read(self):
        buf = self.p.stdout.read(W * H * 3)
        if len(buf) < W * H * 3:
            return None
        return np.frombuffer(buf, np.uint8).reshape(H, W, 3)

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


class FireRule:
    """Онлайн-версия track_eval.fire_events с защитами из живых ночей (02–03.12):
      * лиса уверенно в k из n кадров трека, трек сдвинулся на move px, рамка не мельче min_side;
      * рамка не выше/шире max_frac кадра — лиса на этом ракурсе максимум ~0.3 кадра; огромная «лиса» —
        человек вплотную к камере или засвет при смене день↔ИК;
      * трек почти чистая лиса: «собака» не больше dog_share от голосов «лиса» — шпица модель то и дело зовёт
        лисой, но в том же треке у него всегда мелькает собака; у настоящей лисы собаки 0;
      * условие держится confirm секунд — за это время успевает опознаться человек, который сначала размыт;
      * человека не было в кадре person_gap секунд и в самом треке он не мелькал никогда.
    Не чаще раза на трек."""

    def __init__(self, t, k=3, n=5, move=10, min_side=30, max_frac=0.45, dog_share=0.3, confirm=1.0,
                 person_gap=5.0):
        self.t, self.k, self.move, self.min_side, self.max_frac = t, k, move, min_side, max_frac
        self.dog_share, self.confirm, self.person_gap = dog_share, confirm, person_gap
        self.hist = defaultdict(lambda: deque(maxlen=n))
        self.votes = defaultdict(lambda: {"fox": 0, "dog": 0, "person": 0})
        self.start, self.since, self.fired = {}, {}, set()
        self.last_person = -1e9

    def __call__(self, dets, now):
        if any(c == "person" and cf >= 0.3 for _, c, cf, _ in dets):
            self.last_person = now
        out = []
        for tid, cls, conf, (x1, y1, x2, y2) in dets:
            c = ((x1 + x2) / 2, (y1 + y2) / 2)
            self.start.setdefault(tid, c)
            big = y2 - y1 > self.max_frac * H or x2 - x1 > self.max_frac * W
            fox = cls == "fox" and conf >= self.t and not big
            self.hist[tid].append(fox)
            v = self.votes[tid]
            if fox:
                v["fox"] += 1
            elif cls in ("dog", "person") and conf >= 0.3:
                v[cls] += 1
            moved = abs(c[0] - self.start[tid][0]) + abs(c[1] - self.start[tid][1]) >= self.move
            ok = (sum(self.hist[tid]) >= self.k and moved and min(x2 - x1, y2 - y1) >= self.min_side
                  and v["dog"] <= self.dog_share * v["fox"] and not v["person"]
                  and now - self.last_person >= self.person_gap)
            if not ok or tid in self.fired:
                self.since.pop(tid, None)
                continue
            self.since.setdefault(tid, now)
            if now - self.since[tid] >= self.confirm:
                self.fired.add(tid)
                out.append((tid, [x1, y1, x2, y2]))
        return out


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
    meta = {k: ev[k] for k in ("start", "end", "tags", "fires", "max_conf", "dets")}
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
    ap.add_argument("--model", default=str(ROOT / "runs/fox_v2/weights/best.pt"))
    ap.add_argument("--fire-conf", type=float, default=0.4, help="порог правила выстрела (верхняя камера: 0.4)")
    ap.add_argument("--det-conf", type=float, default=0.3, help="с какой уверенности зверь начинает событие")
    ap.add_argument("--motion-area", type=int, default=200, help="мин. площадь пятна движения, px на кадре 640×360")
    ap.add_argument("--pre", type=float, default=10)
    ap.add_argument("--post", type=float, default=10)
    ap.add_argument("--max-event", type=float, default=300, help="длинное событие режется на куски, с")
    ap.add_argument("--max-gb", type=float, default=50)
    ap.add_argument("--out", default=str(ROOT / "footage/live"))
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

    while True:
        cam.start()
        motion, rule = Motion(args.motion_area), FireRule(args.fire_conf)
        model.predictor = None  # трекер с нуля после переподключения
        ev, last_clean, frames = None, time.time(), 0
        while (frame := cam.read()) is not None:
            now = time.time()
            frames += 1
            moving = motion(frame)
            r = model.track(frame, persist=True, tracker="bytetrack.yaml", conf=0.1, imgsz=W,
                            device=device, verbose=False)[0]
            dets = []
            if r.boxes.id is not None:
                for b, tid in zip(r.boxes, r.boxes.id):
                    dets.append((int(tid), r.names[int(b.cls)], round(float(b.conf), 3),
                                 [round(v) for v in b.xyxy[0].tolist()]))
            fires = rule(dets, now)
            animals = [d for d in dets if d[2] >= args.det_conf]
            trigger = moving or bool(animals)

            if trigger and ev is None:
                ev = {"start": now, "end": now, "pre": args.pre, "post": args.post, "tags": set(), "fires": [],
                      "max_conf": {}, "dets": [], "best": None, "best_score": -1}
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
                    log(f"🦊💦 ВЫСТРЕЛ (только лог): трек {tid}, рамка {xyxy}")
                    score += 10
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
                log(f"работаю: {frames} кадров, буфер {len(list(buf.glob('*.ts')))} кусков")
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
