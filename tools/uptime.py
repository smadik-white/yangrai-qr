"""Проверка опубликованных страниц. Не меняет файлы и не отправляет уведомлений."""

import hashlib
import re
import socket
import ssl
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

from guards import POSTER_FORMATS, entries

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 25


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []
        self.posters = []
        self.heading = ""
        self.in_heading = False

    def handle_starttag(self, tag, attrs):
        if tag == "h1":
            self.in_heading = True
        if tag in ("source", "iframe"):
            self.sources.append(dict(attrs).get("src"))
        if tag == "video" and "poster" in dict(attrs):
            self.posters.append(dict(attrs)["poster"])

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_heading = False

    def handle_data(self, data):
        if self.in_heading:
            self.heading += data


def check_page(entry):
    with urlopen(entry["url"], timeout=TIMEOUT) as response:
        if response.status != 200 or response.headers.get_content_type() != "text/html":
            raise ValueError("ожидалась HTML-страница")
        page = Page()
        page.feed(response.read().decode("utf-8"))
        page.close()
        final = response.geturl()
    video = entry["video"]
    expected = [video[k] for k in ("mp4", "arweave") if k in video] or [video["embed"]]
    if page.heading != entry["title"] or page.sources != expected:
        raise ValueError("заголовок или источники отличаются от одобренной версии")
    if page.posters != ([video["poster"]] if "poster" in video else []):
        raise ValueError("путь к постеру отличается от одобренного")
    if "poster" in video:
        poster = video["poster"]
        mime = "image/" + POSTER_FORMATS[Path(poster).suffix.lower()].lower()
        with urlopen(urljoin(final, poster), timeout=TIMEOUT) as response:
            if response.status != 200 or response.headers.get_content_type() != mime:
                raise ValueError("неверный тип ответа для постера")
            if hashlib.file_digest(response, "sha256").hexdigest() != entry["poster_sha256"]:
                raise ValueError("SHA-256 опубликованного постера не совпадает с одобренной")
    if "sha256" in entry:
        with urlopen(urljoin(final, video["mp4"]), timeout=TIMEOUT) as response:
            if response.status != 200 or response.headers.get_content_type() != "video/mp4":
                raise ValueError("вместо видео получен другой тип ответа")
            if hashlib.file_digest(response, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError("SHA-256 опубликованного MP4 не совпадает с одобренной")


def check_root(base):
    with urlopen(base + "/", timeout=TIMEOUT) as response:
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
    try:
        with urlopen(base + "/zzz-net-takoy-adresa", timeout=TIMEOUT):
            raise ValueError("отсутствующая страница не вернула 404")
    except HTTPError as err:
        if err.code != 404:
            raise


def remaining(timestamp, threshold):
    days = int((timestamp - time.time()) // 86400)
    if days < threshold:
        raise ValueError(f"осталось {days} дн., проверьте продление")
    return f"осталось {days} дн."


def certificate(host):
    with socket.create_connection((host, 443), timeout=TIMEOUT) as sock:
        with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
            return remaining(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]), 14)


def registration(domain):
    from datetime import datetime

    with socket.create_connection(("whois.tcinet.ru", 43), timeout=TIMEOUT) as sock:
        sock.sendall((domain + "\r\n").encode("ascii"))
        with sock.makefile("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = re.fullmatch(r"paid-till:\s*(\S+)", line.strip(), re.I)
                if match:
                    return remaining(datetime.fromisoformat(match[1]).timestamp(), 90)
    raise ValueError("WHOIS не вернул paid-till")


def main():
    registry = entries(ROOT / "data/registry.json")
    approved = entries(ROOT / "data/approved.json")
    if not registry or registry.keys() != approved.keys():
        raise ValueError("Список зарегистрированных книг не совпадает с одобренным")
    base = (ROOT / "docs/CNAME").read_text(encoding="utf-8").strip()
    failed = False

    def report(label, check, argument):
        nonlocal failed
        try:
            print(f"{label} — {check(argument) or 'OK'}")
        except Exception as err:
            print(f"{label} — ошибка: {err}")
            failed = True

    report("Главная страница и 404", check_root, f"https://{base}")
    for key, entry in registry.items():
        if entry["url"] != approved[key]["url"] or urlsplit(entry["url"]).hostname != base:
            raise ValueError(f"id={key}: домен или адрес не совпадает с реестром")
        report(f"Книга {key}", check_page, approved[key])
    report("TLS", certificate, base)
    if base.endswith(".ru"):
        report("Регистрация домена", registration, ".".join(base.split(".")[-2:]))
    return int(failed)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
