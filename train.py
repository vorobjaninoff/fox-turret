"""Дообучение YOLO на своих кадрах: лиса vs шпиц.

Запуск:
    .venv/bin/python train.py                 # датасет из make_dataset.py
    .venv/bin/python train.py --epochs 100

Готовая модель: runs/<name>/weights/best.pt
"""

import argparse
from pathlib import Path

from ultralytics import YOLO

from detect import pick_device

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="yolo11s.pt", help="с чего начинаем: n — самая лёгкая, s — точнее")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--imgsz", type=int, default=1280, help="мелкая лиса у дальней стены теряется на маленьком кадре")
    ap.add_argument("--batch", type=int, default=12)
    ap.add_argument("--name", default="fox_v0")
    ap.add_argument("--patience", type=int, default=20, help="стоп, если столько эпох без улучшения (fox_m2 стал на 52-й и вышел хуже m1)")
    args = ap.parse_args()

    root = Path(__file__).parent
    YOLO(args.model).train(
        data=str(root / "dataset/yolo/data.yaml"), epochs=args.epochs, imgsz=args.imgsz, batch=args.batch,
        device=pick_device(), project=str(root / "runs"), name=args.name, exist_ok=True,
        patience=args.patience, plots=True,
        hsv_s=0.3,  # ночью часть кадров ч/б (ИК) — не надеемся на цвет шерсти
    )
