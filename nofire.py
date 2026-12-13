"""Зона «не стрелять» на кадре: верх стен и всё за ними (соседи слева и справа, лиса на заборе — не цель).

Второй слой к сектору в прошивке: сектор не даёт турели повернуться к соседям, а зона не даёт выбрать цель,
до которой струя дошла бы только через забор. Рисуется пальцем в портале (/nofire), хранится в nofire.json —
многоугольники в долях кадра (0…1), как calibration.json. Камеру сдвинули — рисовать заново.

Цель в зоне, если там её ноги (низ рамки — где она стоит) или центр рамки (куда целимся).
"""

import json
from pathlib import Path

import cv2
import numpy as np

PATH = Path(__file__).parent / "nofire.json"


def load(path=PATH):
    """[[[x, y], …], …] — многоугольники в долях кадра. Нет файла — пусто."""
    try:
        zones = json.loads(Path(path).read_text())["zones"]
    except (OSError, ValueError, KeyError):
        return []
    return [z for z in zones if len(z) >= 3]


def valid(data):
    zones = data.get("zones") if isinstance(data, dict) else None
    return isinstance(zones, list) and all(
        isinstance(z, list) and len(z) >= 3 and all(
            isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in p)
            for p in z) for z in zones)


class NoFire:
    """Перечитывает nofire.json, если он поменялся, — новая зона действует без перезапуска регистратора."""

    def __init__(self, w, h, path=PATH):
        self.w, self.h, self.path, self.mtime, self.polys = w, h, Path(path), None, []
        self.reload()

    def reload(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            m = None
        if m != self.mtime:
            self.mtime = m
            self.polys = [np.array([[x * self.w, y * self.h] for x, y in z], np.float32) for z in load(self.path)]

    def inside(self, x, y):
        return any(cv2.pointPolygonTest(p, (float(x), float(y)), False) >= 0 for p in self.polys)

    def blocks(self, box):
        x1, y1, x2, y2 = box
        cx = (x1 + x2) / 2
        return self.inside(cx, y2) or self.inside(cx, (y1 + y2) / 2)
