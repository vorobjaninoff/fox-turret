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

## Датасет и обучение (лиса / шпиц / человек)

```bash
# 1. Отбор: кадры с животными из всех клипов (YOLOE, 2 кадра/с)
.venv/bin/python mine.py footage/TapoCam_XXXX --since 20261001
# 2. Разметка — локально в браузере...
.venv/bin/python label.py --only 20261111            # http://localhost:8000
#    ...или артефактом в claude.ai (если комп удалённый)
.venv/bin/python review_page.py --only 20261111 -o review.html
.venv/bin/python review_page.py --scan dataset/v0_scan.jsonl -o review.html  # только где модель видит лису
# 3. Датасет YOLO (в проверку — целые ночи) + обучение
.venv/bin/python make_dataset.py --val-clips 20261015_ 20261023_
.venv/bin/python train.py --name fox_v1
```

Видео (`footage/`), кадры (`dataset/`) и модели (`runs/`) в гит не идут.

## Статус

Этап 1. Своя модель **v1** (YOLO11s, 3 класса: fox, dog, person), ~770 размеченных лис
с октября–ноября. На отложенных ночах при пороге 0.4: лис находит 85% кадров,
шпицев и людей за лису — 0. Дальше — проверка по полным видео с трекером
(решение по визиту лисы, а не по кадру).
