#!/usr/bin/env python3
"""Рестрим камеры стола в TikTok Live.

Ключ трансляции лежит только в lavka-data/tiktok.env и в репозиторий не входит.
Без ключа процесс сразу выходит: эфир некуда слать.
Музыку сюда не подмешиваем. Каталог TikTok к серверному RTMP не подключается,
а чужой трек тащить нельзя. Звук — тишина, чтобы площадка приняла ролик.
Свой файл без чужих прав можно указать как TIKTOK_AUDIO.
"""

import os
import sys

FFMPEG = "/usr/bin/ffmpeg"
WEBCAM = "http://127.0.0.1:5000/webcam/?action=stream"


def _data_dir():
    return os.environ.get("LAVKA_DATA") or "/opt/stacks/octoprint/lavka-data"


def _read_env(path):
    values = {}
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        return {}
    return values


def main():
    env = _read_env(os.path.join(_data_dir(), "tiktok.env"))
    url = env.get("TIKTOK_RTMP_URL") or os.environ.get("TIKTOK_RTMP_URL") or ""
    if not url.startswith("rtmp"):
        print("нет ключа TikTok, эфир не запущен", flush=True)
        return 0
    audio = env.get("TIKTOK_AUDIO") or ""
    if audio and not os.path.isfile(audio):
        print("файл звука не найден, эфир не запущен", flush=True)
        return 1
    cmd = [
        FFMPEG,
        "-hide_banner",
        "-loglevel",
        "warning",
        "-fflags",
        "nobuffer",
        "-i",
        WEBCAM,
    ]
    if audio:
        cmd += ["-stream_loop", "-1", "-i", audio]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    cmd += [
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-tune",
        "zerolatency",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-g",
        "60",
        "-b:v",
        "2500k",
        "-maxrate",
        "2500k",
        "-bufsize",
        "5000k",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-shortest",
        "-f",
        "flv",
        url,
    ]
    os.execv(FFMPEG, cmd)
    return 1


if __name__ == "__main__":
    sys.exit(main())
