"""Review independently confirmed transition intervals and optional beat timing offline."""
import argparse
from bisect import bisect_left
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
from statistics import median
import sys

from evaluate_turns import KINDS, MINUTE, events, rows, timeline
from private_args import PrivateParser
from waveform import seconds


def target(bpm, beats):
    if bpm is None and beats is None:
        return None
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3})?", bpm or "") or not re.fullmatch(r"[0-9]{1,2}", beats or ""):
        raise ValueError
    tempo, count = Fraction(bpm), int(beats)
    if not 1 <= tempo <= 400 or not 1 <= count <= 64:
        raise ValueError
    return Fraction(MINUTE * count) / tempo


def read_anchors(path, periods):
    ends = {w.start: w.end for w in periods if w.kind == "turns"}
    anchors = {}
    for start, beat in rows(path, ("window_start_s", "beat_s")):
        start, beat = seconds(start), seconds(beat)
        if start in anchors or start not in ends or not start <= beat < ends[start]:
            raise ValueError
        anchors[start] = beat
    return anchors


def natural(intervals):
    if not intervals:
        return None
    center = median(intervals)
    distances = [abs(x - center) for x in intervals]
    spread = median(distances) if len(intervals) >= 3 else None
    return {
        "median_ns": center,
        "median_absolute_deviation_ns": spread,
        "relative_mad": spread / center if spread is not None else None,
        "max_absolute_deviation_ns": max(distances) if spread is not None else None,
    }


def errors(deltas):
    if not deltas:
        return None
    absolute = [abs(delta) for delta in deltas]
    return {
        "signed_ns": [float(delta) for delta in deltas],
        "mean_absolute_ns": float(sum(absolute) / len(absolute)),
        "max_absolute_ns": float(max(absolute)),
    }


def phase(time, anchor, period, window):
    # Ties go to the later beat unless it falls outside the half-open window.
    half = period / 2
    delta = (time - anchor + half) % period - half
    nearest = time - delta
    # The window contains the anchor, so at most one grid step is needed.
    if nearest < window.start:
        return delta - period
    if nearest >= window.end:
        return delta + period
    return delta


def window_report(window, times, period, anchor):
    intervals = [right - left for left, right in zip(times, times[1:])]
    result = {
        "start_ns": window.start, "end_ns": window.end,
        "transitions": len(times), "intervals": len(intervals),
        "status": "observed" if len(intervals) >= 3 else "insufficient_intervals",
        "natural": natural(intervals),
        "interval_error": None, "anchor_ns": anchor, "phase_error": None,
    }
    if period is not None:
        result["interval_error"] = errors([gap - period for gap in intervals])
        if anchor is not None:
            result["phase_error"] = errors([phase(t, anchor, period, window) for t in times])
    return result


def review(windows, reference, bpm=None, beats=None, anchors=None):
    period = target(bpm, beats)
    if period is None and anchors is not None:
        raise ValueError
    periods = timeline(windows)
    times = [e.time for e in events(reference, periods[-1].end)]
    origins = read_anchors(anchors, periods) if anchors is not None else {}
    excluded = {k: 0 for k in KINDS if k != "turns"}
    results = []
    first = 0
    for window in periods:
        last = bisect_left(times, window.end, first)
        if window.kind == "turns":
            results.append(window_report(window, times[first:last], period, origins.get(window.start)))
        else:
            if last != first:
                raise ValueError
            excluded[window.kind] += window.end - window.start
        first = last
    return {
        "rhythm_version": 1,
        "duration_ns": periods[-1].end,
        "excluded_ns": excluded,
        "turns_ns": periods[-1].end - sum(excluded.values()),
        "transitions": len(times),
        "intervals": sum(w["intervals"] for w in results),
        "target": None if period is None else {
            "bpm": float(bpm), "beats_per_transition": int(beats), "interval_ns": float(period),
        },
        "windows": results,
    }


def milliseconds(ns):
    """Keep a small nonzero difference distinct from an exact match."""
    if 0 < ns < 100_000:
        return "0.1 ms未満"
    return f"{ns / 1_000_000:,.1f}".removesuffix(".0") + " ms"


def show_difference(label, result):
    mean = milliseconds(result["mean_absolute_ns"])
    maximum = milliseconds(result["max_absolute_ns"])
    print(f"  {label}　平均 {mean}　最大 {maximum}")


def show(report):
    """Summarize the same reviewed windows without listing per-event times."""
    windows = report["windows"]
    if not windows:
        print("確認済みのターン区間がありません。")
        return
    print(f"リズムの振り返り　{len(windows)}区間")
    target = report["target"]
    if target:
        print(f'目標　{target["bpm"]:g} BPMで{target["beats_per_transition"]}拍ごと'
              f'（間隔 {milliseconds(target["interval_ns"])}）')
        print("差とずれは絶対値で示します。")
    for index, part in enumerate(windows, 1):
        print(f'\n区間 {index}　切り替え {part["transitions"]:,}回　間隔 {part["intervals"]:,}件')
        if not part["transitions"]:
            print("  この区間には切り替えの記録がありません。")
            continue
        natural = part["natural"]
        if natural is None:
            print("  間隔を測るには切り替えが2回以上必要です。")
        elif part["status"] == "insufficient_intervals":
            print(f'  間隔の中央値（参考）　{milliseconds(natural["median_ns"])}')
            print("  ばらつきを見るには間隔が3件以上必要です。")
        else:
            print(f'  間隔の中央値　{milliseconds(natural["median_ns"])}')
            print(f'  中央値からのずれ　中央値 {milliseconds(natural["median_absolute_deviation_ns"])}'
                  f'　最大 {milliseconds(natural["max_absolute_deviation_ns"])}')
        if part["interval_error"] is not None:
            show_difference("目標間隔との差", part["interval_error"])
        if part["phase_error"] is not None:
            show_difference("拍からのずれ", part["phase_error"])
        elif target:
            print("  拍からのずれ　基準の拍が未指定です。")


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("windows", type=Path, help="contiguous review windows in nanoseconds")
    parser.add_argument("reference", type=Path, help="manual transitions in nanoseconds")
    parser.add_argument("--bpm", help="fixed tempo from 1 to 400 with up to three decimal places")
    parser.add_argument("--beats", help="beats per transition from 1 to 64, required with --bpm")
    parser.add_argument("--anchors", type=Path, help="independent grid origins per window in elapsed seconds")
    parser.add_argument("--text", action="store_true", help="Print a Japanese summary for each reviewed window")
    args = parser.parse_args(argv)
    try:
        report = review(args.windows, args.reference, args.bpm, args.beats, args.anchors)
    except (ValueError, argparse.ArgumentTypeError, OSError, csv.Error):
        print("Check the reviewed windows, marks and anchors. Supply --bpm and --beats together or omit both.",
              file=sys.stderr)
        return 2
    if args.text:
        show(report)
    else:
        print(json.dumps(report, allow_nan=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
