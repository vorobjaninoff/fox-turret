"""Ручная стрельба с телефона: кадр с камеры прицеливания, «тапни на кадре → 🎯 Огонь сюда»
(углы по калибровке calibration.json, aim.py).

Запуск (на десктопе, служба fox-calibrate):
    .venv/bin/python calibrate.py          # потом на телефоне: http://<адрес компа>:8081
Кадр берётся у регистратора (/dev/shm/fox_live.jpg) — камера не любит второе подключение к stream1.
Без регистратора: --rtsp — своё подключение к камере.

Запись точек калибровки и потолка наклона (кнопки, тоггл клапана) убрана 15.12.2026 — турель откалибрована.
Перенесли турель/камеру — снимать заново: старая страница и тоггл /valve есть в git до этого коммита.

Адрес турели — TURRET_URL в .env (по умолчанию http://turret.local). Кадры 1280×720 — как у регистратора;
точки хранятся в долях кадра (0…1), чтобы не зависеть от разрешения.
"""

import argparse
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from aim import Aimer
from camera import load_camera_url, masked

ROOT = Path(__file__).parent
PAGE = ROOT / "calibrate.html"
LIVE_JPG = Path("/dev/shm/fox_live.jpg")  # последний кадр регистратора (recorder.py, share_live)
W, H, FPS = 1280, 720, 4
TURRET_CMDS = {"status", "park"}  # стрельба — только через /api/shoot (по калибровке)


def env(key, default):
    if os.environ.get(key):
        return os.environ[key]
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            k, _, v = line.strip().partition("=")
            if k.strip() == key and v.strip():
                return v.strip().strip('"').strip("'")
    return default


class SharedFrame:
    """Кадр от регистратора: он кладёт каждый кадр в LIVE_JPG. Возраст кадра — по времени записи файла."""

    def get(self):
        try:
            at = LIVE_JPG.stat().st_mtime
            return LIVE_JPG.read_bytes(), at
        except OSError:  # регистратор не запущен
            return None, 0.0


class Frames(threading.Thread):
    """Держит одно RTSP-подключение (stream1) и последний кадр в JPEG. Поток упал — переподключается."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url, self.jpg, self.at = url, None, 0.0

    def run(self):
        while True:
            cmd = ["ffmpeg", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "5000000",
                   "-fflags", "nobuffer", "-flags", "low_delay", "-i", self.url, "-an",
                   "-vf", f"fps={FPS},scale={W}:{H}", "-q:v", "6", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
            self.at = max(self.at, time.time())  # отсчёт сторожа — с момента подключения
            threading.Thread(target=self._watchdog, args=(p,), daemon=True).start()
            buf = b""
            while True:
                chunk = p.stdout.read(65536)
                if not chunk:
                    break
                buf += chunk
                while True:  # вырезаем целые JPEG: FFD8 … FFD9
                    s = buf.find(b"\xff\xd8")
                    e = buf.find(b"\xff\xd9", s + 2) if s >= 0 else -1
                    if e < 0:
                        break
                    self.jpg, self.at = buf[s:e + 2], time.time()
                    buf = buf[e + 2:]
                if len(buf) > 5_000_000:
                    buf = b""
            p.kill()
            p.wait()
            print("Камера: поток оборвался, переподключаюсь через 3 с")
            time.sleep(3)

    def get(self):
        return self.jpg, self.at

    def _watchdog(self, p):
        while p.poll() is None:  # 10 с без кадров — ffmpeg завис: убить, run() переподключится
            if time.time() - self.at > 10:
                print("Камера: 10 с без кадров — перезапускаю поток")
                p.kill()
                return
            time.sleep(1)


def turret(base, cmd, query):
    url = f"{base}/{cmd}" + (f"?{query}" if query else "")
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:  # 409 — отказ (мороз, перезарядка): тело всё равно JSON со статусом
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001 — турель не отвечает
        return 502, json.dumps({"result": "no_turret", "error": str(e)}).encode()


def shoot(base, aimer, x, y, ms):
    """Точка кадра → углы по калибровке → навестись → выстрел. Возвращает итог и тайминги."""
    t0 = time.time()
    pan, tilt, near = aimer.angles(x, y)
    res = {"pan": round(pan, 1), "tilt": round(tilt, 1), "near": round(near, 3)}
    code, body = turret(base, "aim", f"pan={pan:.1f}&tilt={tilt:.1f}&speed=120")
    s = json.loads(body)
    if s.get("result") != "ok":
        return {**res, "result": s.get("result", "no_turret")}
    # Прошивка зажала прицел (вне сектора или за краем поворота) — вода ушла бы не туда, куда просили.
    if abs(s["target_pan"] - pan) > 0.15 or abs(s["target_tilt"] - tilt) > 0.15:
        return {**res, "result": "refused_out_of_reach", "target": [s["target_pan"], s["target_tilt"]]}
    while time.time() - t0 < 15:
        if abs(s["pan"] - s["target_pan"]) < 0.1 and abs(s["tilt"] - s["target_tilt"]) < 0.1:
            break
        time.sleep(0.05)
        s = json.loads(turret(base, "status", "")[1])
    t_arrive = time.time()
    time.sleep(0.3)  # серва дотягивает и успокаивается, иначе струя смажется
    code, body = turret(base, "fire", f"ms={ms}")
    r = json.loads(body)
    if r.get("result") == "refused_servos_settling":  # сервы только что взяли — ствол дотягивается из провиса
        time.sleep(0.5)
        r = json.loads(turret(base, "fire", f"ms={ms}")[1])
    return {**res, "result": r.get("result"), "t_aim": round(t_arrive - t0, 2), "t_fire": round(time.time() - t0, 2)}


class Handler(BaseHTTPRequestHandler):
    frames = None  # SharedFrame или Frames
    turret_url = ""
    shoot_lock = threading.Lock()
    aimer: Aimer = None

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/frame.jpg":
            jpg, at = self.frames.get()
            if not jpg:
                return self.send(503, b'{"error":"no_frame_yet"}')
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpg)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Age", f"{time.time() - at:.1f}")
            self.end_headers()
            return self.wfile.write(jpg)
        if u.path == "/api/shoot":
            q = parse_qs(u.query)
            try:
                x, y = float(q["x"][0]), float(q["y"][0])
                ms = int(q.get("ms", ["1000"])[0])
            except (KeyError, ValueError):
                return self.send(400, b'{"error":"need_x_y"}')
            if not (0 <= x <= 1 and 0 <= y <= 1):
                return self.send(400, b'{"error":"x_y_out_of_frame"}')
            if not self.shoot_lock.acquire(blocking=False):
                return self.send(409, b'{"result":"busy"}')
            try:
                r = shoot(self.turret_url, self.aimer, x, y, ms)
            finally:
                self.shoot_lock.release()
            print(f"Выстрел в ({x:.3f}, {y:.3f}) → {r}")
            return self.send(200, json.dumps(r).encode())
        if u.path.startswith("/t/") and u.path[3:] in TURRET_CMDS:
            code, body = turret(self.turret_url, u.path[3:], u.query)
            return self.send(code, body)
        self.send(404, b'{"error":"not_found"}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--rtsp", action="store_true", help="своё подключение к камере вместо кадра регистратора")
    a = ap.parse_args()
    if a.rtsp:
        url = load_camera_url().replace("/stream2", "/stream1")
        Handler.frames = Frames(url)
        Handler.frames.start()
        print(f"Камера: {masked(url)}")
    else:
        Handler.frames = SharedFrame()
        print(f"Кадр: {LIVE_JPG} (от регистратора)")
    Handler.turret_url = env("TURRET_URL", "http://turret.local").rstrip("/")
    Handler.aimer = Aimer()
    print(f"Турель: {Handler.turret_url}  (если не отвечает — TURRET_URL=http://<IP турели> в .env)")
    print(f"Открывай на телефоне: http://<адрес этого компа>:{a.port}")
    ThreadingHTTPServer(("0.0.0.0", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
