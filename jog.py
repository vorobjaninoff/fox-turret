"""Ручное управление турелью с клавиатуры по USB — для поиска упоров и проверок.

Запуск:  .venv/bin/python jog.py            (порт найдётся сам)
         .venv/bin/python jog.py /dev/cu.usbserial-0001

Клавиши:
  ← →      поворот (pan)          ↑ ↓   наклон (tilt)
  1 2 3    шаг 1° / 5° / 10°
  - +      скорость наведения медленнее / быстрее (запоминается на плате)
  s        запомнить текущее положение (жми на каждом упоре)
  f        выстрел 300 мс (клапан); повторно в течение 5 с — плата откажет
  c        в парковку (нейтраль)
  q        выход — покажет найденные границы

Скрипт раз в секунду повторяет текущую команду, чтобы сработавший
на плате «сторож» (нет связи 5 с -> парковка) не вернул турель в центр.
"""

import curses
import glob
import os
import sys
import time

import serial

STEPS = {"1": 1, "2": 5, "3": 10}
SPEEDS = [10, 20, 40, 60, 100, 200, 400, 600]  # °/с
ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}


def read_key(scr):
    """Одна клавиша. Стрелки терминалы шлют по-разному (Esc [ C или Esc O C) — разбираем оба."""
    key = scr.getch()
    named = {curses.KEY_UP: "up", curses.KEY_DOWN: "down",
             curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right"}
    if key in named:
        return named[key]
    if key == 27:  # Esc: дальше идут остальные символы стрелки
        seq = ""
        deadline = time.time() + 0.05
        while len(seq) < 2 and time.time() < deadline:
            k = scr.getch()
            if k != -1:
                seq += chr(k)
        if len(seq) == 2 and seq[0] in "[O":
            return ARROWS.get(seq[1])
        return None
    if 0 <= key < 256:
        return chr(key)
    return None
KEEPALIVE_S = 1.0
# Как в прошивке (firmware/src/main.cpp) — держать одинаковыми.
PAN_RANGE, TILT_RANGE = (33, 118), (40, 130)  # поворот — края сектора (TILT_CEILING в прошивке)
PARK = (90, 90)
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "jog.log")


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbserial-*") + glob.glob("/dev/ttyUSB*"))
    if not ports:
        sys.exit("Плата не найдена. Подключи ESP32 по USB.")
    return ports[0]


class LoggedPort:
    """Порт, который пишет в out/jog.log всё отправленное (>>) и полученное (<<) со временем."""

    def __init__(self, port):
        self.port = port
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        self.log = open(LOG_PATH, "a", buffering=1)
        self.t0 = time.time()
        self.rx = b""
        self._write_log("==", f"старт {time.strftime('%Y-%m-%d %H:%M:%S')}")

    def _write_log(self, tag, text):
        self.log.write(f"{time.time() - self.t0:8.2f} {tag} {text}\n")

    def write(self, data):
        for line in data.decode().splitlines():
            self._write_log(">>", line)
        return self.port.write(data)

    def read(self, n):
        data = self.port.read(n)
        self.rx += data
        while b"\n" in self.rx:
            line, self.rx = self.rx.split(b"\n", 1)
            line = line.decode("utf-8", "replace").strip()
            if line:
                self._write_log("<<", line)
        return data

    def reset_input_buffer(self):
        self.port.reset_input_buffer()

    def close(self):
        self._write_log("==", "конец")
        self.log.close()
        self.port.close()


def open_port(path):
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = path, 115200, 0
    s.dtr = s.rts = False  # чтобы не перезагружать плату при подключении
    s.open()
    return LoggedPort(s)


def ask_status(port):
    """Спросить у платы, где сервы сейчас: ответ «pos <pan> <tilt> speed <°/с> servos <on|off>»."""
    port.reset_input_buffer()
    port.write(b"status\n")
    deadline = time.time() + 2
    buf = ""
    while time.time() < deadline:
        buf += port.read(512).decode("utf-8", "replace")
        for line in buf.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "pos" and parts[3] == "speed":
                return round(float(parts[1])), round(float(parts[2])), round(float(parts[4]))
        time.sleep(0.05)
    sys.exit("Плата не ответила на status — залита ли свежая прошивка?")


def main(scr, port):
    curses.curs_set(0)
    scr.nodelay(True)
    scr.keypad(True)

    time.sleep(1.5)  # дать плате загрузиться, если она всё же перезагрузилась
    pan, tilt, speed = ask_status(port)
    step = 5
    saved = []
    reply = ""
    rx = b""
    last_send = 0.0

    def send():
        nonlocal last_send
        port.write(f"aim {pan} {tilt}\n".encode())
        last_send = time.time()

    port.write(b"hold 1\n")  # пока скрипт открыт — сервы держат позицию, не обмякают
    send()

    while True:
        key = read_key(scr)
        moved = True
        if key == "left":
            pan -= step
        elif key == "right":
            pan += step
        elif key == "up":
            tilt += step
        elif key == "down":
            tilt -= step
        elif key in ("c", "C"):
            pan, tilt = PARK
        else:
            moved = False
            if key in ("q", "Q"):
                return saved
            if key in ("s", "S"):
                saved.append((pan, tilt))
            if key in ("f", "F"):
                port.write(b"fire 300\n")
            if key in STEPS:
                step = STEPS[key]
            if key in ("-", "_", "+", "="):
                faster = [v for v in SPEEDS if v > speed]
                slower = [v for v in SPEEDS if v < speed]
                if key in ("+", "=") and faster:
                    speed = faster[0]
                elif key in ("-", "_") and slower:
                    speed = slower[-1]
                port.write(f"speed {speed}\n".encode())

        pan = max(PAN_RANGE[0], min(PAN_RANGE[1], pan))
        tilt = max(TILT_RANGE[0], min(TILT_RANGE[1], tilt))
        if moved or time.time() - last_send > KEEPALIVE_S:
            send()

        rx += port.read(512)
        if b"\n" in rx:
            *lines, rx = rx.split(b"\n")
            lines = [l.decode("utf-8", "replace").strip() for l in lines if l.strip()]
            if lines:
                reply = lines[-1]

        scr.erase()
        scr.addstr(0, 0, "Fox Turret — ручное управление")
        scr.addstr(2, 0, f"  поворот (pan):  {pan:3d}°      ← →")
        scr.addstr(3, 0, f"  наклон  (tilt): {tilt:3d}°      ↑ ↓")
        scr.addstr(4, 0, f"  шаг: {step}°   (1 / 2 / 3)     скорость: {speed}°/с   (- / +)")
        scr.addstr(6, 0, "  s — запомнить   c — в парковку   f — выстрел   q — выход")
        scr.addstr(7, 0, "  Загудела серва в упоре — сразу шаг назад!")
        scr.addstr(9, 0, f"  плата: {reply[:60]}")
        scr.addstr(11, 0, "  запомнено: " + "  ".join(f"({p},{t})" for p, t in saved[-8:]))
        scr.refresh()
        time.sleep(0.02)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else find_port()
    port = open_port(path)
    try:
        saved = curses.wrapper(main, port)
    finally:
        port.write(b"park\nhold 0\n")
        port.close()

    print("Турель отправлена в центр.")
    if saved:
        pans = [p for p, _ in saved]
        tilts = [t for _, t in saved]
        print("Запомненные точки:", saved)
        print(f"Поворот: от {min(pans)}° до {max(pans)}°")
        print(f"Наклон:  от {min(tilts)}° до {max(tilts)}°")
