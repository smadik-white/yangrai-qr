"""Комплект восстановления и установка уже проверенной сборки."""

import os
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from guards import sha256


def files(directory):
    return [p for p in directory.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]


def make_kit(root, stage):
    folder = stage / "out/kit"
    folder.mkdir()
    kit = folder / f"yangrai-qr-{datetime.now():%Y-%m-%d_%H%M%S_%f}.zip"
    with zipfile.ZipFile(kit, "x", zipfile.ZIP_DEFLATED) as z:
        for directory in ("docs", "out/qr", "data", "tools", "manual", "video",
                          ".github/workflows", "tests"):
            source = stage if directory in ("docs", "out/qr") else root
            for path in sorted(files(source / directory)):
                rel = path.relative_to(source)
                if rel == Path("data/registry.json"):
                    path = stage / rel
                z.write(path, rel.as_posix())
        for name in ("README.md", "requirements.txt", ".gitignore", ".gitattributes", "BACKLOG.md"):
            if (root / name).is_file():
                z.write(root / name, name)
    with zipfile.ZipFile(kit) as z:
        if z.testzip():
            raise ValueError("Повреждён комплект восстановления")
    kit.with_suffix(".zip.sha256").write_text(f"{sha256(kit)}  {kit.name}\n", encoding="utf-8")
    (folder / "latest.txt").write_text(kit.name + "\n", encoding="utf-8")
    return kit


def install(root, stage):
    # Все пути на одном томе. Реестр заменяется целым файлом, указатель архива последним.
    paths = [Path("docs")]
    paths.extend(p.relative_to(stage) for p in files(stage / "out/qr"))
    paths.append(Path("data/registry.json"))
    paths.extend(p.relative_to(stage) for p in sorted(files(stage / "out/kit"),
                                                     key=lambda f: f.name == "latest.txt"))
    changed = []
    try:
        for rel in paths:
            src, dst = stage / rel, root / rel
            if src.is_dir():
                before = {p.relative_to(dst): sha256(p) for p in files(dst)}
                after = {p.relative_to(src): sha256(p) for p in files(src)}
                if before == after:
                    continue
            elif dst.is_file() and sha256(src) == sha256(dst):
                continue
            elif dst.exists() and rel.parent == Path("out/qr") and rel.name != "sheet.html":
                raise ValueError(f"{rel}: перезапись печатного оригинала запрещена")
            dst.parent.mkdir(parents=True, exist_ok=True)
            backup = stage / "previous" / rel
            if dst.exists():
                backup.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_dir():
                    os.replace(dst, backup)
                else:
                    shutil.copy2(dst, backup)
            changed.append((dst, backup))
            os.replace(src, dst)
    except BaseException:
        for dst, backup in reversed(changed):
            if dst.is_dir():
                os.replace(dst, stage / dst.relative_to(root))
            if backup.exists():
                os.replace(backup, dst)
            elif dst.is_file():
                dst.unlink()
        raise
