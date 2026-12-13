"""Калибровка турели с телефона: кадр с камеры прицеливания + управление турелью + запись точек.

Запуск (на десктопе, на время калибровки):
    .venv/bin/python calibrate.py          # потом на телефоне: http://<адрес компа>:8081

Как калибровать: открыть клапан (тест-тоггл), пальцем навести струю на место на газоне, тапнуть на кадре,
куда падает вода, «Сохранить точку». 8–10 точек по всему двору. Там же — граница к соседям и потолок наклона
(таблица «поворот → макс. наклон», потом вписываем константами в прошивку). Всё пишется в calibration.json.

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
from urllib.parse import urlparse

from camera import load_camera_url, masked

ROOT = Path(__file__).parent
CALIB = ROOT / "calibration.json"
PAGE = ROOT / "calibrate.html"
W, H, FPS = 1280, 720, 4
TURRET_CMDS = {"status", "aim", "park", "valve", "fire"}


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


class Frames(threading.Thread):
    """Держит одно RTSP-подключение (stream1) и последний кадр в JPEG. Поток упал — переподключается."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url, self.jpg, self.at = url, None, 0.0

    def run(self):
        while True:
            cmd = ["ffmpeg", "-v", "error", "-rtsp_transport", "tcp", "-i", self.url, "-an",
                   "-vf", f"fps={FPS},scale={W}:{H}", "-q:v", "6", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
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


def turret(base, cmd, query):
    url = f"{base}/{cmd}" + (f"?{query}" if query else "")
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:  # 409 — отказ (мороз, перезарядка): тело всё равно JSON со статусом
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001 — турель не отвечает
        return 502, json.dumps({"result": "no_turret", "error": str(e)}).encode()


def load_calib():
    if CALIB.exists():
        return json.loads(CALIB.read_text())
    return {"frame": [W, H], "points": [], "sector": {}}


def valid(c):
    if not isinstance(c, dict) or not isinstance(c.get("points"), list) or not isinstance(c.get("sector"), dict):
        return False
    for p in c["points"]:
        if not all(isinstance(p.get(k), (int, float)) for k in ("x", "y", "pan", "tilt")):
            return False
        if not (0 <= p["x"] <= 1 and 0 <= p["y"] <= 1):
            return False
    return True


class Handler(BaseHTTPRequestHandler):
    frames: Frames = None
    turret_url = ""
    lock = threading.Lock()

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
            f = self.frames
            if not f.jpg:
                return self.send(503, b'{"error":"no_frame_yet"}')
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(f.jpg)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Age", f"{time.time() - f.at:.1f}")
            self.end_headers()
            return self.wfile.write(f.jpg)
        if u.path == "/api/calib":
            with self.lock:
                return self.send(200, json.dumps(load_calib()).encode())
        if u.path.startswith("/t/") and u.path[3:] in TURRET_CMDS:
            code, body = turret(self.turret_url, u.path[3:], u.query)
            return self.send(code, body)
        self.send(404, b'{"error":"not_found"}')

    def do_POST(self):
        if urlparse(self.path).path != "/api/calib":
            return self.send(404, b'{"error":"not_found"}')
        try:
            c = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except ValueError:
            return self.send(400, b'{"error":"bad_json"}')
        if not valid(c):
            return self.send(400, b'{"error":"bad_calibration"}')
        c["frame"] = [W, H]
        c["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            tmp = CALIB.with_suffix(".tmp")
            tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1))
            tmp.replace(CALIB)  # атомарно: оборванная запись не испортит файл
        self.send(200, b'{"ok":true}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8081)
    a = ap.parse_args()
    url = load_camera_url().replace("/stream2", "/stream1")
    Handler.frames = Frames(url)
    Handler.frames.start()
    Handler.turret_url = env("TURRET_URL", "http://turret.local").rstrip("/")
    print(f"Камера: {masked(url)}")
    print(f"Турель: {Handler.turret_url}  (если не отвечает — TURRET_URL=http://<IP турели> в .env)")
    print(f"Открывай на телефоне: http://<адрес этого компа>:{a.port}")
    ThreadingHTTPServer(("0.0.0.0", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
