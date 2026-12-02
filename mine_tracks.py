"""Кадры для разметки из прогона track_eval.py: клипы с выстрелом и клипы, где «лиса» двигалась без выстрела.

Запуск:
    .venv/bin/python mine_tracks.py dataset/tracks_high.jsonl --since 20261121:21 --list dataset/high_round.txt

Рамки в «вечных» местах (туйка, забор, гриль — одна и та же рамка в десятках клипов) не берём:
на странице их размечать незачем, в обучении всё неразмеченное и так фон.
Кадры кладутся в dataset/candidates/ и дописываются в candidates.jsonl — как у mine.py.
"""

import argparse
import json
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np

from label import CAND
from make_dataset import iou
from track_eval import fire_events

W, H = 1280, 720


def static_zones(recs, min_clips):
    """Медианные рамки лисьих треков, которые повторяются в min_clips+ клипах."""
    zones = []  # [рамка, множество клипов]
    for ci, r in enumerate(recs):
        by = defaultdict(list)
        for _, tid, cls, conf, b in r["dets"]:
            if cls == "fox" and conf >= 0.3:
                by[tid].append(b)
        for bs in by.values():
            box = np.median(bs, 0).tolist()
            for z in zones:
                if iou(box, z[0]) > 0.5:
                    z[1].add(ci)
                    break
            else:
                zones.append([box, {ci}])
    return [z[0] for z in zones if len(z[1]) >= min_clips]


def grab(clip, t, out):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", clip, "-frames:v", "1",
                    "-vf", f"scale={W}:{H}", "-q:v", "2", str(out)], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tracks")
    ap.add_argument("--since", default="", metavar="ГГГГММДД:ЧЧ", help="только клипы с этого часа (смена ракурса)")
    ap.add_argument("--per-clip", type=int, default=3)
    ap.add_argument("--static-clips", type=int, default=15)
    ap.add_argument("--list", required=True, help="куда записать имена кадров для review_page.py --imgs")
    args = ap.parse_args()

    since = tuple(args.since.split(":")) if args.since else ("", "")
    recs = []
    for line in open(args.tracks):
        r = json.loads(line)
        p = Path(r["clip"])
        if (p.parts[-3][-8:], p.parts[-2]) >= since:
            recs.append(r)
    static = static_zones(recs, args.static_clips)
    print(f"клипов: {len(recs)}, вечных мест: {len(static)}")

    known = {json.loads(line)["img"] for line in open(CAND / "candidates.jsonl")}
    names = []
    with open(CAND / "candidates.jsonl", "a") as out:
        for r in recs:
            by_frame = defaultdict(list)
            for n, tid, cls, conf, b in r["dets"]:
                if conf >= 0.25 and not (cls == "fox" and any(iou(b, s) > 0.5 for s in static)):
                    by_frame[n].append({"cls": cls, "conf": conf, "xyxy": b})
            fox = {n: max([d["conf"] for d in ds if d["cls"] == "fox"], default=0) for n, ds in by_frame.items()}
            if not fire_events(r, 0.6, 3, 5) and sum(c >= 0.3 for c in fox.values()) < 3:
                continue  # ни выстрела, ни подвижной лисы
            # по одному самому «лисьему» кадру из каждой трети клипа
            frames = sorted(by_frame)
            if not frames:
                continue
            picks = []
            for part in np.array_split(frames, min(args.per_clip, len(frames))):
                picks.append(max(part, key=lambda n: (fox[n], len(by_frame[n]))))
            p = Path(r["clip"])
            for n in picks:
                img = f"{p.parts[-3][-8:]}_{p.parts[-2]}_{p.stem}_t{n:04d}.jpg"
                if img not in known:
                    grab(r["clip"], n / r["fps"], CAND / img)
                    out.write(json.dumps({"img": img, "clip": r["clip"], "t": n / r["fps"], "boxes": by_frame[n]}) + "\n")
                names.append(img)
    Path(args.list).write_text("\n".join(names) + "\n")
    print(f"кадров: {len(names)} → {args.list}")


if __name__ == "__main__":
    main()
