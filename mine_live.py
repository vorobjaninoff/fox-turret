"""Кадры для разметки из записей регистратора (footage/live): события, где модель видела зверя или человека.

Запуск:
    .venv/bin/python mine_live.py 20261202 20261203 --list dataset/live_round.txt

Из каждого события — кадры раз в 0.5 с, где модель что-то видит (≥ --conf), равномерно по событию,
не больше --per-event (длинный визит лисы — до --per-long). События «только движение» не берём.
Кадры → dataset/candidates/<день>_<час>_live_<ЧЧММСС>_t<номер>.jpg, рамки → candidates.jsonl (как mine.py).
"""

import argparse
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from detect import pick_device
from label import CAND

ROOT = Path(__file__).parent
W, H, STEP = 1280, 720, 0.5


def frames(clip):
    """Кадры клипа раз в STEP секунд, 1280×720."""
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(clip), "-vf", f"fps={1 / STEP},scale={W}:{H}",
                          "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"], stdout=subprocess.PIPE)
    n = 0
    while len(buf := p.stdout.read(W * H * 3)) == W * H * 3:
        yield n, np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        n += 1
    p.wait()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("days", nargs="+", help="папки footage/live/<ГГГГММДД>")
    ap.add_argument("--model", default=str(ROOT / "runs/fox_m1/weights/best.pt"))
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--per-event", type=int, default=12)
    ap.add_argument("--per-long", type=int, default=40, help="для событий длиннее минуты")
    ap.add_argument("--list", required=True, help="куда записать имена кадров (для review_page.py --imgs)")
    args = ap.parse_args()

    model, device = YOLO(args.model), pick_device()
    known = {json.loads(line)["img"] for line in open(CAND / "candidates.jsonl")}
    names = []
    with open(CAND / "candidates.jsonl", "a") as out:
        for day in args.days:
            for js in sorted((ROOT / "footage/live" / day).glob("*.json")):
                meta = json.loads(js.read_text())
                clip = js.with_suffix(".mp4")
                if set(meta["tags"]) <= {"motion"} or not clip.exists():
                    continue
                hits = []  # (номер кадра, кадр, рамки)
                for n, im in frames(clip):
                    r = model.predict(im, conf=args.conf, imgsz=W, device=device, verbose=False)[0]
                    boxes = [{"cls": r.names[int(b.cls)], "conf": round(float(b.conf), 3),
                              "xyxy": [round(v) for v in b.xyxy[0].tolist()]} for b in r.boxes]
                    if boxes:
                        hits.append((n, im, boxes))
                cap = args.per_long if meta["end"] - meta["start"] > 60 else args.per_event
                pick = [hits[i] for i in np.unique(np.linspace(0, len(hits) - 1, min(cap, len(hits))).round().astype(int))] if hits else []
                for n, im, boxes in pick:
                    img = f"{day}_{js.stem[:2]}_live_{js.stem[:6]}_t{n:04d}.jpg"
                    if img not in known:
                        cv2.imwrite(str(CAND / img), im, [cv2.IMWRITE_JPEG_QUALITY, 92])
                        out.write(json.dumps({"img": img, "clip": str(clip), "t": n * STEP, "boxes": boxes}) + "\n")
                    names.append(img)
                print(f"{day}/{js.stem}: кадров с рамками {len(hits)}, взято {len(pick)}", flush=True)
    Path(args.list).write_text("\n".join(names) + "\n")
    print(f"кадров: {len(names)} → {args.list}")


if __name__ == "__main__":
    main()
