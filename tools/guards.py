"""Проверки общего реестра, одобренных версий и печатных оригиналов."""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def index(rows, name):
    if not isinstance(rows, list):
        raise ValueError(f"{name}: ожидался список")
    result = {}
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if type(key) is not int or key <= 0 or key in result:
            raise ValueError(f"{name}: требуется уникальный целый положительный id, получен {key!r}")
        result[key] = row
    return result


def entries(path):
    obj = json.loads(path.read_text(encoding="utf-8"))
    return index(obj["entries"], path.name)


def local_path(source):
    """Относительный URL со страницы книги преобразуем в путь от корня проекта."""
    url = urlsplit(source)
    if url.scheme == "https" and url.hostname and not any(c.isspace() for c in source):
        return None
    if not source.startswith(("../video/", "/video/")) or any(c in source for c in "\\:%?#"):
        raise ValueError(f"Недопустимый источник: {source}")
    parts = source.split("/")[1:]
    if len(parts) < 2 or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Недопустимый путь к файлу: {source}")
    return Path(*parts)


def check_registry(books, base, registry):
    if not books:
        raise ValueError("Нет книг для публикации")
    by_id = index(books, "books.json")
    for key, entry in registry.items():
        if key not in by_id:
            raise ValueError(f"id={key}: нельзя удалить зарегистрированную книгу")
        if entry["url"] != f"{base}/{key}":
            raise ValueError(f"id={key}: адрес напечатанного QR изменился")
        if not re.fullmatch("[0-9a-f]{64}", entry["qr_sha256"]):
            raise ValueError(f"id={key}: неверная SHA-256 в реестре")


def snapshot(root, base, book):
    key = book["id"]
    sources = {}
    for name in ("mp4", "arweave", "embed"):
        value = (book["video"].get(name) or "").strip()
        if value:
            sources[name] = value
    if not sources:
        raise ValueError(f"id={key}: нет источника видео")
    record = dict(id=key, title=book["title"], url=f"{base}/{key}", video=sources)
    for name, value in sources.items():
        rel = local_path(value)
        if rel is None:
            continue
        path = root / rel
        if name != "mp4" or path.suffix.lower() != ".mp4":
            raise ValueError(f"id={key}: для {name} требуется HTTPS или локальный MP4 в поле mp4")
        if not path.resolve().is_relative_to((root / "video").resolve()) or not path.is_file():
            raise ValueError(f"id={key}: нет файла {rel}")
        if not path.stat().st_size:
            raise ValueError(f"id={key}: пустой MP4")
        record["sha256"] = sha256(path)
    return record


def check_approved(records, approved):
    actual = index(records, "books.json")
    for key in sorted(actual.keys() | approved.keys()):
        if actual.get(key) != approved.get(key):
            raise ValueError(f"id={key}: отличается от data/approved.json. Проверьте --show-approval")


def check_svg(path, expected):
    # Историческая сумма могла быть снята до преобразования окончаний строк Git.
    raw = path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    actual = hashlib.sha256(raw).hexdigest()
    canonical = hashlib.sha256(lf).hexdigest()
    crlf = lf.replace(b"\n", b"\r\n")
    if raw not in (lf, crlf) or expected not in (canonical, hashlib.sha256(crlf).hexdigest()):
        raise ValueError(f"{path.name}: SVG не совпадает с исторической SHA-256")
    print(f"{path.name}: SHA-256 файла {actual}, LF {canonical}")
