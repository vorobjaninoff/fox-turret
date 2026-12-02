"""Проверка «как в бою»: модель + трекер по полным видео, решение о выстреле по треку.

Шаг 1 — прогон (долгий, один раз):
    .venv/bin/python track_eval.py run footage/TapoCam_XXXX --days 20261015 20261023
Шаг 2 — правила выстрела с разными порогами (быстро, по сохранённым трекам):
    .venv/bin/python track_eval.py rules

Трекер склеивает рамки одного зверя из кадра в кадр в трек. Выстрел — если в треке
лиса уверенно видна в K из последних N кадров, зверь двигается, и в кадре нет людей.
"""

import argparse
import json
import subprocess
import sys
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
from ultralytics import YOLO

from detect import pick_device

W, H = 1280, 720
OUT = Path(__file__).parent / "dataset" / "tracks.jsonl"


def frames(path, fps):
    cmd = ["ffmpeg", "-v", "error", "-hwaccel", "cuda", "-i", str(path),
           "-vf", f"fps={fps},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    while (buf := p.stdout.read(W * H * 3)) and len(buf) == W * H * 3:
        yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    p.wait()


def run(args):
    clips = sorted(c for d in args.days for c in Path(args.root).glob(f"*tapo_{d}/*/*.mp4"))
    print(f"Клипов: {len(clips)}")
    model = YOLO(args.model)
    device = pick_device()
    with open(args.out, "w") as out:
        for i, clip in enumerate(clips, 1):
            model.predictor = None  # новый клип — трекер с нуля
            dets = []
            for n, frame in enumerate(frames(clip, args.fps)):
                r = model.track(frame, persist=True, tracker="bytetrack.yaml", conf=0.1,
                                imgsz=W, device=device, verbose=False)[0]
                if r.boxes.id is None:
                    continue
                for b, tid in zip(r.boxes, r.boxes.id):
                    dets.append([n, int(tid), r.names[int(b.cls)], round(float(b.conf), 3),
                                 [round(v) for v in b.xyxy[0].tolist()]])
            out.write(json.dumps({"clip": str(clip), "fps": args.fps, "dets": dets}) + "\n")
            out.flush()
            foxes = {d[1] for d in dets if d[2] == "fox" and d[3] >= 0.4}
            print(f"[{i}/{len(clips)}] {clip.parts[-3][-8:]} {clip.parts[-2]}ч {clip.name}: "
                  f"{len({d[1] for d in dets})} треков" + (f", лисьих {len(foxes)}" if foxes else ""), flush=True)


def fire_events(rec, t, k, n, move=10, min_side=30):
    """Моменты выстрела в клипе: [(кадр, трек, рамка)] — не чаще раза на трек.

    move=10 px: лиса часто стоит и нюхает на месте (40 px терял визиты), а статичный
    предмет (Будда) дрожит в рамке на 2–5 px.
    """
    by_frame = defaultdict(list)
    for d in rec["dets"]:
        by_frame[d[0]].append(d)
    hist = defaultdict(lambda: deque(maxlen=n))  # трек → последние n отметок «лиса уверенно»
    start = {}  # трек → центр при первом появлении (для проверки движения)
    fired, events = set(), []
    for f in sorted(by_frame):
        people = any(d[2] == "person" and d[3] >= 0.3 for d in by_frame[f])
        for _, tid, cls, conf, (x1, y1, x2, y2) in by_frame[f]:
            c = ((x1 + x2) / 2, (y1 + y2) / 2)
            start.setdefault(tid, c)
            hist[tid].append(cls == "fox" and conf >= t)
            moved = abs(c[0] - start[tid][0]) + abs(c[1] - start[tid][1]) >= move
            big = min(x2 - x1, y2 - y1) >= min_side
            if tid not in fired and sum(hist[tid]) >= k and moved and big and not people:
                fired.add(tid)
                events.append((f, tid, [x1, y1, x2, y2]))
    return events


def rules(args):
    recs = [json.loads(line) for line in open(args.out)]
    # Правда по клипу — из ручной разметки: есть ли в клипе размеченная лиса / шпиц
    from make_dataset import collect
    truth = defaultdict(set)
    for img, boxes in collect().items():
        for cls, _ in boxes:
            truth[img.split("_", 2)[2].rsplit("_", 1)[0]].add(cls)  # S_xx_xx_<start>_<end>
    fox_clips = [r for r in recs if "fox" in truth[Path(r["clip"]).stem]]
    print(f"Клипов: {len(recs)}, из них с лисой по разметке: {len(fox_clips)}\n")
    print("порог  K/N  | клипов с лисой → выстрел | выстрелов в клипах без лисы (проверить) | всего выстрелов")
    for t in (0.3, 0.4, 0.5, 0.6, 0.7):
        for k, n in ((2, 4), (3, 5), (4, 6)):
            hit = sum(bool(fire_events(r, t, k, n)) for r in fox_clips)
            other = [r for r in recs if "fox" not in truth[Path(r["clip"]).stem] and fire_events(r, t, k, n)]
            total = sum(len(fire_events(r, t, k, n)) for r in recs)
            print(f" {t:.1f}  {k}/{n}  | {hit:3d} из {len(fox_clips)} ({100 * hit / max(1, len(fox_clips)):3.0f}%)"
                  f"            | {len(other):3d}                                    | {total}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("root")
    r.add_argument("--days", nargs="+", required=True)
    r.add_argument("--fps", type=float, default=10)
    r.add_argument("--model", default="runs/fox_v1/weights/best.pt")
    ru = sub.add_parser("rules")
    for p in (r, ru):
        p.add_argument("--out", default=str(OUT), help="файл с треками")
    a = ap.parse_args()
    run(a) if a.cmd == "run" else rules(a)
