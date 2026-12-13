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

import hashlib
import html
import json
import re
import shutil
import sys
import zipfile
from datetime import date, datetime
from pathlib import Path

import segno

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "books.json"
REGISTRY = ROOT / "data" / "registry.json"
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
        "sha256": hashlib.sha256(svg_path.read_bytes()).hexdigest(),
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


def update_registry(site, books, infos):
    """Реестр напечатанных QR-кодов.

    Один раз напечатанный адрес нельзя отдать другой книге: в тираже уже
    лежит этот код. Реестр только дописывается и хранит id, адрес, название
    и SHA-256 файла QR на момент печати.
    """
    reg = {"note": "Реестр напечатанных QR. Только дописывать, не изменять.",
           "entries": []}
    if REGISTRY.is_file():
        reg = json.loads(REGISTRY.read_text(encoding="utf-8"))

    by_id = {x["id"]: x for x in reg["entries"]}
    problems, notes = [], []
    changed = False

    for b, info in zip(books, infos):
        cur = by_id.get(b["id"])
        if cur is None:
            reg["entries"].append({
                "id": b["id"],
                "url": info["url"],
                "title": b["title"],
                "registered": TODAY,
                "qr_sha256": info["sha256"],
            })
            notes.append(f"id={b['id']} зарегистрирован впервые: {info['url']}")
            changed = True
        else:
            if cur.get("url") != info["url"]:
                problems.append(
                    f"id={b['id']}: в реестре {cur.get('url')}, а сейчас {info['url']}. "
                    "Этот QR уже мог быть напечатан — адрес менять нельзя"
                )
            if cur.get("title") and cur["title"] != b["title"]:
                notes.append(
                    f"id={b['id']}: название в реестре «{cur['title']}», сейчас "
                    f"«{b['title']}» — проверьте, что это та же книга"
                )

    used = {b["id"] for b in books}
    for x in reg["entries"]:
        if x["id"] not in used:
            notes.append(
                f"id={x['id']} напечатан, но страницы больше нет — "
                f"QR в книгах ведёт в 404 ({x.get('url')})"
            )

    if changed:
        REGISTRY.write_text(
            json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return problems, notes


def make_kit():
    """Архив со всем, что нужно для восстановления сайта через 30 лет.

    Имя содержит дату и время, рядом кладётся контрольная сумма SHA-256,
    чтобы архивов было много и каждый можно было проверить на целостность.
    """
    kit_dir = ROOT / "out" / "kit"
    kit_dir.mkdir(parents=True, exist_ok=True)
    kit = kit_dir / f"yangrai-qr-{datetime.now():%Y-%m-%d_%H%M}.zip"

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

    digest = hashlib.sha256(kit.read_bytes()).hexdigest()
    (kit_dir / f"{kit.name}.sha256").write_text(
        f"{digest}  {kit.name}\n", encoding="utf-8"
    )
    (kit_dir / "latest.txt").write_text(kit.name + "\n", encoding="utf-8")
    return kit, count, digest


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
    # Никакой индексации: страницы не должны попадать в поиск. sitemap не
    # создаём вовсе — он как раз и служил приглашением для поисковиков.
    (SITE / "robots.txt").write_text(
        "User-agent: *\nDisallow: /\n",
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

    # Проверки идут ДО создания архива: сломанная сборка не должна
    # перезаписывать резервную копию и тем самым уничтожать хорошую.
    broken = check_links()
    if broken:
        print("\nБИТЫЕ ССЫЛКИ — архив не создаю:")
        for b in broken:
            print(f"  × {b}")
        return 1

    problems, notes = update_registry(site, books, infos)
    for n in notes:
        print(f"  · {n}")
    if problems:
        print("\nРЕЕСТР QR:")
        for p in problems:
            print(f"  × {p}")
        return 1

    kit, kit_files, digest = make_kit()

    print(f"сайт:  {SITE}  ({len(books)} книг, {len(list(SITE.rglob('*')))} файлов)")
    print(f"QR:    {QR_OUT}")
    print(f"архив: {kit.name}  ({kit_files} файлов)")
    print(f"sha256: {digest}")
    print()
    print(f"{'книга':<28} {'URL':<34} {'версия':>7} {'мм':>6} {'мин':>6}")
    print("-" * 86)
    for i in infos:
        print(f"{i['title'][:27]:<28} {i['url']:<34} {i['version']:>7} {i['printed_mm']:>6} {i['min_mm']:>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
