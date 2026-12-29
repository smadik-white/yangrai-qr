#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Проверка QR-кодов из out/qr/ на читаемость.

  python tools/verify_qr.py

Декодирует каждый код и сравнивает с URL из data/books.json, затем
имитирует то, что происходит с напечатанным кодом в реальной жизни:
уменьшение, смаз, поворот, сжатие JPEG, пятно, потёртость.

Проверки делятся на два вида:
  [обязательно] — при провале тираж печатать нельзя (код не тот/не читается);
  [справочно]   — экстремальные повреждения, интересны как запас прочности.

Зависимости перечислены в requirements.txt. Проверяются SVG, PDF и PNG.
"""

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from guards import check_registry, check_svg, entries

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "books.json"
QR_DIR = ROOT / "out" / "qr"

# уменьшение — имитация мелкой печати и слабой камеры
FRACTIONS = [(0.60, True), (0.40, True), (0.30, True),
             (0.20, False), (0.15, False), (0.10, False)]


def decode(img):
    det = cv2.QRCodeDetector()
    data, _, _ = det.detectAndDecode(img)
    return data or ""


def test_variants(img):
    """Список словарей: name, ok, decoded, hard."""
    out = []
    h, w = img.shape[:2]

    def add(name, image, hard):
        decoded = decode(image)
        out.append({"name": name, "ok": bool(decoded), "decoded": decoded, "hard": hard})

    add("оригинал", img, True)

    for f, hard in FRACTIONS:
        small = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA)
        add(f"уменьшение до {int(f*100)}% ({int(w*f)} px)", small, hard)

    # смаз (плохая печать, дешёвый принтер, дрожание рук)
    add("лёгкий смаз", cv2.GaussianBlur(img, (0, 0), sigmaX=w / 220), True)

    # поворот — телефон под углом
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 12, 1.0)
    add("поворот 12°", cv2.warpAffine(img, m, (w, h), borderValue=255), True)

    # jpeg-артефакты — фото с телефона
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 40])
    add("фото в JPEG q40", cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE), True)

    # пятно в области данных (не на маркерах поиска — это выдержит любой код)
    spotted = img.copy()
    s = int(w * 0.22)
    y, x = h // 2 - s // 2, w // 2 - s // 2
    spotted[y:y + s, x:x + s] = 255
    add("пятно 5% в центре", spotted, True)

    # царапина через код
    scratched = img.copy()
    cv2.line(scratched, (int(w * 0.1), int(h * 0.55)),
             (int(w * 0.9), int(h * 0.45)), 255, max(1, w // 120))
    add("царапина", scratched, True)

    # потёртость: 8% пикселей выцвели добела (жёстче любого реального износа)
    rng = np.random.default_rng(42)
    worn = img.copy()
    worn[rng.random(worn.shape[:2]) < 0.08] = 255
    add("выцвело 8% пикселей", worn, False)

    return out


def rendered(path, dpi):
    with pymupdf.open(path) as doc:
        if len(doc) != 1:
            raise ValueError(f"{path.name}: ожидается одна страница")
        pix = doc[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        return np.frombuffer(pix.samples, np.uint8).reshape((pix.height, pix.width))


def verify_book(directory, entry):
    expected = entry["url"]
    stem = directory / f"b{entry['id']}"
    svg = stem.with_suffix(".svg")
    check_svg(svg, entry["qr_sha256"])
    if decode(rendered(svg, 1100)) != expected:
        raise ValueError(f"{svg.name}: QR не читается или ведёт на другой URL")
    pdf = directory / f"{stem.name}-proof.pdf"
    sheet = rendered(pdf, 300)
    # Каждый из трёх размеров и образец под ними должны считываться.
    # Читаем каждую область отдельно, чтобы один код не маскировал другой.
    h, w = sheet.shape
    for i in range(3):
        part = sheet[round(h * 50/297):round(h * 98/297), i*w//3:(i+1)*w//3]
        if decode(part) != expected:
            raise ValueError(f"{pdf.name}: не читается образец №{i+1}")
    if decode(sheet[round(h * 108/297):, :w//2]) != expected:
        raise ValueError(f"{pdf.name}: неверный образец для дизайнера")
    png = stem.with_suffix(".png")
    img = cv2.imdecode(np.frombuffer(png.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"{png.name}: повреждён PNG")
    failures = []
    for v in test_variants(img):
        if (v["hard"] or v["ok"]) and v["decoded"] != expected:
            failures.append(v["name"])
        elif not v["ok"]:
            print(f"  Справочно: {v['name']} — не читается")
    if failures:
        raise ValueError(f"{png.name}: не прошли проверки: {', '.join(failures)}")
    print(f"{stem.name}: SVG, PDF (4 образца), PNG — OK, {expected}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        data = json.loads(DATA.read_text(encoding="utf-8"))
        reg = entries(ROOT / "data/registry.json")
        check_registry(data["books"], data["site"]["base_url"].rstrip("/"), reg)
        for book in data["books"]:
            if book["id"] not in reg:
                raise ValueError(f"id={book['id']}: нет в реестре")
            verify_book(QR_DIR, reg[book["id"]])
    except (OSError, ValueError, KeyError, TypeError, cv2.error, RuntimeError) as err:
        print(f"Ошибка проверки QR: {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
