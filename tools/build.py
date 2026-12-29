#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборка статического сайта qr.yangrai.ru и печатных QR-кодов.

  python tools/build.py                 # собрать, проверить, сохранить
  python tools/build.py --check         # входные данные и одобрения
  python tools/build.py --show-approval # вывести предлагаемый снимок, не записывать
  python tools/build.py --verify        # временная сборка и сравнение с эталоном
"""

import argparse
import os
import tempfile
import hashlib
import html
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

import segno

from guards import check_approved, check_registry, entries, index, local_path, sha256, snapshot
from release import install, make_kit

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "books.json"
REGISTRY = ROOT / "data" / "registry.json"
STYLE = ROOT / "tools" / "style.css"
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

    if not isinstance(books, list) or not books:
        raise ValueError("Список книг должен быть непустым")
    index(books, "books.json")
    for b in books:
        bid = b["id"]
        if not b.get("title", "").strip():
            errors.append(f"id={bid}: пустой title")
        url = book_url(site, b)
        if len(url) > 60:
            warnings.append(f"id={bid}: URL длиной {len(url)} — QR станет плотнее")
        if not isinstance(b.get("video"), dict):
            errors.append(f"id={bid}: нет источника видео")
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
<meta name="robots" content="noindex, nofollow">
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
    """Главная без каталога книг.

    Публичный список всех страниц не нужен: читатель попадает на свою
    страницу по QR-коду из книги. Каталог только помогал бы перебирать
    чужие книги, не давая ничего взамен.
    """
    body = f"""<h1>{e(site['title'])}</h1>
<p class="lead">Страницы с видео к нашим книгам открываются по QR-коду
в конце книги. Список книг здесь намеренно не публикуется.</p>
<p>Если код не считывается, наберите адрес, напечатанный под ним:
<code>qr.yangrai.ru/&lt;номер&gt;</code> — например <code>qr.yangrai.ru/1</code>.</p>"""
    return page(site, site["title"], "Страницы с видео к книгам.", body, site["base_url"] + "/")


def notfound_page(site):
    body = """<h1>Такой страницы нет</h1>
<p class="lead">Возможно, QR-код в книге отсканирован с ошибкой или у книги пока нет своей страницы.</p>
<p><a href="index.html">На главную →</a></p>"""
    return page(site, "Страница не найдена — " + site["title"], "Страница не найдена.", body, site["base_url"] + "/404.html")


# --------------------------------------------------------------------------
# QR
# --------------------------------------------------------------------------
def qr_dimensions(url):
    qr = segno.make(url, error=ERROR_LEVEL, boost_error=False)
    total = qr.symbol_size(border=BORDER_MODULES)[0]
    return total, max(MIN_SIDE_MM, round(total * MIN_MODULE_MM, 1)), round(total * MODULE_MM, 1)


def make_qr(site, book, directory, entry):
    url = book_url(site, book)
    qr = segno.make(url, error=ERROR_LEVEL, boost_error=False)
    modules = qr.symbol_size(border=0)[0]
    total, min_side_mm, side_mm = qr_dimensions(url)

    stem = f"b{book['id']}"
    svg_path = directory / f"{stem}.svg"
    png_path = directory / f"{stem}.png"

    if entry is None:
        if any(directory.glob(f"{stem}.*")) or any(directory.glob(f"{stem}-*")):
            raise ValueError(f"{stem}: есть файлы без записи реестра, перезапись запрещена")
        qr.save(svg_path, kind="svg", scale=MODULE_MM, border=BORDER_MODULES,
                unit="mm", dark="#000000", light="#ffffff", xmldecl=True,
                svgclass=None, lineclass=None, omitsize=False)
        scale = max(4, round(MODULE_MM / 25.4 * DPI))
        qr.save(png_path, kind="png", scale=scale, border=BORDER_MODULES, dpi=DPI)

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
        "sha256": hashlib.sha256(svg_path.read_bytes()).hexdigest(),
    }

    if entry is not None:
        return info  # для напечатанной книги используем только исходные файлы

    import make_proof
    import qr_preview
    for generator in (make_proof, qr_preview):
        if generator.render(directory, book, url, total, min_side_mm, side_mm):
            raise ValueError(f"Не удалось собрать печатные материалы {stem}")
    (directory / f"{stem}.txt").write_text(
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


def qr_sheet(directory, site, infos):
    rows = "\n".join(
        f'<tr><td><img src="{i["png"]}" width="160" height="160" alt=""></td>'
        f'<td><b>{e(i["title"])}</b><br><code>{e(i["url"])}</code><br>'
        f'{i["modules"]}×{i["modules"]} модулей · {i["printed_mm"]} мм · EC {i["ec"]}</td></tr>'
        for i in infos
    )
    (directory / "sheet.html").write_text(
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


def check_links(directory):
    """Ищет ссылки на несуществующие файлы внутри собранного сайта."""
    problems = []
    for p in sorted(directory.rglob("*.html")):
        text = p.read_text(encoding="utf-8")
        for m in re.finditer(r'(?:href|src)="([^"#?]+)"', text):
            target = m.group(1)
            if target.startswith(("http://", "https://", "mailto:", "data:", "//")):
                continue
            if target.startswith("/"):          # абсолютный путь от корня сайта
                dest = directory / target.lstrip("/")
            else:                                # относительный — от папки страницы
                dest = (p.parent / target)
            if dest.is_dir():
                dest = dest / "index.html"
            if not dest.resolve().is_relative_to(directory.resolve()) or not dest.is_file():
                problems.append(f"{p.relative_to(directory)}: {m.group(1)}")
    return problems


def write_site(directory, site, books):
    for b in books:
        book_dir = directory / str(b["id"])
        book_dir.mkdir(parents=True, exist_ok=True)
        (book_dir / "index.html").write_text(book_page(site, b), encoding="utf-8")

    (directory / "index.html").write_text(index_page(site, books), encoding="utf-8")
    (directory / "404.html").write_text(notfound_page(site), encoding="utf-8")
    # Никакой индексации: страницы не должны попадать в поиск. sitemap не
    # создаём вовсе — он как раз и служил приглашением для поисковиков.
    (directory / "robots.txt").write_text(
        "User-agent: *\nDisallow: /\n",
        encoding="utf-8",
    )

    # подстраховка для тех, кто набирает адрес руками: /b/1 → /1/
    (directory / "_redirects").write_text(
        "".join(f"/b/{b['id']}  /{b['id']}/  301\n" for b in books),
        encoding="utf-8",
    )
    # Сайт работает на любой статике без правил перезаписи: адрес /1 —
    # это папка 1/ с файлом index.html, которую любой сервер отдаёт сам.
    # Здесь только безопасные умолчания.
    (directory / ".htaccess").write_text(
        "Options -Indexes\n"
        "DirectoryIndex index.html\n"
        "ErrorDocument 404 /404.html\n\n"
        "RewriteEngine On\n"
        "RewriteRule ^b/(\\d+)/?$ /$1/ [R=301,L]\n",
        encoding="utf-8",
    )
    (directory / "_headers").write_text(
        "/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: no-referrer-when-downgrade\n",
        encoding="utf-8",
    )

    # .nojekyll — чтобы GitHub Pages не гонял файлы через Jekyll
    (directory / ".nojekyll").write_text("", encoding="utf-8")

    # CNAME пишем ВСЕГДА: GitHub создаёт его сам, когда включают свой домен,
    # но сборка стирает docs/ целиком. Без этого файла домен отвалится при
    # первой же пересборке. На других хостингах файл просто лежит без дела.
    (directory / "CNAME").write_text(
        site["base_url"].replace("https://", "").replace("http://", "").strip("/") + "\n",
        encoding="utf-8",
    )

def copy_media(stage, records, books):
    """Проверяем именно те байты, которые попадут в docs/."""
    import cv2

    for record, book in zip(records, books):
        poster = (book["video"].get("poster") or "").strip()
        for kind, source in (("mp4", record["video"].get("mp4")), ("poster", poster)):
            if not source:
                continue
            rel = local_path(source)
            if rel is None:
                continue
            path = stage / "docs" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, path)
            if kind == "poster":
                continue
            if sha256(path) != record["sha256"]:
                raise ValueError(f"{rel}: видео изменилось при сборке")
            video = cv2.VideoCapture(str(path))
            try:
                if not video.read()[0]:
                    raise ValueError(f"{rel}: MP4 не декодируется")
            finally:
                video.release()


def preserve_unchanged_dates(stage):
    """Повторная сборка без правок не должна сама обновлять HTML в Git."""
    for path in [*(stage / "docs").rglob("*.html"), stage / "out/qr/sheet.html"]:
        old = ROOT / path.relative_to(stage)
        if not old.is_file():
            continue
        previous = old.read_bytes()
        prefix = "Обновлено " if path.name == "sheet.html" else "Эта страница сгенерирована "
        pattern = re.escape(prefix.encode()) + rb"\d{4}-\d{2}-\d{2}"
        updated = re.sub(pattern, (prefix + TODAY).encode(), previous, count=1)
        if updated != previous and updated == path.read_bytes():
            path.write_bytes(previous)


def prepare(stage, site, books, records, registry):
    from verify_qr import verify_book

    directory = stage / "docs"
    directory.mkdir()
    copy_media(stage, records, books)
    write_site(directory, site, books)
    broken = check_links(directory)
    if broken:
        raise ValueError("Битые ссылки: " + ", ".join(broken))

    qr_dir = stage / "out/qr"
    shutil.copytree(QR_OUT, qr_dir)
    reg_path = stage / "data/registry.json"
    reg_path.parent.mkdir()
    shutil.copyfile(REGISTRY, reg_path)
    additions = []
    infos = []
    for book in books:
        key = book["id"]
        entry = registry.get(key)
        info = make_qr(site, book, qr_dir, entry)
        infos.append(info)
        if entry is None:
            entry = dict(id=key, title=book["title"], url=info["url"],
                         registered=TODAY, qr_sha256=info["sha256"])
            additions.append(entry)
        verify_book(qr_dir, entry)
    qr_sheet(qr_dir, site, infos)
    if not os.getenv("QR_BUILD_DATE"):
        preserve_unchanged_dates(stage)
    if additions:
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        reg["entries"].extend(additions)
        reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def compare(stage):
    def manifest(root):
        return {p.relative_to(root): sha256(p) for part in ("docs", "out/qr")
                for p in (root / part).rglob("*") if p.is_file()}

    before, after = manifest(ROOT), manifest(stage)
    changed = [str(p) for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)]
    if sha256(REGISTRY) != sha256(stage / "data/registry.json"):
        changed.append("data/registry.json")
    if changed:
        raise ValueError("Сборка отличается от эталона: " + ", ".join(changed))
    print("Сайт, все печатные файлы и реестр побайтово совпадают с эталоном")


def run(args):
    global TODAY
    TODAY = date.fromisoformat(os.getenv("QR_BUILD_DATE", date.today().isoformat())).isoformat()
    site, books = load_data()
    errors, warnings = check(site, books)
    if errors:
        raise ValueError("\n".join(errors))
    registry = entries(REGISTRY)
    check_registry(books, site["base_url"], registry)
    for path in QR_OUT.glob("b*.svg"):
        if path.stem[1:].isdigit() and int(path.stem[1:]) not in registry:
            raise ValueError(f"{path.name}: отсутствует запись в реестре")
    records = [snapshot(ROOT, site["base_url"], book) for book in books]
    if args.show_approval:
        print(json.dumps({"entries": records}, ensure_ascii=False, indent=2))
        return
    check_approved(records, entries(ROOT / "data/approved.json"))
    for warning in warnings:
        print(f"  ! {warning}")
    if args.check:
        print("Данные, реестр, пути и контрольные суммы видео проверены")
        return

    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".qr-stage-") as tmp:
        stage = Path(tmp)
        prepare(stage, site, books, records, registry)
        if args.verify:
            compare(stage)
            return
        kit = make_kit(ROOT, stage)
        install(ROOT, stage)
        print(f"Сайт и QR проверены. Архив: {kit.name}")


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for flag in ("--check", "--verify", "--show-approval"):
        modes.add_argument(flag, action="store_true")
    parser.add_argument("--github", action="store_true", help=argparse.SUPPRESS)
    try:
        run(parser.parse_args(argv))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as err:
        print(f"Ошибка сборки: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
