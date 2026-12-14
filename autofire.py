"""Боевой режим: подтверждённая лиса (FireRule) → углы по калибровке (aim.py) → турель.

Режимы (TURRET_MODE в .env или --turret у регистратора):
  off — турель не трогаем (как раньше: выстрел только в логе);
  dry — наводимся по-настоящему, но клапан не открываем: в лог — куда целились (проверка по видео);
  wet — стреляем водой.

Как стреляем (CLAUDE.md, «Тактика»): наводимся на полной скорости (так тише), пока едем — подправляем прицел.
Огонь — только когда ствол доехал, а лиса последние STILL_S почти не двигалась: по бегущей лисе с отставанием
видео ~1 с всё равно мимо, а частые промахи приучают её к шуму. Не дождались за ENGAGE_S — отбой.
Перед огнём ещё раз: нет человека, лиса не в зоне «не стрелять». Сектор, мороз, паузу, сервы держит плата.

Работает в своём потоке: нейросеть не ждёт турель. Наружу — update() каждый кадр и results() для лога.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque

from pathlib import Path

from aim import Aimer

SPEED = 600         # °/с — максимум платы: быстрый короткий доворот тише медленного (проверено на турели 13.12)
ENGAGE_S = 6.0      # сколько пытаемся навестись, потом отбой
STILL_S = 0.5       # лиса должна почти стоять столько секунд перед огнём
STILL_PX = 25       # «почти стоять»: центр рамки сдвинулся не больше, px на кадре 1280×720
LOST_S = 1.0        # трек не видно дольше — отбой
SETTLE_S = 0.4      # ствол доехал — дать серве успокоиться
ATTACH_S = 0.6      # плата не стреляет первые 0.5 с после захвата серв (refused_servos_settling) — ждём с запасом
FIRE_MS = 1200      # длина струи
FAR = 0.1           # до ближайшей точки калибровки дальше (доля кадра) — прицел — догадка
MODES = ("off", "dry", "wet")
ROOT = Path(__file__).parent


def env(key, default):
    """Переменная окружения или строка KEY=… из .env."""
    if os.environ.get(key):
        return os.environ[key]
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            k, _, v = line.strip().partition("=")
            if k.strip() == key and v.strip():
                return v.strip().strip('"').strip("'")
    return default


class AutoFire:
    def __init__(self, base, mode, w, h, rule, log):
        assert mode in MODES
        self.base, self.mode, self.w, self.h, self.rule, self.log = base.rstrip("/"), mode, w, h, rule, log
        self.aimer = Aimer() if mode != "off" else None
        self.tracks = {}            # tid → deque[(время, центр x, центр y, рамка)]
        self.lock = threading.Lock()
        self.busy = False
        self.out = deque()          # итоги для события: (tid, словарь)

    # ---------- из цикла регистратора ----------
    def update(self, dets, now):
        """Каждый кадр: последние рамки треков (за ними следим, пока наводимся)."""
        with self.lock:
            for tid, _, _, (x1, y1, x2, y2) in dets:
                q = self.tracks.setdefault(tid, deque(maxlen=50))
                q.append((now, (x1 + x2) / 2, (y1 + y2) / 2, [x1, y1, x2, y2]))
            for tid in [t for t, q in self.tracks.items() if now - q[-1][0] > 10]:
                del self.tracks[tid]

    def engage(self, tid, box):
        """Правило выстрела подтвердило лису. Занято другим выстрелом — пропускаем (пулемёта нет)."""
        if self.mode == "off" or self.busy:
            return False
        self.busy = True
        threading.Thread(target=self._run, args=(tid,), daemon=True).start()
        return True

    def results(self):
        res = []
        while self.out:
            res.append(self.out.popleft())
        return res

    # ---------- поток выстрела ----------
    def _call(self, path):
        try:
            with urllib.request.urlopen(f"{self.base}/{path}", timeout=2) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:  # 409 — плата отказала: тело — статус с причиной
            try:
                return json.loads(e.read())
            except ValueError:
                return {"result": f"http_{e.code}"}
        except (OSError, ValueError):
            return {"result": "no_turret"}

    def _last(self, tid):
        with self.lock:
            q = self.tracks.get(tid)
            return list(q) if q else []

    def _run(self, tid):
        t0 = time.time()
        r = {"mode": self.mode}
        try:
            r.update(self._engage(tid, t0))
        except Exception as e:  # noqa: BLE001 — поток не должен молча умереть
            r["result"] = f"error: {e}"
        r["t"] = round(time.time() - t0, 2)
        if r.get("result") != "fired":
            self._call("park")  # после настоящего выстрела плата паркуется сама
        self.out.append((tid, r))
        self.busy = False

    def _engage(self, tid, t0):
        last_aim = 0
        pan = tilt = None
        attached = None  # когда первый /aim захватил сервы
        while time.time() - t0 < ENGAGE_S:
            hist = self._last(tid)
            now = time.time()
            if not hist or now - hist[-1][0] > LOST_S:
                return {"result": "lost"}
            _, cx, cy, box = hist[-1]
            if self.rule.nofire is not None and self.rule.nofire.blocks(box):
                return {"result": "zone", "box": box}
            if now - self.rule.last_person < self.rule.person_gap:
                return {"result": "person"}
            p, t, near = self.aimer.angles(cx / self.w, cy / self.h)
            if pan is None or (now - last_aim > 0.25 and (abs(p - pan) > 0.5 or abs(t - tilt) > 0.5)):
                pan, tilt, last_aim = p, t, now
                attached = attached or now
                s = self._call(f"aim?pan={pan:.1f}&tilt={tilt:.1f}&speed={SPEED}")
                if s.get("result") != "ok":
                    return {"result": s.get("result", "no_turret")}
                if abs(s["target_pan"] - pan) > 0.15 or abs(s["target_tilt"] - tilt) > 0.15:
                    # плата зажала прицел сектором/краем — вода ушла бы не туда, куда целились
                    return {"result": "out_of_reach", "pan": round(pan, 1), "tilt": round(tilt, 1)}
            s = self._call("status")
            arrived = (s.get("result") == "ok" and abs(s["pan"] - s["target_pan"]) < 0.1
                       and abs(s["tilt"] - s["target_tilt"]) < 0.1)
            recent = [(x, y) for ts, x, y, _ in hist if now - ts <= STILL_S]
            still = (hist[0][0] <= now - STILL_S and len(recent) >= 2
                     and max(abs(x - recent[-1][0]) + abs(y - recent[-1][1]) for x, y in recent) <= STILL_PX)
            seen = now - hist[-1][0] <= 0.3  # стреляем по лисе, которую видно сейчас, а не по месту, где она была
            if arrived and still and seen and now - last_aim > SETTLE_S and now - attached > ATTACH_S:
                shot = {"pan": round(pan, 1), "tilt": round(tilt, 1), "near": round(near, 3), "box": box,
                        "far": near > FAR}
                if self.mode == "dry":
                    return {**shot, "result": "dry"}
                f = self._call(f"fire?ms={FIRE_MS}")
                if f.get("result") == "refused_servos_settling":  # плата ещё не готова — пробуем снова, всё перепроверив
                    time.sleep(0.2)
                    continue
                return {**shot, "result": f.get("result", "no_turret")}
            time.sleep(0.1)
        return {"result": "timeout"}
