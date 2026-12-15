"""Собирает страницу разметки для claude.ai (артефакт) — если комп удалённый и localhost не открыть.

Запуск:
    .venv/bin/python review_page.py --only 20261111 --focus 20261111:1737-1747 -o review.html

В страницу зашиваются вырезки зверей (по рамкам из dataset/candidates/).
Ответы человек сохраняет в базу артефакта, её выгрузка — dataset/review_db/ (берёт make_dataset.py).
"""

import argparse
import base64
import json
from datetime import datetime
from pathlib import Path

import cv2

from label import CAND, load_frames

TEMPLATE = Path(__file__).parent / "review_template.html"


def crop(im, xyxy, pad=0.35, side=200):
    """Рамка + немного окружения, длинная сторона = side пикселей."""
    x1, y1, x2, y2 = map(int, xyxy)
    w, h = x2 - x1, y2 - y1
    H, W = im.shape[:2]
    cx1, cy1 = max(0, int(x1 - pad * w)), max(0, int(y1 - pad * h))
    c = im[cy1:min(H, int(y2 + pad * h)), cx1:min(W, int(x2 + pad * w))]
    s = side / max(c.shape[:2])
    c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    # Рамку модели рисуем поверх: видно, про какого именно зверя вопрос (в кадре их может быть несколько)
    p1 = (round((x1 - cx1) * s), round((y1 - cy1) * s))
    p2 = (round((x2 - cx1) * s) - 1, round((y2 - cy1) * s) - 1)
    cv2.rectangle(c, p1, p2, (0, 0, 0), 4)
    cv2.rectangle(c, p1, p2, (0, 255, 255), 2)
    return base64.b64encode(cv2.imencode(".jpg", c, [cv2.IMWRITE_JPEG_QUALITY, 72])[1]).decode()


def scan_frames(args):
    """Кадры, где обученная модель видит лису: по клипу не больше per_clip, самые уверенные."""
    by_clip = {}
    for line in open(args.scan):
        d = json.loads(line)
        fox = max([b["conf"] for b in d["boxes"] if b["cls"] == "fox"], default=0)
        if fox >= args.min_fox and d["img"].startswith(args.only):
            by_clip.setdefault(d["clip"], []).append((fox, d))
    for items in by_clip.values():
        for _, d in sorted(items, key=lambda x: -x[0])[: args.per_clip]:
            boxes = [b for b in d["boxes"] if b["conf"] >= 0.15]
            yield {"img": d["img"], "clip": d["clip"], "boxes": [
                {"xyxy": b["xyxy"], "cls": b["cls"], "guess": f"{b['cls']} {b['conf']:.2f}"} for b in boxes]}


def clip_start(f):
    """Время начала клипа: у камер Tapo — в имени (S_09_51_<старт>_<конец>), у регистратора — день из кадра + ЧЧММСС."""
    stem = Path(f["clip"]).stem
    try:
        return int(stem.split("_")[3])
    except (IndexError, ValueError):
        return int(datetime.strptime(f["img"][:8] + stem[:6], "%Y%m%d%H%M%S").timestamp())


def box_frames(ids):
    """Только перечисленные рамки (id «кадр#x1_y1_x2_y2»), любых классов — для разбора спорных."""
    want = {}
    for i in ids:
        img, k = i.rsplit("#", 1)
        want.setdefault(img + ".jpg", set()).add(k)
    seen = set()
    for line in open(CAND / "candidates.jsonl"):
        d = json.loads(line)
        if d["img"] not in want or d["img"] in seen:
            continue
        seen.add(d["img"])
        boxes = [{"xyxy": b["xyxy"], "cls": b["cls"], "guess": f"{b['cls']} {b['conf']:.2f}"}
                 for b in d["boxes"] if "_".join(map(str, b["xyxy"])) in want[d["img"]]]
        yield {"img": d["img"], "clip": d["clip"], "boxes": boxes}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--focus", action="append", default=[], metavar="ГГГГММДД:ЧЧММ-ЧЧММ")
    ap.add_argument("--scan", help="вместо рамок YOLOE — прогон обученной модели (jsonl): берём только кадры, где она видит лису")
    ap.add_argument("--min-fox", type=float, default=0.25)
    ap.add_argument("--per-clip", type=int, default=6)
    ap.add_argument("--title", default="Лиса или шпиц")
    ap.add_argument("--h1", default="Лиса <em>или</em> шпиц", help="заголовок на странице (можно с <em>)")
    ap.add_argument("--help-text", default="Под каждой картинкой выбери, кто это. Жёлтые модель не опознала — их решить обязательно. "
                    "Когда в клипе всё верно, жми «Клип проверен».")
    ap.add_argument("--imgs", help="файл со списком кадров (из mine_tracks.py) — только они")
    ap.add_argument("--ai", help="json {рамка: класс} — оценка Claude, показывается после ответа человека")
    ap.add_argument("--boxes", help="json-список id рамок — показать только их (спорные)")
    ap.add_argument("--no-defaults", action="store_true", help="все рамки не решены (без подсказки «dog» от модели)")
    ap.add_argument("-o", "--out", default="review.html")
    args = ap.parse_args()

    ai = json.loads(Path(args.ai).read_text()) if args.ai else {}
    only = set(Path(args.imgs).read_text().split()) if args.imgs else None
    clips = {}
    src = box_frames(json.loads(Path(args.boxes).read_text())) if args.boxes else scan_frames(args) if args.scan else load_frames(args.only)
    for f in src:
        if not f["boxes"] or (only is not None and f["img"] not in only):
            continue
        clip = Path(f["clip"])
        start = clip_start(f)
        cid = f"{f['img'][:8]}_{clip.stem}"
        if cid not in clips:
            t = datetime.fromtimestamp(start)
            hhmm = t.strftime("%H%M")
            clips[cid] = {
                "id": cid, "t": start, "label": t.strftime("%d.%m %H:%M:%S"),
                "focus": any(x[:8] == f["img"][:8] and x[9:13] <= hhmm <= x[14:18] for x in args.focus),
                "boxes": [],
            }
        im = cv2.imread(str(CAND / f["img"]))
        for k, b in enumerate(f["boxes"]):
            # в id зашиты координаты рамки — так make_dataset найдёт её без исходного списка
            box_id = f"{f['img'][:-4]}#{'_'.join(map(str, b['xyxy']))}"
            clips[cid]["boxes"].append({
                "id": box_id, "src": crop(im, b["xyxy"]), "guess": b["guess"],
                "def": "?" if args.no_defaults else b["cls"], "ai": ai.get(box_id),
                "small": max(b["xyxy"][2] - b["xyxy"][0], b["xyxy"][3] - b["xyxy"][1]) < 60,
            })
    data = sorted(clips.values(), key=lambda c: (not c["focus"], c["t"]))  # сцену с лисой — наверх
    html = (TEMPLATE.read_text().replace("{{TITLE}}", args.title).replace("{{H1}}", args.h1)
            .replace("{{HELP}}", args.help_text).replace("/*DATA*/[]", json.dumps(data, separators=(",", ":"))))
    Path(args.out).write_text(html)
    print(f"{len(data)} клипов, {sum(len(c['boxes']) for c in data)} рамок → {args.out} ({len(html) / 1e6:.1f} МБ)")


if __name__ == "__main__":
    main()
