# Заливка по Wi-Fi (env:ota): пароль берём из include/secrets.h (OTA_PASS) — один пароль в одном месте,
# без переменных окружения. Запасной путь — переменная TURRET_OTA_PASS.
# Обратный порт: espota просит плату подключиться к компу и забрать прошивку; по умолчанию порт случайный,
# и фаервол его режет. Фиксируем OTA_HOST_PORT — его один раз открыть в firewalld.
import os
import re

Import("env")  # noqa: F821 — даёт PlatformIO

OTA_HOST_PORT = 3233

secrets = os.path.join(env.subst("$PROJECT_DIR"), "include", "secrets.h")  # noqa: F821
password = os.environ.get("TURRET_OTA_PASS")
if not password and os.path.exists(secrets):
    m = re.search(r'#define\s+OTA_PASS\s+"([^"]*)"', open(secrets, encoding="utf-8").read())
    password = m and m.group(1)
if not password:
    raise SystemExit("Нет пароля OTA: нужен firmware/include/secrets.h с OTA_PASS (или TURRET_OTA_PASS)")
env.Append(UPLOAD_FLAGS=[f"--auth={password}", f"--host_port={OTA_HOST_PORT}"])  # noqa: F821
