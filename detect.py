"""Этап 1 «Глаза»: прогоняет клипы через нейросеть и размечает животных.

Запуск:
    .venv/bin/python detect.py                # все видео из папки clips/
    .venv/bin/python detect.py clips/a.mp4    # конкретные файлы

Результат в папке out/:
    <имя>_annotated.mp4   — видео с рамками
    <имя>_best_<класс>.jpg — самый уверенный кадр по каждому классу
    summary.csv           — таблица: клип, класс, сколько кадров, уверенность

Только смотрит и записывает. Ничего не стреляет.
"""

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import torch
from ultralytics import YOLOE

# Что ищем. Модель «открытого словаря»: классы задаются обычными словами,
# поэтому лису можно искать без дообучения. Список можно менять.
CLASSES = ["fox", "dog", "cat", "person"]
COLORS = {"fox": (0, 0, 255), "dog": (0, 200, 0), "cat": (255, 160, 0), "person": (200, 200, 200)}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi"}


def pick_device() -> str:
    """Видеокарта на Linux (cuda), чип Apple на маке (mps), иначе процессор."""
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def process(model, src: Path, out_dir: Path, conf: float, device: str, every: int, width: int):
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        print(f"  ! не могу открыть {src}")
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 15
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if w > width:  # 4K-кадр ужимаем: и считать быстрее, и файл на выходе меньше
        w, h = width, int(h * width / w) // 2 * 2
    writer = cv2.VideoWriter(
        str(out_dir / f"{src.stem}_annotated.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps / every, (w, h)
    )

    stats = defaultdict(lambda: {"frames": 0, "sum": 0.0, "max": 0.0, "best": None})
    n = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        n += 1
        if n % every:
            continue
        if frame.shape[1] != w:
            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        res = model.predict(frame, conf=conf, device=device, imgsz=width, verbose=False)[0]
        seen = {}
        for box in res.boxes:
            name = res.names[int(box.cls)]
            c = float(box.conf)
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            color = COLORS.get(name, (255, 255, 255))
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            cv2.putText(frame, f"{name} {c:.2f}", (x1, max(y1 - 6, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
            seen[name] = max(seen.get(name, 0.0), c)
        for name, c in seen.items():
            s = stats[name]
            s["frames"] += 1
            s["sum"] += c
            if c > s["max"]:
                s["max"], s["best"] = c, frame.copy()
        writer.write(frame)
    cap.release()
    writer.release()

    rows = []
    for name, s in sorted(stats.items(), key=lambda kv: -kv[1]["frames"]):
        cv2.imwrite(str(out_dir / f"{src.stem}_best_{name}.jpg"), s["best"])
        rows.append([src.name, name, s["frames"], n // every, f"{s['sum'] / s['frames']:.2f}", f"{s['max']:.2f}"])
        print(f"  {name:7s} кадров: {s['frames']:4d} из {n // every}  ср. уверенность {s['sum'] / s['frames']:.2f}  макс {s['max']:.2f}")
    if not rows:
        print("  ничего не найдено")
        rows.append([src.name, "-", 0, n // every, "", ""])
    return rows


def main():
    ap = argparse.ArgumentParser(description="Разметка животных на клипах с камеры")
    ap.add_argument("inputs", nargs="*", help="видеофайлы (по умолчанию — всё из clips/)")
    ap.add_argument("--model", default="yoloe-11s-seg.pt", help="s — быстрая, m/l — точнее и медленнее")
    ap.add_argument("--conf", type=float, default=0.25, help="минимальная уверенность 0..1")
    ap.add_argument("--every", type=int, default=1, help="брать каждый N-й кадр (быстрее)")
    ap.add_argument("--width", type=int, default=1280, help="ширина кадра для анализа и для выходного видео")
    ap.add_argument("--out", default="out")
    args = ap.parse_args()

    root = Path(__file__).parent
    files = [Path(p) for p in args.inputs] or sorted(
        p for p in (root / "clips").glob("*") if p.suffix.lower() in VIDEO_EXT
    )
    if len(files) == 1 and files[0].is_dir():  # можно указать папку целиком
        files = sorted(p for p in files[0].glob("*") if p.suffix.lower() in VIDEO_EXT)
    if not files:
        sys.exit("Нет видео. Положи клипы в папку clips/ или укажи файлы в команде.")

    out_dir = root / args.out
    out_dir.mkdir(exist_ok=True)
    device = pick_device()
    print(f"Модель {args.model}, устройство {device}, классы {CLASSES}")
    model = YOLOE(args.model)
    model.set_classes(CLASSES)

    rows = []
    for f in files:
        print(f"\n{f.name}")
        rows += process(model, f, out_dir, args.conf, device, args.every, args.width)

    with open(out_dir / "summary.csv", "w", newline="") as fh:
        csv.writer(fh).writerows([["clip", "class", "frames_with", "frames_total", "avg_conf", "max_conf"], *rows])
    print(f"\nГотово: {out_dir}/")


if __name__ == "__main__":
    main()
