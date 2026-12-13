#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Распознавание речи в видео/аудио локально (faster-whisper, без интернета
после первой загрузки модели).

  python tools/transcribe.py "D:\\path\\video.mp4" [размер_модели]

Размеры: tiny, base, small (по умолчанию), medium. Чем больше — тем точнее
и медленнее. Для коротких роликов на русском small обычно достаточно.
Первый запуск скачивает модель в кэш (~460 МБ для small), дальше — офлайн.

Вывод: временные метки + текст, готовый для поля "transcript".
"""

import sys
from pathlib import Path

import av
import numpy as np
from faster_whisper import WhisperModel


def load_audio(path, sample_rate=16000):
    """Декодирует звук в моно float32 16 кГц через PyAV.

    Своими руками, потому что встроенный декодер faster-whisper вызывает
    av.open(metadata_errors=...), а в PyAV 19 такого аргумента уже нет.
    Так работает с любой версией PyAV.
    """
    chunks = []
    with av.open(str(path)) as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray())
        for out in resampler.resample(None):   # догнать остаток буфера
            chunks.append(out.to_ndarray())
    if not chunks:
        raise RuntimeError("в файле нет звуковой дорожки")
    audio = np.concatenate(chunks, axis=-1).astype(np.float32).reshape(-1)
    return audio / 32768.0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if len(sys.argv) < 2:
        print("укажите путь к видео")
        return 1

    path = Path(sys.argv[1])
    if not path.is_file():
        print(f"× нет файла: {path}")
        return 1

    size = sys.argv[2] if len(sys.argv) > 2 else "small"
    print(f"модель: {size} (первый запуск качает её в кэш)", flush=True)

    model = WhisperModel(size, device="cpu", compute_type="int8")
    audio = load_audio(path)
    segments, info = model.transcribe(
        audio,
        language="ru",
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
    )

    print(f"длительность: {info.duration:.1f} с\n")
    print("--- с метками времени ---")
    lines = []
    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        lines.append(text)
        print(f"[{seg.start:6.2f} → {seg.end:6.2f}]  {text}")

    print("\n--- чистый текст для books.json ---")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
