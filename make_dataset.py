"""Собирает датасет YOLO из разметки.

Запуск:
    .venv/bin/python make_dataset.py --val-clips S_09_44 S_09_39 S_02_38

Источники разметки (берутся оба, если есть):
    dataset/labels.json                 — из label.py (локальная страница)
    dataset/review_db/review/*.json     — из артефакта (выгрузка его базы)

Результат: dataset/yolo/{train,val}/{images,labels} + data.yaml.
В val идут ЦЕЛЫЕ клипы, чтобы модель проверялась на том, чего не видела.
"""

import argparse
import json
import shutil
from pathlib import Path

from label import CAND, LABELS, load_frames

ROOT = Path(__file__).parent / "dataset"
CLASSES = ["fox", "dog", "person", "cat"]  # кошка — не цель (ловит мышей), но чёрную на стене модель звала лисой; мусор = просто фон
# Человек — чтобы модель не путала ноги с лисой, а турель не стреляла, когда в саду люди


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i + 1e-9)


def add_people(labeled, conf):
    """Людей готовая YOLO (обучена на COCO) находит надёжно — дорисовываем их сами, без ручной разметки."""
    from ultralytics import YOLO

    model = YOLO("yolo11m.pt")
    imgs = list(labeled)
    added = 0
    for i in range(0, len(imgs), 32):
        chunk = imgs[i:i + 32]
        for img, res in zip(chunk, model.predict([str(CAND / x) for x in chunk], classes=[0], conf=conf, imgsz=1280, verbose=False)):
            for b in res.boxes:
                xyxy = [round(v) for v in b.xyxy[0].tolist()]
                # Если человек уже отмечен вручную (или там другая рамка) — не дублируем
                if all(iou(xyxy, other) < 0.4 for _, other in labeled[img]):
                    labeled[img].append(("person", xyxy))
                    added += 1
    print(f"автоматически добавлено людей: {added}")


def collect():
    """{кадр: [(класс, xyxy), ...]} из обоих источников."""
    frames = {f["img"]: f for f in load_frames()}
    out = {}
    if LABELS.exists():
        for img, rec in json.loads(LABELS.read_text()).items():
            if not rec.get("skip") and img in frames:
                out[img] = [(b["cls"], b["xyxy"]) for b in rec["boxes"]]
    for p in sorted((ROOT / "review_db").glob("*/review/*.json")) + sorted((ROOT / "review_db" / "review").glob("*.json")):
        rec = json.loads(p.read_text())
        rec = rec.get("data", rec)
        if not rec.get("done"):
            continue
        for box_id, cls in rec["labels"].items():
            img, k = box_id.rsplit("#", 1)
            img += ".jpg"
            # старый формат: номер рамки из candidates; новый: координаты x1_y1_x2_y2
            xyxy = list(map(int, k.split("_"))) if "_" in k else frames[img]["boxes"][int(k)]["xyxy"]
            out.setdefault(img, []).append((cls, xyxy))
    # «непонятно» хоть на одной рамке — весь кадр не берём, чтобы не учить модель неправде
    return {img: boxes for img, boxes in out.items() if not any(c == "skip" for c, _ in boxes)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--val-clips", nargs="+", default=[], help="куски имён клипов, которые уходят в проверку")
    ap.add_argument("--person-conf", type=float, default=0.5, help="порог автоматической разметки людей (0 — не размечать)")
    args = ap.parse_args()

    labeled = collect()
    if args.person_conf:
        add_people(labeled, args.person_conf)
    dst = ROOT / "yolo"
    shutil.rmtree(dst, ignore_errors=True)
    count = {s: {c: 0 for c in CLASSES} | {"кадров": 0} for s in ("train", "val")}
    for img, boxes in labeled.items():
        split = "val" if any(v in img for v in args.val_clips) else "train"
        (dst / split / "images").mkdir(parents=True, exist_ok=True)
        (dst / split / "labels").mkdir(parents=True, exist_ok=True)
        shutil.copy(CAND / img, dst / split / "images" / img)
        lines = []
        for cls, (x1, y1, x2, y2) in boxes:
            if cls not in CLASSES:
                continue
            # YOLO: класс, центр и размер в долях кадра 1280×720
            lines.append(f"{CLASSES.index(cls)} {(x1 + x2) / 2560:.5f} {(y1 + y2) / 1440:.5f} {(x2 - x1) / 1280:.5f} {(y2 - y1) / 720:.5f}")
            count[split][cls] += 1
        (dst / split / "labels" / (img[:-4] + ".txt")).write_text("\n".join(lines))
        count[split]["кадров"] += 1

    (dst / "data.yaml").write_text(
        f"path: {dst.resolve()}\ntrain: train/images\nval: val/images\nnames:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES))
    )
    for s, c in count.items():
        print(s, c)


if __name__ == "__main__":
    main()
