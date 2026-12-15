"""Локальный портал: смотреть с телефона, что записал регистратор (footage/live).

Запуск:
    .venv/bin/python portal.py            # http://<адрес компа>:8080
Как служба (рядом с регистратором):
    systemd-run --user --unit=fox-portal -p Restart=always --working-directory=$PWD $PWD/.venv/bin/python portal.py

Записи только показывает, ничего не удаляет. Скачивание (?dl) отдаёт перекодированную копию (out/phone). Ещё отдаёт страницы разметки (out/review_*.html → /review/<имя>)
и принимает с них ответы (→ dataset/review_db/phone/). Пароля нет — виден всем в домашней сети, наружу не торчит.
/nofire — нарисовать пальцем зону «не стрелять» (nofire.json, читает регистратор) поверх живого кадра.
"""

import argparse
import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import nofire

ROOT = Path(__file__).parent
SHARE = re.compile(r"^[a-z0-9_.-]+\.zip$")
REVIEW = re.compile(r"^review_[a-z0-9_]+$")
DAY = re.compile(r"^\d{8}$")
FILE = re.compile(r"^\d{6}_[a-z-]+\.(mp4|jpg)$")
LIVE_JPG = Path("/dev/shm/fox_live.jpg")  # последний кадр регистратора
TYPES = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".zip": "application/zip"}
PHONE = ROOT / "out/phone"  # перекодированные копии для скачивания (живут сутки)
PHONE_LOCK = threading.Lock()


def phone_copy(src, name):
    """Клип регистратора — склейка потока камеры как есть: метки времени кривые (повторы, «240 к/с»),
    скачанный файл телефон не открывает. Перекодируем на видеокарте в ровные 15 к/с. None — не вышло."""
    dst = PHONE / name
    with PHONE_LOCK:  # Safari шлёт несколько запросов на один файл — кодируем один раз
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            return dst
        PHONE.mkdir(parents=True, exist_ok=True)
        for old in PHONE.glob("*.mp4"):
            if old.stat().st_mtime < time.time() - 86400:
                old.unlink()
        tmp = dst.with_suffix(".tmp.mp4")
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an",
                            "-vf", "scale=in_range=full:out_range=tv,format=yuv420p",  # камера пишет «полный» диапазон
                            "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "28", "-b:v", "0",
                            "-fps_mode", "cfr", "-r", "15",
                            "-movflags", "+faststart", str(tmp)], capture_output=True, timeout=120)
        if r.returncode:
            print("перекодирование не вышло:", r.stderr.decode()[-300:], flush=True)
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(dst)
        return dst


def days(out):
    return sorted((d.name for d in out.iterdir() if d.is_dir() and DAY.match(d.name)), reverse=True)


def events(out, day):
    res = []
    for js in sorted((out / day).glob("*.json"), reverse=True):
        try:
            m = json.loads(js.read_text())
        except (OSError, ValueError):
            continue  # ещё пишется
        mp4 = js.with_suffix(".mp4")
        res.append({"name": js.stem, "time": f"{js.stem[:2]}:{js.stem[2:4]}:{js.stem[4:6]}",
                    "tags": m.get("tags", []), "conf": m.get("max_conf", {}), "fires": len(m.get("fires", [])),
                    "dur": round(m.get("end", 0) - m.get("start", 0)),
                    "mb": round(mp4.stat().st_size / 1e6, 1) if mp4.exists() else 0,
                    "jpg": js.with_suffix(".jpg").exists()})
    return res


def past_fires(out, n_days=30):
    """Где правило «стреляло» (пока только в логе) и где его остановила зона — точки ног и центра в долях кадра."""
    res = []
    for day in days(out)[:n_days]:
        for js in sorted((out / day).glob("*fire*.json")) + sorted((out / day).glob("*fox*.json")):
            try:
                m = json.loads(js.read_text())
            except (OSError, ValueError):
                continue
            for kind in ("fires", "zoned"):
                for _, _, (x1, y1, x2, y2) in m.get(kind, []):
                    res.append({"day": day, "time": f"{js.stem[:2]}:{js.stem[2:4]}", "kind": kind,
                                "feet": [round((x1 + x2) / 2560, 4), round(y2 / 720, 4)],
                                "center": [round((x1 + x2) / 2560, 4), round((y1 + y2) / 1440, 4)]})
    uniq = {(r["day"], r["time"], r["kind"], tuple(r["feet"])): r for r in res}  # fire и fox — один файл дважды
    return list(uniq.values())


def day_frame(out):
    """Свежий дневной кадр без рамок (картинка клипа «только движение» около полудня) — на нём стены видны лучше, чем в ИК."""
    for day in days(out)[:7]:
        for js in sorted((out / day).glob("1[1-4]????_motion.jpg"), reverse=True):
            return f"/media/{day}/{js.name}"
    return None


class Handler(BaseHTTPRequestHandler):
    out = ROOT / "footage/live"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        parts = u.path.strip("/").split("/")
        try:
            if u.path == "/":
                self.send(200, (ROOT / "portal.html").read_bytes(), "text/html; charset=utf-8")
            elif parts[0] == "review" and len(parts) == 2 and REVIEW.match(parts[1]) and (ROOT / "out" / f"{parts[1]}.html").exists():
                self.send(200, (ROOT / "out" / f"{parts[1]}.html").read_bytes(), "text/html; charset=utf-8")
            elif parts[0] == "share" and len(parts) == 2 and SHARE.match(parts[1]):
                self.file(ROOT / "out/share" / parts[1], parts[1])  # архивы для других компов (out/share/*.zip)
            elif u.path == "/nofire":
                self.send(200, (ROOT / "nofire.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/api/nofire":
                data = {"zones": nofire.load(), "fires": past_fires(self.out), "day_jpg": day_frame(self.out)}
                self.send(200, json.dumps(data).encode(), "application/json")
            elif u.path == "/live.jpg":
                if not LIVE_JPG.exists():
                    return self.send(503, b"no frame (recorder?)", "text/plain")
                self.send(200, LIVE_JPG.read_bytes(), "image/jpeg")
            elif u.path == "/api/days":
                self.send(200, json.dumps(days(self.out)).encode(), "application/json")
            elif parts[:2] == ["api", "events"] and len(parts) == 3 and DAY.match(parts[2]):
                self.send(200, json.dumps(events(self.out, parts[2])).encode(), "application/json")
            elif parts[0] == "media" and len(parts) == 3 and DAY.match(parts[1]) and FILE.match(parts[2]):
                src = self.out / parts[1] / parts[2]
                if "dl" not in parse_qs(u.query):
                    return self.file(src)
                name = f"fox_{parts[1]}_{parts[2]}"
                if src.suffix == ".mp4" and src.exists():
                    src = phone_copy(src, name) or src
                self.file(src, name)
            else:
                self.send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError):
            pass  # телефон перемотал видео или закрыл страницу

    def do_POST(self):
        """Ответы со страницы разметки (сохраняем как есть, разбирает их потом Claude / make_dataset)
        и зона «не стрелять» со страницы /nofire."""
        n = int(self.headers.get("Content-Length", 0))
        if self.path not in ("/api/review", "/api/nofire") or not 0 < n < 5_000_000:
            return self.send(400, b"bad request", "text/plain")
        try:
            data = json.loads(self.rfile.read(n))
            if self.path == "/api/nofire":
                if not nofire.valid(data):
                    return self.send(400, b"bad zones", "text/plain")
                out = {"zones": [[[round(x, 4), round(y, 4)] for x, y in z] for z in data["zones"]],
                       "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
                tmp = nofire.PATH.with_suffix(".tmp")
                tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))
                tmp.replace(nofire.PATH)  # атомарно: регистратор не прочтёт половину
                print(f"зона «не стрелять»: {len(out['zones'])} многоугольников", flush=True)
                return self.send(200, b"ok", "text/plain")
            dst = ROOT / "dataset/review_db/phone"
            dst.mkdir(parents=True, exist_ok=True)
            (dst / time.strftime("%Y%m%d_%H%M%S.json")).write_text(json.dumps(data, ensure_ascii=False))
            self.send(200, b"ok", "text/plain")
        except ValueError:
            self.send(400, b"bad json", "text/plain")

    def file(self, p, download=None):
        """Отдаёт файл с поддержкой Range — без неё видео в Safari на iPhone не играет и не перематывается.
        download — имя файла: телефон сохранит его, а не откроет в плеере."""
        if not p.exists():
            return self.send(404, b"not found", "text/plain")
        size = p.stat().st_size
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if rng and (rng[1] or rng[2]):
            if rng[1]:
                start = int(rng[1])
                end = min(int(rng[2]), size - 1) if rng[2] else size - 1
            else:
                start = max(0, size - int(rng[2]))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                return self.end_headers()
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", TYPES[p.suffix])
        self.send_header("Accept-Ranges", "bytes")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0 and (chunk := f.read(min(1 << 20, left))):
                self.wfile.write(chunk)
                left -= len(chunk)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--out", default=str(ROOT / "footage/live"))
    args = ap.parse_args()
    Handler.out = Path(args.out)
    print(f"портал: http://0.0.0.0:{args.port} → {args.out}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
