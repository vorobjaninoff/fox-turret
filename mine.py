"""Отбор кадров для датасета: ищет животных во всех клипах с камеры.

Запуск:
    .venv/bin/python mine.py /run/media/.../TapoCam_XXXX --since 20261001

Берёт 2 кадра в секунду, прогоняет через YOLOE и сохраняет только те кадры,
где найдено животное. Класс модели («fox»/«dog»/«cat») — лишь подсказка:
настоящий класс потом проставляем вручную в label.py.

Результат в dataset/candidates/:
    <дата>_<час>_<клип>_<кадр>.jpg  — кадр 1280 px
    candidates.jsonl                — по строке на кадр: рамки, догадка модели
    done.txt                        — обработанные клипы (можно прервать и продолжить)
"""

import argparse
import json
import subprocess
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLOE

from detect import pick_device

CLASSES = ["fox", "dog", "cat", "person"]
ANIMALS = {"fox", "dog", "cat"}
W, H = 1280, 720


def frames(path: Path, fps: float):
    """Кадры клипа через ffmpeg (декодирует видеокарта, если может)."""
    cmd = ["ffmpeg", "-v", "error", "-hwaccel", "cuda", "-i", str(path),
           "-vf", f"fps={fps},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size = W * H * 3
    while (buf := p.stdout.read(size)) and len(buf) == size:
        yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    p.wait()


def main():
    ap = argparse.ArgumentParser(description="Отбор кадров с животными для датасета")
    ap.add_argument("root", help="папка камеры (с подпапками new_tapo_ДАТА/ЧАС/)")
    ap.add_argument("--since", default="20261001", help="с какой даты, ГГГГММДД")
    ap.add_argument("--until", default="99999999", help="по какую дату включительно")
    ap.add_argument("--fps", type=float, default=2, help="сколько кадров в секунду смотреть")
    ap.add_argument("--conf", type=float, default=0.15, help="порог низкий: лучше лишний кадр, чем пропущенная лиса")
    ap.add_argument("--per-clip", type=int, default=12, help="максимум кадров с одного клипа")
    ap.add_argument("--focus", action="append", default=[], metavar="ГГГГММДД:ЧЧММ-ЧЧММ",
                    help="окно, где точно есть лиса со шпицами: оттуда берём кадров больше (можно несколько)")
    ap.add_argument("--focus-per-clip", type=int, default=40)
    ap.add_argument("--model", default="yoloe-11l-seg.pt")
    ap.add_argument("--out", default="dataset/candidates")
    args = ap.parse_args()

    clips = sorted(
        p for p in Path(args.root).glob("*tapo_*/*/*.mp4")
        if args.since <= p.parts[-3].split("_")[-1] <= args.until
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    done_file = out / "done.txt"
    done = set(done_file.read_text().split()) if done_file.exists() else set()
    todo = [c for c in clips if str(c) not in done]
    print(f"Клипов с {args.since}: {len(clips)}, осталось обработать: {len(todo)}")

    device = pick_device()
    model = YOLOE(args.model)
    model.set_classes(CLASSES)

    with open(out / "candidates.jsonl", "a") as log, open(done_file, "a") as done_log:
        for i, clip in enumerate(todo, 1):
            date, hour = clip.parts[-3].split("_")[-1], clip.parts[-2]
            # Время начала клипа — в имени файла (секунды Unix): S_xx_xx_<начало>_<конец>.mp4
            hhmm = datetime.fromtimestamp(int(clip.stem.split("_")[3])).strftime("%H%M")
            focus = any(f[:8] == date and f[9:13] <= hhmm <= f[14:18] for f in args.focus)
            per_clip = args.focus_per_clip if focus else args.per_clip
            hits = []
            for n, frame in enumerate(frames(clip, args.fps)):
                res = model.predict(frame, conf=0.05 if focus else args.conf, device=device, imgsz=W, verbose=False)[0]
                boxes = [
                    {"cls": res.names[int(b.cls)], "conf": round(float(b.conf), 3),
                     "xyxy": [round(float(v)) for v in b.xyxy[0]]}
                    for b in res.boxes
                ]
                if any(b["cls"] in ANIMALS for b in boxes):
                    hits.append((n, frame, boxes))
            # Соседние кадры почти одинаковые — берём равномерно не больше per-clip штук
            if len(hits) > per_clip:
                idx = np.linspace(0, len(hits) - 1, per_clip).round().astype(int)
                hits = [hits[j] for j in idx]
            for n, frame, boxes in hits:
                name = f"{date}_{hour}_{clip.stem}_{n:03d}.jpg"
                cv2.imwrite(str(out / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
                log.write(json.dumps({"img": name, "clip": str(clip), "t": n / args.fps, "boxes": boxes}) + "\n")
            log.flush()
            done_log.write(f"{clip}\n")
            done_log.flush()
            best = max((b["conf"] for _, _, bs in hits for b in bs if b["cls"] in ANIMALS), default=0)
            print(f"[{i}/{len(todo)}] {date} {hour}ч {clip.name}: " + (f"{len(hits)} кадр(ов), макс {best:.2f}" if hits else "-"))

    print(f"Готово: {out}/")


if __name__ == "__main__":
    main()
