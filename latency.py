"""Замер задержки камеры: открываем клапан в известный момент и ловим кадр, на котором появилась струя.

    .venv/bin/python latency.py --dry       # всё, кроме воды (проверка)
    .venv/bin/python latency.py -n 5        # 5 выстрелов по 0.5 с

Кадры — из регистратора (/dev/shm/fox_live.jpg, он пишет его до модели), так что меряем ровно то, что видит турель:
камера + Wi-Fi + ffmpeg. Ствол наводится в точку попадания 15.12 (дальняя стенка). Во дворе никого быть не должно.
"""

import argparse
import json
import os
import time
import urllib.request

import cv2
import numpy as np

LIVE = "/dev/shm/fox_live.jpg"
PAN, TILT = 88.5, 91.2  # точка второго попадания — проверенно безопасная


def board(path, base):
    with urllib.request.urlopen(f"{base}/{path}", timeout=3) as r:
        return json.loads(r.read() or b"{}")


ROI = (0.15, 1.0, 0.45, 0.9)  # y0, y1, x0, x1 — полоса, где летит струя (днём она тонкая, по всему кадру тонет в шуме)


def changed(f, ref):
    """Доля пикселей в полосе струи, заметно отличающихся от кадра до выстрела, %."""
    h, w = f.shape
    y0, y1, x0, x1 = int(ROI[0] * h), int(ROI[1] * h), int(ROI[2] * w), int(ROI[3] * w)
    return float((np.abs(f - ref)[y0:y1, x0:x1] > 20).mean() * 100)


def grab(last_mtime):
    """Ждём новый кадр регистратора: (время появления файла, серый уменьшенный кадр)."""
    while True:
        m = os.stat(LIVE).st_mtime
        if m != last_mtime:
            img = cv2.imread(LIVE, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                return m, cv2.resize(img, (320, 180)).astype(np.float32)
        time.sleep(0.003)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("--ms", type=int, default=500)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    base = [l.split("=", 1)[1].strip() for l in open(".env") if l.startswith("TURRET_URL")][0]

    board(f"aim?pan={PAN}&tilt={TILT}&speed=600", base)
    time.sleep(1.5)
    res = []
    for i in range(a.n):
        m, ref = grab(0)
        noise = []
        for _ in range(10):  # шум между кадрами без воды
            m, f = grab(m)
            noise.append(changed(f, ref))
            ref = f
        thr = max(noise) * 3 + 1
        board("status", base)  # «прогреть» соединение, чтобы время запроса было честным
        t0 = time.time()
        r = {"result": "dry"} if a.dry else board(f"fire?ms={a.ms}", base)
        t1 = time.time()
        hit, gaps, prev = None, [], m
        while time.time() - t0 < 6:
            m, f = grab(m)
            gaps.append(m - prev)
            prev = m
            d = changed(f, ref)
            if d > thr:
                hit = (m - t0, d)
                break
        lat = f"{hit[0]:.2f} с (изменилось {hit[1]:.1f}% при пороге {thr:.1f}%)" if hit else "струя не найдена за 6 с"
        print(f"{i + 1}: плата {r.get('result')}, запрос {1000 * (t1 - t0):.0f} мс, кадр со струёй через {lat}, "
              f"макс. дыра между кадрами {max(gaps):.2f} с", flush=True)
        if hit:
            res.append(hit[0])
        time.sleep(6)  # пауза платы между выстрелами — 5 с
        board(f"aim?pan={PAN}&tilt={TILT}&speed=600", base)
        time.sleep(1.0)
    board("park", base)
    if res:
        print(f"итого: задержка {min(res):.2f}–{max(res):.2f} с, медиана {sorted(res)[len(res) // 2]:.2f} с")


if __name__ == "__main__":
    main()
