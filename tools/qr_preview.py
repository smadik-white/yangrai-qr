#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Предпросмотр печатного блока: QR + текстовая ссылка под ним.

  python tools/qr_preview.py 1

Нужен, чтобы показать автору/дизайнеру, как это будет выглядеть в книге.
Это НЕ файл для печати — для печати отдавать out/qr/b<id>.svg.
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
QR_DIR = ROOT / "out" / "qr"
DATA = ROOT / "data" / "books.json"

DPI = 300
CAPTION_MM = 3.2
GAP_MM = 3.0
PAD_MM = 6.0


def mm(v):
    return int(round(v / 25.4 * DPI))


def find_font(size, bold=False):
    names = (
        ["arialbd.ttf", "segoeuib.ttf", "calibrib.ttf"] if bold
        else ["arial.ttf", "segoeui.ttf", "calibri.ttf"]
    )
    for n in names:
        p = Path("C:/Windows/Fonts") / n
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    linux_font = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(linux_font, size)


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
    caption = url.replace("https://", "")

    qr_png = directory / f"b{book_id}.png"
    if not qr_png.is_file():
        print(f"× нет {qr_png} — сначала python tools/build.py")
        return 1

    qr_px = mm(standard)
    qr = Image.open(qr_png).convert("L").resize((qr_px, qr_px), Image.NEAREST)

    caption_h = mm(CAPTION_MM)
    hint_h = mm(2.4)
    width = qr_px + mm(PAD_MM) * 2
    y = mm(PAD_MM) + qr_px + mm(GAP_MM)
    height = y + caption_h + mm(1.2) + hint_h + mm(PAD_MM)
    canvas = Image.new("L", (width, height), 255)
    canvas.paste(qr, (mm(PAD_MM), mm(PAD_MM)))

    draw = ImageDraw.Draw(canvas)
    font = find_font(caption_h, bold=True)
    hint_font = find_font(hint_h)
    draw.text((width // 2, y), caption, font=font, fill=0, anchor="mt")
    draw.text((width // 2, y + mm(CAPTION_MM) + mm(1.2)),
              "наведите камеру телефона", font=hint_font, fill=110, anchor="mt")

    out = directory / f"b{book_id}-preview.png"
    if out.exists():
        raise FileExistsError("Предпросмотр уже существует. Оригиналы не перезаписываются")
    canvas.save(out, dpi=(DPI, DPI))
    print(f"готово: {out}")
    print(f"  {width / DPI * 25.4:.1f} × {height / DPI * 25.4:.1f} мм при 300 dpi")
    print(f"  ссылка: {url}")
    print("  это предпросмотр, для печати — .svg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
