# Fox Turret 🦊💦

Камера видит лису → нейросеть её определяет → ESP32 наводит сервы и открывает воду.
Подробности о железе и этапах — в `CLAUDE.md`.

## Установка (Linux или Mac)

```bash
git clone https://github.com/vorobjaninoff/fox-turret.git
cd fox-turret
python3 -m venv .venv                      # отдельное окружение, чтобы не мусорить в системе
.venv/bin/pip install -r requirements.txt  # YOLO + PyTorch (несколько ГБ)
```

## Запуск

```bash
.venv/bin/python detect.py /путь/к/папке/с/клипами   # вся папка
.venv/bin/python detect.py clip1.mp4 clip2.mp4       # отдельные файлы
.venv/bin/python detect.py --every 2 ...             # каждый 2-й кадр, быстрее
```

При первом запуске скачаются модель (~30 МБ) и текстовый энкодер (~570 МБ).
Результат — в `out/`: видео с рамками, лучший кадр по каждому классу, `summary.csv`.

## Статус

Этап 1. Готовая модель YOLOE находит животных, но лису от шпица не отличает
(лиса у неё то `cat`, то `dog`). Дальше — дообучение на своих клипах.
