#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборка статического сайта qr.yangrai.ru и печатных QR-кодов.

  python tools/build.py            # сайт в docs/ + QR в out/qr/
  python tools/build.py --github   # то же + CNAME и .nojekyll для GitHub Pages
  python tools/build.py --check    # только проверить data/books.json

Зависимости: segno (есть в комплекте Python от DSH), Pillow для PNG.

Что делает:
  1. Из data/books.json собирает по одной самодостаточной HTML-странице
     на книгу: docs/<id>/index.html  (CSS встроен, JS нет, внешних файлов нет).
  2. Собирает docs/index.html, docs/404.html, docs/robots.txt, docs/sitemap.xml.
  3. Рисует QR на каждую книгу: out/qr/b<id>.svg (вектор, мм), .png (1200 dpi),
     .txt (паспорт кода) и out/qr/sheet.html для дизайнера.

Папка называется docs/ не по смыслу, а потому что GitHub Pages в режиме
"Deploy from a branch" умеет публиковать только корень репозитория или /docs.
Документация проекта лежит в manual/.
"""

import html
import json
import re
import shutil
import sys
import zipfile
from datetime import date
from pathlib import Path

import segno

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "books.json"
STYLE = ROOT / "tools" / "style.css"
# GitHub Pages публикует только / (корень) или /docs — поэтому вывод сюда.
# Документация проекта: manual/
SITE = ROOT / "docs"
QR_OUT = ROOT / "out" / "qr"

# --- политика печати QR -----------------------------------------------------
# Модуль 0,6 мм — с запасом к типографскому минимуму 0,4–0,5 мм.
# Уровень H — 30% площади можно испортить (пятно, потёртость, блик).
MODULE_MM = 0.6
BORDER_MODULES = 4          # обязательное белое поле вокруг кода
ERROR_LEVEL = "h"
MIN_MODULE_MM = 0.5         # ниже этого печатать нельзя
MIN_SIDE_MM = 20.0          # минимальный физический размер всего кода
DPI = 1200                  # растровый дубль для тех, кто не умеет SVG

SHORTENERS = (
    "bit.ly", "goo.gl", "tinyurl.com", "clck.ru", "is.gd", "cutt.ly",
    "t.co", "vk.cc", "rebrand.ly", "shorturl.at",
)

TODAY = date.today().isoformat()


# --------------------------------------------------------------------------
# данные
# --------------------------------------------------------------------------
def load_data():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    site = data["site"]
    site["base_url"] = site["base_url"].rstrip("/")
    return site, data["books"]


def book_url(site, book):
    # Максимально коротко: каждый лишний символ в URL удлиняет код и
    # укорачивает строку, при которой QR остаётся 29×29 модулей.
    return f"{site['base_url']}/{book['id']}"


def check(site, books):
    """Проверки, которые дешевле сделать сейчас, чем чинить в тираже."""
    errors, warnings = [], []
    base = site["base_url"]

    if not base.startswith("https://"):
        errors.append(f"base_url должен начинаться с https:// (сейчас {base})")
    if not base.isascii():
        errors.append("base_url должен быть латиницей")
    if any(s in base for s in SHORTENERS):
        errors.append("QR нельзя вешать на сокращатель ссылок — они умирают")
    if base.count("/") != 2:
        warnings.append(f"в base_url есть путь ({base}) — лучше только хост")

    seen = set()
    for b in books:
        bid = b["id"]
        if bid in seen:
            errors.append(f"id={bid} встречается дважды")
        seen.add(bid)
        if not str(bid).isdigit():
            errors.append(f"id={bid} должен быть числом")
        if not b.get("title", "").strip():
            errors.append(f"id={bid}: пустой title")
        url = book_url(site, b)
        if len(url) > 60:
            warnings.append(f"id={bid}: URL длиной {len(url)} — QR станет плотнее")
        vid = b.get("video", {})
        if not (vid.get("mp4") or vid.get("arweave") or vid.get("embed")):
            warnings.append(f"id={bid}: видео ещё не указано")
        if not b.get("transcript"):
            warnings.append(f"id={bid}: нет текстовой расшифровки (страховка от смерти видео)")
    return errors, warnings


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------
def e(text):
    return html.escape(str(text), quote=True)


def video_block(vid):
    """Порядок предпочтения: свой MP4 → Arweave → внешний плеер."""
    mp4 = (vid.get("mp4") or "").strip()
    arw = (vid.get("arweave") or "").strip()
    embed = (vid.get("embed") or "").strip()
    poster = (vid.get("poster") or "").strip()

    if mp4 or arw:
        srcs = []
        if mp4:
            srcs.append(f'<source src="{e(mp4)}" type="video/mp4">')
        if arw:
            srcs.append(f'<source src="{e(arw)}" type="video/mp4">')
        poster_attr = f' poster="{e(poster)}"' if poster else ""
        direct = mp4 or arw
        return (
            f'<video controls preload="metadata" playsinline{poster_attr}>\n'
            + "  ".join(srcs)
            + "\n<p>Ваш браузер не показывает видео. "
            f'<a href="{e(direct)}">Скачайте файл</a> — он откроется в любом плеере.</p>\n'
            "</video>\n"
            f'<p class="meta">Прямая ссылка на файл: <a href="{e(direct)}">{e(direct)}</a> — '
            "можно сохранить себе.</p>"
        )

    if embed:
        return (
            f'<div class="embed"><iframe src="{e(embed)}" loading="lazy" '
            'allow="autoplay; encrypted-media; fullscreen; picture-in-picture" '
            'allowfullscreen title="Видео"></iframe></div>'
        )

    return (
        '<div class="notice">Видео к этой книге ещё готовится. Ниже — текстовая версия, '
        "она появится раньше видео.</div>"
    )


def page(site, title, description, body, canonical, up=""):
    css = STYLE.read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(canonical)}">
<meta name="robots" content="index, follow">
<style>
{css}
</style>
</head>
<body>
<!--
  Эта страница сгенерирована {TODAY} скриптом tools/build.py из data/books.json.
  Вручную не править: правки затрутся при следующей сборке.

  Страница намеренно самодостаточна: без javascript, без внешних файлов,
  без CDN и без шрифтов из интернета. Одного файла .html достаточно,
  чтобы она открылась с флешки через 30 лет.
  Чтобы поднять сайт заново, достаточно положить содержимое папки docs/
  на любой веб-сервер, отдающий статические файлы.
-->
<header class="site"><div class="wrap"><a href="{up}index.html">{e(site['title'])}</a></div></header>
<main class="wrap">
{body}
</main>
<footer class="site"><div class="wrap">
<p>{e(site['owner'])} · <a href="{e(site['base_url'] + '/')}">{e(site['base_url'].replace('https://', '').replace('http://', ''))}</a>{' · с ' + e(site['started']) if site.get('started') else ''}</p>
<p>{e(site.get('contact', ''))}</p>
</div></footer>
</body>
</html>
"""


def book_page(site, book):
    vid = book.get("video", {})
    url = book_url(site, book)

    mirrors = [m for m in book.get("mirrors", []) if (m.get("url") or "").strip()]
    mirrors_html = ""
    if mirrors:
        items = "\n".join(
            f'<li><a href="{e(m["url"])}">{e(m["label"])}</a></li>' for m in mirrors
        )
        mirrors_html = (
            "<h2>Зеркала</h2>\n<p>Если основной плеер не работает, видео лежит ещё здесь:</p>\n"
            f'<ul class="links">\n{items}\n</ul>'
        )

    transcript = ""
    if book.get("transcript"):
        paras = "\n".join(f"<p>{e(p)}</p>" for p in book["transcript"] if p.strip())
        transcript = (
            "<h2>Текст видео</h2>\n<div class=\"transcript\">\n"
            f"{paras}\n</div>"
        )

    meta_bits = [f"книга №{book['id']}"]
    if book.get("year"):
        meta_bits.append(str(book["year"]))
    if book.get("subtitle"):
        meta_bits.append(book["subtitle"])

    body = f"""<h1>{e(book['title'])}</h1>
<p class="meta">{e(' · '.join(meta_bits))}</p>
{f'<p class="lead">{e(book["description"])}</p>' if book.get('description') else ''}
{video_block(vid)}
{transcript}
{mirrors_html}
<p class="meta">Ссылка на эту страницу: <a href="{e(url)}">{e(url)}</a></p>"""

    return page(
        site,
        f"{book['title']} — {site['title']}",
        book.get("description") or f"Видео к книге «{book['title']}»",
        body,
        url + "/",
        up="../",
    )


def index_page(site, books):
    items = "\n".join(
        f'<li><a href="{b["id"]}/">{e(b["title"])}</a>'
        + (f' — <span class="meta">{e(b["year"])}</span>' if b.get("year") else "")
        + "</li>"
        for b in sorted(books, key=lambda x: x["id"])
    )
    body = f"""<h1>{e(site['title'])}</h1>
<p class="lead">Страницы с видео к нашим книгам. Наведите камеру телефона на QR-код
в конце книги — или выберите книгу в списке.</p>
<h2>Книги</h2>
<ol class="books">
{items}
</ol>"""
    return page(site, site["title"], "Видео к книгам: страницы по QR-коду из книги.", body, site["base_url"] + "/")


def notfound_page(site):
    body = """<h1>Такой страницы нет</h1>
<p class="lead">Возможно, QR-код в книге отсканирован с ошибкой или у книги пока нет своей страницы.</p>
<p><a href="index.html">Все книги со страницами видео →</a></p>"""
    return page(site, "Страница не найдена — " + site["title"], "Страница не найдена.", body, site["base_url"] + "/404.html")


# --------------------------------------------------------------------------
# QR
# --------------------------------------------------------------------------
def make_qr(site, book):
    url = book_url(site, book)
    qr = segno.make(url, error=ERROR_LEVEL, boost_error=False)
    modules = qr.symbol_size(border=0)[0]
    side_mm = round((modules + 2 * BORDER_MODULES) * MODULE_MM, 1)
    min_side_mm = max(MIN_SIDE_MM, round(modules * MIN_MODULE_MM, 1))

    QR_OUT.mkdir(parents=True, exist_ok=True)
    stem = f"b{book['id']}"
    svg_path = QR_OUT / f"{stem}.svg"
    png_path = QR_OUT / f"{stem}.png"

    qr.save(svg_path, kind="svg", scale=MODULE_MM, border=BORDER_MODULES,
            unit="mm", dark="#000000", light="#ffffff", xmldecl=True,
            svgclass=None, lineclass=None, omitsize=False)
    qr.save(png_path, kind="png", scale=max(4, round(MODULE_MM / 25.4 * DPI)),
            border=BORDER_MODULES, dpi=DPI)

    info = {
        "book_id": book["id"],
        "title": book["title"],
        "url": url,
        "version": qr.version,
        "modules": modules,
        "ec": ERROR_LEVEL.upper(),
        "module_mm": MODULE_MM,
        "printed_mm": side_mm,
        "min_mm": min_side_mm,
        "svg": svg_path.name,
        "png": png_path.name,
    }

    (QR_OUT / f"{stem}.txt").write_text(
        f"""QR-код для печати
=================
Книга:   {book['title']} (id {book['id']})
URL:     {url}
Версия:  {qr.version} ({modules}×{modules} модулей)
Коррекция ошибок: {ERROR_LEVEL.upper()} — по стандарту до 30% кодовых слов,
                  на практике уверенно переносит пятно, царапину, выцветание.

Размер в макете: {side_mm} × {side_mm} мм вместе с белым полем 4 модуля.
Меньше {min_side_mm} мм печатать нельзя.

Требования к вёрстке:
  - модуль {MODULE_MM} мм, файл {svg_path.name} уже в миллиметрах — вставлять 1:1;
  - белое поле вокруг кода не обрезать и не закрывать плашкой;
  - только чёрное на белом, без ламинации, фольги и глянца;
  - не ставить на сгиб страницы и не у самого корешка;
  - рядом печатать ссылку текстом: {url.replace('https://', '')}

Проверка перед тиражом: распечатать на той же бумаге и том же принтере,
отсканировать тремя разными телефонами при слабом свете, затем —
ксерокопию распечатки (имитация износа).
""",
        encoding="utf-8",
    )
    return info


def qr_sheet(site, infos):
    rows = "\n".join(
        f'<tr><td><img src="{i["png"]}" width="160" height="160" alt=""></td>'
        f'<td><b>{e(i["title"])}</b><br><code>{e(i["url"])}</code><br>'
        f'{i["modules"]}×{i["modules"]} модулей · {i["printed_mm"]} мм · EC {i["ec"]}</td></tr>'
        for i in infos
    )
    (QR_OUT / "sheet.html").write_text(
        f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>QR для печати — {e(site['title'])}</title>
<style>
body{{font:16px/1.5 sans-serif;margin:2rem;background:#fff;color:#000}}
table{{border-collapse:collapse}}td{{padding:.75rem 1.5rem .75rem 0;
border-bottom:1px solid #ddd;vertical-align:middle}}
code{{background:#f2f2f2;padding:.1em .3em}}img{{image-rendering:pixelated}}
</style></head><body>
<h1>QR-коды для печати</h1>
<p>Обновлено {TODAY}. Готовые файлы — рядом с этой страницей:
<code>b&lt;id&gt;.svg</code> (вставлять в макет 1:1, размеры в мм)
и <code>b&lt;id&gt;.png</code> (1200 dpi, запасной вариант).</p>
<table>{rows}</table>
</body></html>
""",
        encoding="utf-8",
    )


def check_links():
    """Ищет ссылки на несуществующие файлы внутри собранного сайта."""
    problems = []
    for p in sorted(SITE.rglob("*.html")):
        text = p.read_text(encoding="utf-8")
        for m in re.finditer(r'(?:href|src)="([^"#?]+)"', text):
            target = m.group(1)
            if target.startswith(("http://", "https://", "mailto:", "data:", "//")):
                continue
            if target.startswith("/"):          # абсолютный путь от корня сайта
                dest = SITE / target.lstrip("/")
            else:                                # относительный — от папки страницы
                dest = (p.parent / target)
            if dest.is_dir():
                dest = dest / "index.html"
            if not dest.is_file():
                problems.append(f"{p.relative_to(SITE)}: {m.group(1)}")
    return problems


def make_kit():
    """Один архив со всем, что нужно для восстановления сайта через 30 лет."""
    kit = ROOT / "out" / "yangrai-qr-kit.zip"
    kit.parent.mkdir(parents=True, exist_ok=True)
    parts = [SITE, QR_OUT, ROOT / "data", ROOT / "tools", ROOT / "manual", ROOT / "video"]
    single = [ROOT / "README.md"]
    count = 0
    with zipfile.ZipFile(kit, "w", zipfile.ZIP_DEFLATED) as z:
        for part in parts:
            if not part.exists():
                continue
            for p in sorted(part.rglob("*")):
                if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
                    continue
                z.write(p, p.relative_to(ROOT).as_posix())
                count += 1
        for p in single:
            if p.is_file():
                z.write(p, p.relative_to(ROOT).as_posix())
                count += 1
    return kit, count


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv):
    try:  # чтобы кириллица не превращалась в кракозябры в консоли Windows
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    site, books = load_data()
    errors, warnings = check(site, books)

    for w in warnings:
        print(f"  ! {w}")
    if errors:
        print("\nОШИБКИ:")
        for err in errors:
            print(f"  × {err}")
        return 1
    if "--check" in argv:
        print("\nпроверка пройдена" if not warnings else "\nпроверка пройдена, есть предупреждения")
        return 0

    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)

    # видео лежит в video/ (исходники), сборка копирует его в docs/video/,
    # чтобы папку docs/ можно было целиком удалять и пересобирать
    if (ROOT / "video").is_dir():
        shutil.copytree(ROOT / "video", SITE / "video", dirs_exist_ok=True)

    for b in books:
        book_dir = SITE / str(b["id"])
        book_dir.mkdir(parents=True, exist_ok=True)
        (book_dir / "index.html").write_text(book_page(site, b), encoding="utf-8")

    (SITE / "index.html").write_text(index_page(site, books), encoding="utf-8")
    (SITE / "404.html").write_text(notfound_page(site), encoding="utf-8")
    (SITE / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {site['base_url']}/sitemap.xml\n",
        encoding="utf-8",
    )
    urls = "\n".join(
        f"  <url><loc>{e(book_url(site, b))}</loc></url>" for b in books
    )
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{e(site['base_url'])}/</loc></url>\n{urls}\n</urlset>\n",
        encoding="utf-8",
    )

    # подстраховка для тех, кто набирает адрес руками: /b/1 → /1/
    (SITE / "_redirects").write_text(
        "".join(f"/b/{b['id']}  /{b['id']}/  301\n" for b in books),
        encoding="utf-8",
    )
    # Сайт работает на любой статике без правил перезаписи: адрес /1 —
    # это папка 1/ с файлом index.html, которую любой сервер отдаёт сам.
    # Здесь только безопасные умолчания.
    (SITE / ".htaccess").write_text(
        "Options -Indexes\n"
        "DirectoryIndex index.html\n"
        "ErrorDocument 404 /404.html\n\n"
        "RewriteEngine On\n"
        "RewriteRule ^b/(\\d+)/?$ /$1/ [R=301,L]\n",
        encoding="utf-8",
    )
    (SITE / "_headers").write_text(
        "/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: no-referrer-when-downgrade\n",
        encoding="utf-8",
    )

    # .nojekyll — чтобы GitHub Pages не гонял файлы через Jekyll
    (SITE / ".nojekyll").write_text("", encoding="utf-8")

    # CNAME пишем ВСЕГДА: GitHub создаёт его сам, когда включают свой домен,
    # но сборка стирает docs/ целиком. Без этого файла домен отвалится при
    # первой же пересборке. На других хостингах файл просто лежит без дела.
    (SITE / "CNAME").write_text(
        site["base_url"].replace("https://", "").replace("http://", "").strip("/") + "\n",
        encoding="utf-8",
    )

    infos = [make_qr(site, b) for b in books]
    qr_sheet(site, infos)

    broken = check_links()
    kit, kit_files = make_kit()

    print(f"сайт: {SITE}  ({len(books)} книг, {len(list(SITE.rglob('*')))} файлов)")
    print(f"QR:   {QR_OUT}")
    print(f"архив: {kit}  ({kit_files} файлов)")
    print()
    print(f"{'книга':<28} {'URL':<34} {'версия':>7} {'мм':>6} {'мин':>6}")
    print("-" * 86)
    for i in infos:
        print(f"{i['title'][:27]:<28} {i['url']:<34} {i['version']:>7} {i['printed_mm']:>6} {i['min_mm']:>6}")

    if broken:
        print("\nБИТЫЕ ССЫЛКИ:")
        for b in broken:
            print(f"  × {b}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
