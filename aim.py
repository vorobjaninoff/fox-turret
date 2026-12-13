"""Пересчёт «точка на кадре → углы турели» по калибровке (calibration.json, её пишет calibrate.py).

Точки кадра — в долях (0…1), как в calibration.json. Метод: по 6 ближайшим калибровочным точкам строим
локальную плоскость (взвешенно, ближние важнее) — так учитываются и дуга струи, и перспектива камеры.
Проверено 13.12.2026 горшком: 5 из 5 с первого выстрела там, где точки стоят плотно.

Сектор стрельбы здесь НЕ проверяется — его держит прошивка (TILT_CEILING), что бы ни пришло с компа.
"""

import json
from pathlib import Path

import numpy as np

CALIB = Path(__file__).parent / "calibration.json"


class Aimer:
    def __init__(self, path=CALIB, k=6):
        self.path, self.k, self.mtime = Path(path), k, None
        self.reload()

    def reload(self):
        """Перечитать калибровку, если файл поменялся (новые точки со страницы калибровки)."""
        m = self.path.stat().st_mtime
        if m == self.mtime:
            return
        pts = json.loads(self.path.read_text())["points"]
        if len(pts) < self.k:
            raise ValueError(f"в калибровке {len(pts)} точек, нужно хотя бы {self.k}")
        self.X = np.array([[p["x"], p["y"]] for p in pts])
        self.Y = np.array([[p["pan"], p["tilt"]] for p in pts], float)
        self.mtime = m

    def angles(self, x, y):
        """(x, y) в долях кадра → (поворот, наклон, расстояние до ближайшей точки калибровки).
        Расстояние — мера доверия: > 0.1 кадра значит, что рядом нет точек и это экстраполяция."""
        self.reload()
        d = np.hypot(*(self.X - [x, y]).T)
        idx = np.argsort(d)[:self.k]
        w = np.sqrt(1 / (d[idx] + 0.02))[:, None]
        A = np.c_[np.ones(self.k), self.X[idx]]
        coef, *_ = np.linalg.lstsq(A * w, self.Y[idx] * w, rcond=None)
        pan, tilt = np.array([1, x, y]) @ coef
        return float(pan), float(tilt), float(d[idx[0]])
