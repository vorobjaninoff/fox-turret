"""Проверка живого потока с камеры (RTSP): картинка, кадры в секунду, задержка.

Адрес камеры берётся из файла .env (он не попадает в git):
    CAMERA_URL=rtsp://ЛОГИН:ПАРОЛЬ@IP:554/stream2

Запуск:  .venv/bin/python camera.py            (stream2 — лёгкий поток для детекции)
         .venv/bin/python camera.py --hd       (stream1 — 2K, для сравнения)
         .venv/bin/python camera.py --detect   (рамки лиса/собака/кошка/человек, YOLOE)
         .venv/bin/python camera.py --detect runs/fox_v1/weights/best.pt   (своя модель)

Откроются два окна: «Camera» и «Clock». Чтобы замерить задержку, наведи камеру
на экран с часами: разница между часами на экране и часами в кадре и есть задержка.
Клавиши в окне камеры:  s — сохранить кадр в out/,  q — выход.
"""

import argparse
import os
import re
import sys
import threading
import time

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")  # TCP надёжнее по Wi-Fi

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))


def load_camera_url():
    path = os.path.join(ROOT, ".env")
    if not os.path.exists(path):
        sys.exit("Нет файла .env. Создай его рядом со скриптом со строкой CAMERA_URL=rtsp://...")
    for line in open(path, encoding="utf-8"):
        key, _, value = line.strip().partition("=")
        if key.strip() == "CAMERA_URL" and value.strip():
            return value.strip().strip('"').strip("'")
    sys.exit("В .env нет строки CAMERA_URL=rtsp://...")


def masked(url):
    """Адрес без пароля — чтобы его можно было показывать на экране и в логах."""
    return re.sub(r"//([^:/@]+):[^@]*@", r"//\1:***@", url)


class LatestFrame:
    """Читает поток в отдельном потоке и хранит только последний кадр —
    иначе кадры копятся в очереди и задержка растёт."""

    def __init__(self, url):
        self.cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        self.frame, self.count, self.alive = None, 0, self.cap.isOpened()
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.alive:
            ok, frame = self.cap.read()
            if not ok:
                self.alive = False
                break
            with self.lock:
                self.frame, self.count = frame, self.count + 1

    def get(self):
        with self.lock:
            return self.frame, self.count


def clock_image():
    img = np.full((220, 900, 3), 255, np.uint8)
    t = time.time()
    text = time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 10) % 10}"
    cv2.putText(img, text, (30, 150), cv2.FONT_HERSHEY_SIMPLEX, 4, (0, 0, 0), 10)
    return img


def load_detector(weights):
    """YOLOE (стандартные веса, классы задаём словами) или своя обученная модель (fox_v1)."""
    from detect import CLASSES, pick_device
    from ultralytics import YOLO, YOLOE
    if "yoloe" in os.path.basename(weights):
        model = YOLOE(weights)
        model.set_classes(CLASSES)
    else:
        model = YOLO(weights)
    return model, pick_device()


def draw_detections(model, device, frame, conf):
    from detect import COLORS
    t = time.time()
    res = model.predict(frame, conf=conf, device=device, imgsz=frame.shape[1], verbose=False)[0]
    ms = (time.time() - t) * 1000
    for box in res.boxes:
        name, c = res.names[int(box.cls)], float(box.conf)
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        color = COLORS.get(name, (255, 255, 255))
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        cv2.putText(frame, f"{name} {c:.2f}", (x1, max(y1 - 6, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
    return ms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hd", action="store_true", help="stream1 (2K) вместо stream2")
    ap.add_argument("--detect", nargs="?", const="yoloe-11s-seg.pt", metavar="ВЕСА",
                    help="распознавать на лету (по умолчанию yoloe-11s-seg.pt; или путь к fox_v1 best.pt)")
    ap.add_argument("--conf", type=float, default=0.25, help="минимальная уверенность 0..1")
    args = ap.parse_args()

    model = device = None
    infer_ms = 0.0
    if args.detect:
        print("Загружаю модель", args.detect)
        model, device = load_detector(os.path.join(ROOT, args.detect) if not os.path.isabs(args.detect) else args.detect)
        print("Устройство:", device)

    url = load_camera_url()
    if args.hd:
        url = url.replace("/stream2", "/stream1")
    print("Подключаюсь:", masked(url))

    stream = LatestFrame(url)
    if not stream.alive:
        sys.exit("Не удалось подключиться. Проверь IP камеры, логин/пароль Camera Account "
                 "и что Мак в той же сети.")

    t0, last_count, fps, shown = time.time(), 0, 0.0, None
    while True:
        frame, count = stream.get()
        if not stream.alive:
            sys.exit("Поток оборвался.")
        if time.time() - t0 >= 1.0:
            fps = (count - last_count) / (time.time() - t0)
            t0, last_count = time.time(), count
        if frame is not None and count != shown:
            shown = count
            h, w = frame.shape[:2]
            view = frame.copy()
            if model is not None:
                infer_ms = 0.8 * infer_ms + 0.2 * draw_detections(model, device, view, args.conf)
            label = f"{w}x{h}  {fps:.1f} fps" + (f"  model {infer_ms:.0f} ms" if model is not None else "")
            cv2.putText(view, label, (10, h - 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
            cv2.imshow("Camera", view)
        cv2.imshow("Clock", clock_image())

        key = cv2.waitKey(10) & 0xFF
        if key == ord("q"):
            break
        if key == ord("s") and frame is not None:
            os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
            path = os.path.join(ROOT, "out", time.strftime("snapshot_%Y%m%d_%H%M%S.jpg"))
            cv2.imwrite(path, frame)
            print("Сохранил", path)

    stream.alive = False
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
