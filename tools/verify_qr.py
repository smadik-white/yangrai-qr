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

Требует opencv-python-headless (ставится в окружение DSH отдельно).
"""

import json
import sys
from pathlib import Path

import cv2
import numpy as np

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


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    data = json.loads(DATA.read_text(encoding="utf-8"))
    base = data["site"]["base_url"].rstrip("/")
    hard_fail = 0

    for book in data["books"]:
        expected = f"{base}/{book['id']}"
        png = QR_DIR / f"b{book['id']}.png"
        img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
        if img is None:
            print(f"× {png} не читается как картинка")
            hard_fail += 1
            continue

        print(f"\nКнига {book['id']}: {book['title']}")
        print(f"ожидаем: {expected}")
        print("-" * 74)

        for v in test_variants(img):
            if not v["ok"]:
                status = "не читается"
                if v["hard"]:
                    hard_fail += 1
                    status += "  ← ПРОБЛЕМА"
            elif v["decoded"] != expected:
                status = f"ЧУЖОЙ URL: {v['decoded']}  ← ПРОБЛЕМА"
                hard_fail += 1
            else:
                status = "OK"
            mark = "обязательно" if v["hard"] else "справочно  "
            print(f"  [{mark}] {v['name']:<28} {status}")

        print("-" * 74)
        print("  ИТОГ: " + ("код верный и читается" if not hard_fail else "!!! ЕСТЬ ПРОБЛЕМЫ !!!"))

    print()
    if hard_fail:
        print(f"обязательных проверок провалено: {hard_fail} — в печать не отправлять")
        return 1
    print("все обязательные проверки пройдены — код можно печатать")
    return 0


if __name__ == "__main__":
    sys.exit(main())
