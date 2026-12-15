"""Боевой режим: подтверждённая лиса (FireRule) → углы по калибровке (aim.py) → турель.

Режимы (TURRET_MODE в .env или --turret у регистратора):
  off — турель не трогаем (как раньше: выстрел только в логе);
  dry — наводимся по-настоящему, но клапан не открываем: в лог — куда целились (проверка по видео);
  wet — стреляем водой.

Как стреляем (CLAUDE.md, «Тактика»): наводимся на полной скорости (так тише), пока едем — подправляем прицел.
Огонь — только когда ствол доехал, а лиса последние STILL_S почти не двигалась: по бегущей лисе с отставанием
видео ~1 с всё равно мимо, а частые промахи приучают её к шуму. Не дождались за ENGAGE_S — отбой.
Перед огнём ещё раз: нет человека, лиса не в зоне «не стрелять». Сектор, мороз, паузу, сервы держит плата.

Наводка заранее (15.12): пока правило ещё набирает подтверждение (rule.since), берём сервы и ведём ствол
за лисой, но не стреляем. Плата не стреляет первые 0.5 с после захвата серв — это было больше половины
времени от решения до воды (0.96 с). Правило перестало подтверждать трек — паркуемся молча, в лог не пишем.

Работает в своём потоке: нейросеть не ждёт турель. Наружу — update() и preaim() каждый кадр, engage()
по решению правила и results() для лога.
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
PRE_S = 5.0         # наводка заранее дольше — отбой (правило не подтвердило лису)
PRE_DROP_S = 0.5    # правило перестало подтверждать трек дольше — отбой наводки заранее
PRE_COOL_S = 3.0    # после отбоя этот трек заранее не наводим (иначе сервы дёргаются туда-обратно)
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
        self.armed = False          # False — наводимся заранее, стрелять нельзя; True — правило решило: огонь
        self.armed_at = 0.0
        self.dropping = False       # поток уже решил бросить наводку заранее — engage() его не подхватит
        self.target = None          # трек, на который наводимся (engage может переключить)
        self.cand_seen = {}         # tid → когда правило последний раз подтверждало трек
        self.pre_cool = {}          # tid → до какого времени не наводиться на него заранее
        self.out = deque()          # итоги для события: (tid, словарь)
        self.log_steps = deque()    # шаги для лога: (время, tid, что случилось)

    # ---------- из цикла регистратора ----------
    def update(self, dets, now):
        """Каждый кадр: последние рамки треков (за ними следим, пока наводимся)."""
        with self.lock:
            for tid, _, _, (x1, y1, x2, y2) in dets:
                q = self.tracks.setdefault(tid, deque(maxlen=50))
                q.append((now, (x1 + x2) / 2, (y1 + y2) / 2, [x1, y1, x2, y2]))
            for tid in [t for t, q in self.tracks.items() if now - q[-1][0] > 10]:
                del self.tracks[tid]

    def preaim(self, cands, now):
        """Каждый кадр: {tid: с какого времени правило его подтверждает}. Наводимся заранее на самый давний."""
        if self.mode == "off":
            return
        with self.lock:
            for tid in cands:
                self.cand_seen[tid] = now
            if self.busy or now - self.rule.last_person < self.rule.person_gap:
                return
            ok = [t for t in cands if now >= self.pre_cool.get(t, 0) and t in self.tracks
                  and not (self.rule.nofire is not None and self.rule.nofire.blocks(self.tracks[t][-1][3]))]
            if not ok:
                return
            tid = min(ok, key=cands.get)
            self.busy, self.armed, self.dropping, self.target = True, False, False, tid
        self._step(tid, "наводка заранее (правило подтверждает)")
        threading.Thread(target=self._run, daemon=True).start()

    def engage(self, tid, box):
        """Правило выстрела подтвердило лису. Уже наводимся заранее — огонь разрешён (на этот трек).
        Занято настоящим выстрелом — пропускаем (пулемёта нет)."""
        if self.mode == "off":
            return False
        with self.lock:
            if self.busy and (self.armed or self.dropping):
                return False
            pre = self.busy and self.target == tid
            self.target, self.armed, self.armed_at = tid, True, time.time()
            self._step(tid, "огонь разрешён" + (" — ствол уже наведён заранее" if pre else ""))
            if self.busy:
                return True  # поток наводки заранее подхватит
            self.busy, self.dropping = True, False
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _step(self, tid, text):
        self.log_steps.append((time.time(), tid, text))

    def steps(self):
        res = []
        while self.log_steps:
            res.append(self.log_steps.popleft())
        return res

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

    def _run(self):
        r = {"mode": self.mode}
        try:
            r.update(self._engage())
        except Exception as e:  # noqa: BLE001 — поток не должен молча умереть
            r["result"] = f"error: {e}"
        with self.lock:
            if not self.armed:
                self.dropping = True  # engage() в эту щель не попадёт
        if r.get("result") != "fired":
            self._call("park")  # после настоящего выстрела плата паркуется сама
        with self.lock:
            if self.armed:
                r["t"] = round(time.time() - self.armed_at, 2)  # от решения правила до итога
                self.out.append((self.target, r))
            else:  # наводка заранее не понадобилась — это не выстрел, в итоги не пишем
                self.pre_cool[self.target] = time.time() + PRE_COOL_S
                self._step(self.target, f"наводка заранее отменена: {r.get('why', r.get('result'))}, парковка")
            self.busy = self.armed = self.dropping = False

    def _engage(self):
        t0 = time.time()
        last_aim = 0
        pan = tilt = None
        attached = None  # когда первый /aim захватил сервы
        was = set()  # какие шаги уже записали в лог
        while True:
            now = time.time()
            with self.lock:
                tid, armed = self.target, self.armed
                if not armed and (now - self.cand_seen.get(tid, 0) > PRE_DROP_S or now - t0 > PRE_S):
                    self.dropping = True
                    return {"result": "pre_drop", "why": "правило бросило трек" if now - t0 <= PRE_S
                            else f"правило не подтвердило за {PRE_S:.0f} с"}
            if armed and now - self.armed_at > ENGAGE_S:
                return {"result": "timeout"}
            hist = self._last(tid)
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
                if "aim" not in was:
                    was.add("aim")
                    self._step(tid, f"сервы взяты, наводка pan {pan:.1f} tilt {tilt:.1f}")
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
            for key, flag, text in (("arrived", arrived, "ствол доехал"), ("still", still, f"лиса стоит {STILL_S} с")):
                if flag and key not in was:
                    was.add(key)
                    self._step(tid, text)
            if armed and arrived and still and seen and now - last_aim > SETTLE_S and now - attached > ATTACH_S:
                shot = {"pan": round(pan, 1), "tilt": round(tilt, 1), "near": round(near, 3), "box": box,
                        "far": near > FAR}
                if self.mode == "dry":
                    return {**shot, "result": "dry"}
                f = self._call(f"fire?ms={FIRE_MS}")
                if f.get("result") == "refused_servos_settling":  # плата ещё не готова — пробуем снова, всё перепроверив
                    self._step(tid, "плата: сервы ещё не успокоились — повтор через 0.2 с")
                    time.sleep(0.2)
                    continue
                return {**shot, "result": f.get("result", "no_turret")}
            time.sleep(0.1)
