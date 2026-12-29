"""Все записи и намеренно сломанные входные данные остаются во временной копии."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build
import release
import uptime
from guards import check_svg, sha256, snapshot


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def hashes(folder):
    return {f.relative_to(folder): sha256(f) for f in folder.rglob("*") if f.is_file()}


class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.qr = self.root / "out/qr"
        self.qr.mkdir(parents=True)
        for src in (ROOT / "out/qr").glob("b1*"):
            if src.name.startswith(("b1.", "b1-")):
                shutil.copyfile(src, self.qr / src.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.reg = self.data / "registry.json"
        registry = json.loads((ROOT / "data/registry.json").read_text(encoding="utf-8"))
        entry = next(r for r in registry["entries"] if r["id"] == 1)
        write_json(self.reg, {"entries": [entry]})
        self.base = entry["url"].rsplit("/", 1)[0]
        self.site = dict(base_url=self.base, title="Тест", owner="Тест")
        self.book = dict(id=1, title="Книга", video={"mp4": "../video/test.mp4"})
        self.books = [self.book]
        self.video = self.root / "video/test.mp4"
        self.video.parent.mkdir()
        writer = cv2.VideoWriter(str(self.video), cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 64))
        self.assertTrue(writer.isOpened())
        writer.write(np.zeros((64, 64, 3), dtype=np.uint8))
        writer.release()
        self.approve()
        (self.root / "docs").mkdir()
        (self.root / "docs/index.html").write_bytes(b"old")
        self.enterContext(patch.multiple(build, ROOT=self.root, QR_OUT=self.qr, REGISTRY=self.reg,
                                         DATA=self.data / "books.json"))
        self.enterContext(patch.dict(os.environ, QR_BUILD_DATE="2026-12-13"))

    def approve(self):
        rows = [snapshot(self.root, self.base, book) for book in self.books]
        write_json(self.data / "approved.json", {"entries": rows})

    def run_build(self, *flags, error=None):
        write_json(build.DATA, dict(site=self.site, books=self.books))
        before = hashes(self.root)
        log = io.StringIO()
        with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log):
            with patch.object(sys.stdout, "reconfigure", create=True):
                result = build.main(flags)
        if error is not None:
            self.assertEqual(result, 1, log.getvalue())
            self.assertIn(error, log.getvalue())
            self.assertEqual(before, hashes(self.root))
        else:
            self.assertEqual(result, 0, log.getvalue())
            if flags:
                self.assertEqual(before, hashes(self.root))
        return log.getvalue()

    def test_id_and_empty_list(self):
        for bad in (1, "1", True, None, 1.0, 0, -1):
            with self.subTest(bad=bad):
                self.books = [self.book, dict(self.book, id=bad)]
                self.run_build(error="уникальный")
        self.books = []
        self.run_build(error="непустым")

    def test_registered_book_cannot_disappear(self):
        self.books = [dict(self.book, id=2)]
        self.run_build(error="нельзя удалить")
        write_json(self.reg, {"entries": []})
        self.run_build(error="отсутствует запись")

    def test_domain_change_with_new_id_never_updates_registry(self):
        self.books.append(dict(self.book, id=2))
        self.site["base_url"] = "https://example.org"
        self.run_build(error="адрес напечатанного QR изменился")

    def test_video_required_and_valid(self):
        for source, problem in (("", "нет источника"), ("   ", "нет источника"),
                                ("../video/missing.mp4", "нет файла"),
                                ("../video/../video/test.mp4", "Недопустимый")):
            self.book["video"]["mp4"] = source
            self.run_build(error=problem)
        self.book["video"]["mp4"] = "../video/test.mp4"
        self.video.write_bytes(b"")
        self.run_build(error="пустой MP4")
        self.video.write_bytes(b"not an mp4")
        self.approve()
        self.run_build(error="не декодируется")

    def test_video_with_damaged_second_half(self):
        # Сохраняем таблицу кадров и начало потока, портим только хвост mdat.
        writer = cv2.VideoWriter(str(self.video), cv2.VideoWriter_fourcc(*"mp4v"), 12, (128, 128))
        self.assertTrue(writer.isOpened())
        for i in range(24):
            writer.write(np.full((128, 128, 3), i * 10, dtype=np.uint8))
        writer.release()
        self.approve()
        self.run_build("--check")
        data = self.video.read_bytes()
        start = data.index(b"mdat") + 4
        end = data.index(b"moov") - 4
        middle = (start + end) // 2
        self.video.write_bytes(data[:middle] + bytes(end - middle) + data[end:])
        # Даже при совпадении SHA с одобренным файлом ролик должен читаться целиком.
        self.approve()
        for flags in ((), ("--check",), ("--show-approval",)):
            with self.subTest(flags=flags):
                self.run_build(*flags, error="из 24 кадров")

    def test_poster_requires_explicit_approval(self):
        poster = self.video.with_name("cover.png")
        Image.new("RGB", (18, 12), "red").save(poster)
        self.book["video"]["poster"] = "../video/cover.png"
        self.run_build(error="approved.json")
        candidate = json.loads(self.run_build("--show-approval"))["entries"][0]
        self.assertEqual(candidate["video"]["poster"], "../video/cover.png")
        self.assertEqual(candidate["poster_sha256"], sha256(poster))
        self.approve()
        self.run_build()
        self.assertEqual(sha256(self.root / "docs/video/cover.png"), sha256(poster))
        self.assertIn('poster="../video/cover.png"',
                      (self.root / "docs/1/index.html").read_text(encoding="utf-8"))
        poster.rename(self.video.with_name("other.png"))
        self.book["video"]["poster"] = "../video/other.png"
        self.run_build(error="approved.json")
        self.book["video"]["poster"] = "../video/cover.png"
        Image.new("RGB", (18, 12), "blue").save(poster)
        self.run_build(error="approved.json")
        self.book["video"]["poster"] = ""
        self.run_build(error="approved.json")

    def test_poster_path_and_image_bytes(self):
        for path in ("../video/../video/test.jpg", "../video/missing.png", "../video/test.mp4",
                     "https://example.org/cover.png"):
            self.book["video"]["poster"] = path
            with self.subTest(path=path):
                self.run_build("--show-approval", error="Ошибка сборки")
        self.book["video"]["poster"] = "../video/cover.jpg"
        path = self.video.with_name("cover.jpg")
        Image.new("RGB", (20, 12), "red").save(path, format="JPEG")
        self.approve()
        self.run_build("--check")
        for invalid in (b"", b"not an image", path.read_bytes()[:-10]):
            path.write_bytes(invalid)
            self.run_build("--show-approval", error="постер")
        Image.new("RGB", (20, 12), "red").save(path, format="PNG")
        self.run_build("--show-approval", error="постер")

    def test_poster_changed_while_copying(self):
        path = self.video.with_name("cover.webp")
        Image.new("RGB", (16, 16), "red").save(path)
        self.book["video"]["poster"] = "../video/cover.webp"
        self.approve()
        self.run_build("--check")
        original = shutil.copyfile

        def copy(src, dst):
            if src == path:
                Image.new("RGB", (16, 16), "blue").save(dst)
                return dst
            return original(src, dst)

        with patch.object(shutil, "copyfile", side_effect=copy):
            self.run_build(error="файл изменился")

    def test_no_implicit_approval(self):
        self.run_build("--check")
        self.book["title"] += "!"
        self.run_build(error="approved.json")
        self.assertEqual(json.loads(self.run_build("--show-approval"))["entries"][0]["title"], "Книга!")
        self.approve()
        self.run_build("--check")
        with self.video.open("ab") as f:
            f.write(b"changed")
        self.run_build(error="approved.json")
        self.approve()
        self.video.rename(self.video.with_name("new.mp4"))
        self.book["video"]["mp4"] = "../video/new.mp4"
        self.run_build(error="approved.json")

    def test_svg_eol_and_tampering(self):
        svg = self.qr / "b1.svg"
        expected = json.loads(self.reg.read_text())["entries"][0]["qr_sha256"]
        for eol in (b"\n", b"\r\n"):
            svg.write_bytes(svg.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", eol))
            before = sha256(svg)
            with contextlib.redirect_stdout(io.StringIO()):
                check_svg(svg, expected)
            self.assertEqual(sha256(svg), before)
        svg.write_bytes(svg.read_bytes() + b" ")
        self.run_build(error="исторической SHA-256")

    def test_archive_failure_leaves_previous_files(self):
        with patch.object(build, "make_kit", side_effect=OSError("disk full")):
            self.run_build(error="disk full")

    def test_publish_rollback(self):
        stage = self.root / "stage"
        for rel in ("docs", "out/qr", "data", "out/kit"):
            (stage / rel).mkdir(parents=True)
        (stage / "docs/index.html").write_bytes(b"new")
        (stage / "out/qr/test").write_bytes(b"new")
        (stage / "data/registry.json").write_bytes(b"new")
        replace = os.replace

        def fail(src, dst):
            if src == stage / "data/registry.json":
                raise OSError("test I/O failure")
            replace(src, dst)

        before = hashes(self.root)
        with patch.object(release.os, "replace", side_effect=fail), self.assertRaises(OSError):
            release.install(self.root, stage)
        self.assertEqual(hashes(self.root / "docs"), {Path("index.html"): before[Path("docs/index.html")]})
        self.assertEqual(sha256(self.reg), before[Path("data/registry.json")])
        self.assertEqual(sha256(self.qr / "b1.svg"), before[Path("out/qr/b1.svg")])

    def test_build_restore_and_rebuild(self):
        for name in ("tools", "manual", "tests", ".github/workflows"):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("requirements.txt", "README.md"):
            shutil.copyfile(ROOT / name, self.root / name)
        printed = hashes(self.qr)
        self.video.with_name("unlisted.mp4").write_bytes(b"private")
        self.assertEqual(build.qr_dimensions(self.base + "/100"), (41, 20.5, 24.6))
        self.books.append(dict(self.book, id=100, title="Новая книга"))
        self.approve()
        self.run_build()
        self.assertFalse((self.root / "docs/video/unlisted.mp4").exists())
        self.assertTrue((self.root / "docs/100/index.html").exists())
        self.assertTrue((self.qr / "b100-proof.pdf").is_file())
        self.assertTrue((self.qr / "b100-preview.png").is_file())
        for rel, digest in printed.items():
            self.assertEqual(sha256(self.qr / rel), digest)
        folder = self.root / "out/kit"
        kit = folder / (folder / "latest.txt").read_text().strip()
        self.assertEqual(sha256(kit), kit.with_suffix(".zip.sha256").read_text().split()[0])
        restored = self.root / "restored"
        with zipfile.ZipFile(kit) as z:
            self.assertIsNone(z.testzip())
            self.assertFalse(any(n.startswith("out/kit/") for n in z.namelist()))
            for name in ("tools/make_proof.py", "data/approved.json", "out/qr/b100-proof.pdf",
                         ".github/workflows/uptime.yml", ".github/workflows/build.yml",
                         "requirements.txt", "tests/test_build.py"):
                self.assertIn(name, z.namelist())
            z.extractall(restored)
        result = subprocess.run([sys.executable, "-B", "tools/build.py", "--verify"],
                                cwd=restored, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, (result.stderr + result.stdout).decode("utf-8", "replace"))
        (self.root / "docs/index.html").write_bytes(b"wrong")
        self.run_build("--verify", error="отличается от эталона")


class MonitorTests(unittest.TestCase):
    @staticmethod
    def response(data, content_type):
        r = io.BytesIO(data)
        r.status = 200
        r.headers = Message()
        r.headers["Content-Type"] = content_type
        r.geturl = lambda: "https://example.org/1/"
        return r

    def test_published_poster(self):
        entry = dict(title="A", url="https://example.org/1",
                     video={"mp4": "https://example.org/a.mp4", "poster": "../video/cover.jpg"},
                     poster_sha256=uptime.hashlib.sha256(b"ok").hexdigest())
        html = b'<h1>A</h1><video poster="../video/cover.jpg"><source src="https://example.org/a.mp4"></video>'
        for body, data, mime, error in (
                (html, b"ok", "image/jpeg", None),
                (html.replace(b"cover", b"new"), b"ok", "image/jpeg", "путь"),
                (html, b"changed", "image/jpeg", "SHA-256"),
                (html, b"ok", "text/html", "тип ответа")):
            pages = [self.response(body, "text/html"), self.response(data, mime)]
            with patch.object(uptime, "urlopen", side_effect=pages):
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        uptime.check_page(entry)
                else:
                    uptime.check_page(entry)

    def test_page_and_mp4(self):
        entry = dict(title="A", url="https://example.org/1", video={"mp4": "../video/test.mp4"},
                     sha256=uptime.hashlib.sha256(b"test").hexdigest())
        html = b'<h1>A</h1><source src="../video/test.mp4">'
        for body, data, error in ((html, b"test", None), (b"<h1>B</h1>", b"test", "заголовок"),
                                  (html, b"wrong", "SHA-256")):
            pages = [self.response(body, "text/html"), self.response(data, "video/mp4")]
            with patch.object(uptime, "urlopen", side_effect=pages):
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        uptime.check_page(entry)
                else:
                    uptime.check_page(entry)

    def test_renewal_threshold(self):
        with patch.object(uptime.time, "time", return_value=0):
            self.assertIn("90", uptime.remaining(90 * 86400, 90))
            with self.assertRaisesRegex(ValueError, "продление"):
                uptime.remaining(89 * 86400, 90)
