#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Контрольный лист A4: QR-код в трёх размерах для проверки перед тиражом.

  python tools/make_proof.py 1

Печатается на обычном домашнем принтере. Задача — убедиться, что код
читается на реальной бумаге реальным телефоном, а не только на экране.
Создаёт out/qr/b<id>-proof.pdf (для печати) и .png (посмотреть).
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
QR_DIR = ROOT / "out" / "qr"
DATA = ROOT / "data" / "books.json"

DPI = 300
PAGE_W, PAGE_H = 210, 297
M = 18                          # поле страницы, мм


def mm(v):
    return int(round(v / 25.4 * DPI))


def font(size_mm, bold=False):
    names = (["arialbd.ttf", "segoeuib.ttf"] if bold
             else ["arial.ttf", "segoeui.ttf"])
    for n in names:
        p = Path("C:/Windows/Fonts") / n
        if p.is_file():
            return ImageFont.truetype(str(p), mm(size_mm))
    linux_font = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(linux_font, mm(size_mm))


def crisp(img, px):
    """Уменьшает чёрно-белый код без серой каймы."""
    return img.resize((px, px), Image.LANCZOS).point(lambda v: 255 if v > 128 else 0).convert("L")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    book_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    data = json.loads(DATA.read_text(encoding="utf-8"))
    site = data["site"]
    book = next(b for b in data["books"] if b["id"] == book_id)
    url = f"{site['base_url'].rstrip('/')}/{book_id}"
    from build import qr_dimensions
    return render(QR_DIR, book, url, *qr_dimensions(url))


def render(directory, book, url, modules, minimum, standard):
    book_id = book["id"]
    sizes = [minimum, standard, max(25.0, round(standard + 2.8, 1))]
    short = url.replace("https://", "")

    src = Image.open(directory / f"b{book_id}.png").convert("L")
    page = Image.new("L", (mm(PAGE_W), mm(PAGE_H)), 255)
    d = ImageDraw.Draw(page)

    def text(x_mm, y_mm, s, size, bold=False, fill=0, anchor="la"):
        d.text((mm(x_mm), mm(y_mm)), s, font=font(size, bold), fill=fill, anchor=anchor)

    # --- шапка -------------------------------------------------------------
    text(M, M, "Контрольный лист QR-кода", 7.5, True)
    text(M, M + 10, f"«{book['title']}»" + (f", {book['year']}" if book.get("year") else ""),
         4.4)
    text(M, M + 16, url, 4.2, fill=90)
    text(M, M + 24, "Распечатайте этот лист на той же бумаге и том же принтере, что и тираж.",
         3.6, fill=60)

    # --- три размера в одинаковых рамках -----------------------------------
    box_top, box_h = M + 32, 58
    cell = (PAGE_W - 2 * M) / len(sizes)
    qr_baseline = box_top + 44          # низ кода у всех на одной линии

    for i, size in enumerate(sizes):
        left = M + cell * i
        d.rectangle([mm(left + 2), mm(box_top), mm(left + cell - 2), mm(box_top + box_h)],
                    outline=205)

        cx = left + cell / 2
        text(cx, box_top + 4, f"{size:g} мм".replace(".", ","), 4.6, True, anchor="ms")

        px = mm(size)
        x0 = mm(cx) - px // 2
        page.paste(crisp(src, px), (x0, mm(qr_baseline - size)))

        module = size / modules
        note = "штатный" if size == standard else ("минимум" if size < standard else "крупный")
        text(cx, qr_baseline + 3, f"модуль {module:.2f} мм · {note}".replace(".", ","),
             3.2, fill=80, anchor="mt")
        text(cx, qr_baseline + 8, short, 3.4, True, anchor="mt")

    # --- как это выглядит в книге ------------------------------------------
    y = box_top + box_h + 12
    text(M, y, "Как это должно выглядеть в книге", 4.8, True)
    y += 8

    ex_px = mm(30)
    page.paste(crisp(src, ex_px), (mm(M + 2), mm(y)))
    ex_cx = M + 2 + 15
    text(ex_cx, y + 32, short, 4.4, True, anchor="mt")
    text(ex_cx, y + 38, "наведите камеру телефона", 3.4, fill=110, anchor="mt")

    right = M + 40
    text(right, y + 1, "Под кодом обязательно печатается ссылка текстом.", 3.6, fill=40)
    text(right, y + 6, "Она спасает, когда телефон перестанет понимать QR,", 3.6, fill=40)
    text(right, y + 11, "а бумага останется.", 3.6, fill=40)
    text(right, y + 20, "Этот блок — ориентир для дизайнера,", 3.6, fill=40)
    text(right, y + 25, "в макет идёт вектор b" + str(book_id) + ".svg.", 3.6, fill=40)

    # --- что проверить -----------------------------------------------------
    y += 48
    text(M, y, "Что проверить", 4.8, True)
    y += 7
    checks = [
        "сканируется камерой iPhone",
        "сканируется камерой Android",
        "сканируется при слабом свете (вечер, лампа в стороне)",
        "ксерокопия этого листа тоже сканируется",
        "ссылка под кодом набирается руками и открывается",
        "видео на странице проигрывается на телефоне",
    ]
    for item in checks:
        d.rectangle([mm(M), mm(y), mm(M + 4), mm(y + 4)], outline=0, width=mm(0.25))
        text(M + 7, y + 2, item, 3.6, fill=30, anchor="lm")
        y += 6.5

    # --- если не читается --------------------------------------------------
    y += 5
    text(M, y, "Если код не читается", 4.8, True)
    y += 7
    advice = [
        ("увеличьте размер", " — чем крупнее модуль, тем легче считывать"),
        ("уберите блик", " — ламинация, фольга и мелованная бумага мешают сильнее всего"),
        ("проверьте белое поле", " — 4 модуля по периметру; обрезали — код «слепнет»"),
        ("не тонируйте", " — серый, бежевый и цветной код теряют контраст"),
    ]
    for head, tail in advice:
        text(M + 2, y, "•", 3.6, fill=0)
        text(M + 6, y, head, 3.6, True, fill=20, anchor="la")
        w = d.textlength(head, font=font(3.6, True))
        d.text((mm(M + 6) + w, mm(y)), tail, font=font(3.6), fill=70, anchor="la")
        y += 6

    # --- подвал ------------------------------------------------------------
    fy = PAGE_H - M - 20
    d.line([mm(M), mm(fy), mm(PAGE_W - M), mm(fy)], fill=200, width=mm(0.2))
    fy += 4
    for line in [
        f"Файл для вёрстки: out/qr/b{book_id}.svg — вставлять 1:1, размеры в миллиметрах.",
        f"Меньше {minimum:g} × {minimum:g} мм печатать нельзя. Не ставить на сгиб и близко к корешку.",
        "Только чёрное на белом, матовая бумага, без ламинации и фольги.",
        f"Сгенерировано tools/make_proof.py · {book['title']} · {url}",
    ]:
        text(M, fy, line, 3.2, fill=90)
        fy += 5

    out_pdf = directory / f"b{book_id}-proof.pdf"
    out_png = directory / f"b{book_id}-proof.png"
    if out_pdf.exists() or out_png.exists():
        raise FileExistsError("Контрольный лист уже существует. Оригиналы не перезаписываются")
    page.convert("RGB").save(out_pdf, "PDF", resolution=DPI)
    page.convert("RGB").save(out_png, dpi=(DPI, DPI))

    print(f"готово: {out_pdf.name} и {out_png.name}")
    print(f"  A4, {DPI} dpi, размеры кода: " + ", ".join(f"{s:g} мм" for s in sizes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
