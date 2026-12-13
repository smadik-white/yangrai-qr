#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Разбор MP4 без ffmpeg: длительность, разрешение, кодеки, есть ли звук.

  python tools/probe_video.py "D:\\path\\video.mp4"

Нужно, чтобы до загрузки понять: ролик короткий или длинный, есть ли в нём
звук (то есть нужна ли расшифровка) и можно ли его вообще класть на сайт.
"""

import struct
import sys
from pathlib import Path

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta", b"dinf"}


def boxes(data, start=0, end=None):
    """Перебирает box-и: (тип, начало данных, конец)."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        header = 8
        if size == 1:                        # 64-битный размер
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:                      # до конца файла
            size = end - pos
        if size < header or pos + size > end:
            break
        yield kind, pos + header, pos + size
        pos += size


def parse_mvhd(data, s, e):
    version = data[s]
    if version == 1:
        timescale, duration = struct.unpack(">IQ", data[s + 20:s + 32])
    else:
        timescale, duration = struct.unpack(">II", data[s + 12:s + 20])
    return timescale, duration


def parse_tkhd(data, s, e):
    version = data[s]
    if version == 1:
        width, height = struct.unpack(">II", data[e - 8:e])
    else:
        width, height = struct.unpack(">II", data[e - 8:e])
    return width / 65536, height / 65536


def probe(path):
    data = Path(path).read_bytes()
    info = {"duration": None, "video": [], "audio": [], "brand": None}

    for kind, s, e in boxes(data):
        if kind == b"ftyp":
            info["brand"] = data[s:s + 4].decode("latin-1")

    def walk(start, end, inside):
        for kind, s, e in boxes(data, start, end):
            if kind == b"mvhd":
                ts, dur = parse_mvhd(data, s, e)
                if ts:
                    info["duration"] = dur / ts
            elif kind == b"trak":
                handler = None
                size = (0, 0)
                codec = None
                for k2, s2, e2 in boxes(data, s, e):
                    if k2 == b"mdia":
                        for k3, s3, e3 in boxes(data, s2, e2):
                            if k3 == b"hdlr":
                                handler = data[s3 + 8:s3 + 12].decode("latin-1")
                            if k3 == b"minf":
                                for k4, s4, e4 in boxes(data, s3, e3):
                                    if k4 != b"stbl":
                                        continue
                                    for k5, s5, e5 in boxes(data, s4, e4):
                                        if k5 == b"stsd":
                                            codec = data[s5 + 12:s5 + 16].decode("latin-1")
                    if k2 == b"tkhd":
                        w, h = parse_tkhd(data, s2, e2)
                        size = (round(w), round(h))
                if handler == "vide":
                    info["video"].append({"codec": codec, "size": size})
                elif handler == "soun":
                    info["audio"].append({"codec": codec})
            elif kind in CONTAINERS:
                walk(s, e, inside)

    walk(0, len(data), True)
    return info


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if len(sys.argv) < 2:
        print("укажите путь к файлу")
        return 1

    for path in sys.argv[1:]:
        p = Path(path)
        if not p.is_file():
            print(f"× нет файла: {p}")
            continue
        i = probe(p)
        dur = i["duration"] or 0
        print(f"файл:        {p.name}")
        print(f"размер:      {p.stat().st_size / 1024 / 1024:.2f} МБ")
        print(f"длительность: {int(dur // 60)}:{dur % 60:05.2f}  ({dur:.1f} с)")
        for v in i["video"]:
            print(f"видео:       {v['codec']}  {v['size'][0]}x{v['size'][1]}")
        if i["audio"]:
            for a in i["audio"]:
                print(f"звук:        {a['codec']}")
        else:
            print("звук:        НЕТ — расшифровывать нечего, нужен текстовый пересказ")
        if not i["video"]:
            print("видео-дорожки не найдено")
    return 0


if __name__ == "__main__":
    sys.exit(main())
