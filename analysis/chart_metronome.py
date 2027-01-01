"""Plan an offline metronome for a solo practice chart. No playback."""
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import struct
import sys
from tempfile import NamedTemporaryFile
import wave

from private_args import PrivateParser
from ski_chart import COUNT_IN, read, validate


RATE = 48_000
WIDTH = 2
HEADER = 44  # PCM with one channel, no metadata.
SILENCE = bytes(RATE * WIDTH)


def plan(chart):
    """Round absolute sample positions only. Chart edits never carry a partial beat."""
    validate(chart)
    clock = Fraction(0)
    parts = []
    for index, source in enumerate(chart["sections"], 1):
        signals = []
        part = {"section": index, "start_frame": round(clock), "signals": signals}
        if "rest_ms" in source:
            clock += Fraction(RATE * source["rest_ms"], 1000)
        else:
            step = Fraction(60 * RATE, source["bpm"])
            spacing = source["beats"]
            for beat in range(-COUNT_IN, source["targets"] * spacing):
                if beat < 0:
                    kind = "count_in"
                elif beat % spacing == 0:
                    kind = "target"
                else:
                    kind = "between"
                signals.append({"frame": round(clock), "kind": kind})
                clock += step
        part["end_frame"] = round(clock)
        parts.append(part)
    frames = round(clock)
    return {"format": "ski-metronome-v1", "rate_hz": RATE, "frames": frames,
            "wav_bytes": HEADER + frames * WIDTH, "sections": parts}


def click(peak, ms):
    """A short, decaying timing pulse. Same carrier on every beat."""
    count = RATE * ms // 1000
    return struct.pack(f"<{count}h", *(
        round(peak * (1 - i / count) ** 2 * math.cos(math.tau * 1200 * i / RATE))
        for i in range(count)
    ))


PULSES = {"count_in": click(3600, 12), "target": click(7200, 20), "between": click(1800, 8)}


def write_pcm(destination, schedule):
    with wave.open(destination, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(WIDTH)
        audio.setframerate(RATE)
        audio.setnframes(schedule["frames"])

        def until(frame):
            n = frame - audio.tell()
            if n < 0:
                raise ValueError
            while n > 0:
                chunk = min(n, RATE)
                audio.writeframesraw(SILENCE[:chunk * WIDTH])
                n -= chunk

        for part in schedule["sections"]:
            for signal in part["signals"]:
                until(signal["frame"])
                audio.writeframesraw(PULSES[signal["kind"]])
        until(schedule["frames"])


def save(schedule, output):
    """Publish a complete inode once, without replacing an existing name or symlink."""
    if output.suffix.lower() != ".wav":
        raise ValueError
    if os.path.lexists(output):
        raise FileExistsError
    temp = NamedTemporaryFile(dir=output.parent, prefix=".ski-click-", delete=False)
    try:
        with temp:
            write_pcm(temp, schedule)
            if temp.tell() != schedule["wav_bytes"]:
                raise ValueError
            temp.flush()
            os.fsync(temp.fileno())
        os.link(temp.name, output)
    finally:
        os.unlink(temp.name)


def show(schedule, saved):
    duration = schedule["frames"] / RATE
    print(f"{duration:.3f}秒　{schedule['wav_bytes']:,}バイト　48 kHz・16ビット・モノラル")
    print("練習区間ごとに4拍を数えます。強い音が目標、弱い音がその間の拍です。")
    for part in schedule["sections"]:
        start = part["start_frame"] / RATE
        end = part["end_frame"] / RATE
        targets = sum(signal["kind"] == "target" for signal in part["signals"])
        label = f"目標{targets}回" if targets else "休止"
        print(f"区間{part['section']}　{start:.3f}〜{end:.3f}秒　{label}")
    print("WAVを保存しました。" if saved else "予定の確認のみです。WAVは作成していません。")
    print("室内で座って使ってください。自動再生はしません。再生機器の遅れは含みません。")


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("chart", type=Path)
    parser.add_argument("--wav", action="append", type=Path, help="save to a new .wav file")
    parser.add_argument("--text", action="store_true", help="Japanese summary instead of sample positions")
    args = parser.parse_args(argv)
    if args.wav and len(args.wav) != 1:
        parser.error("Provide only one destination.")
    try:
        schedule = plan(read(args.chart))
        if args.wav is not None:
            save(schedule, args.wav[0])
    except FileExistsError:
        print("Choose a new WAV file. Existing files are not replaced.", file=sys.stderr)
        return 2
    except (ValueError, RecursionError, OSError, wave.Error):
        print("Check the chart, free space and output directory. Saving needs hard links.", file=sys.stderr)
        return 2
    if args.text:
        show(schedule, args.wav is not None)
    else:
        print(json.dumps(schedule, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
