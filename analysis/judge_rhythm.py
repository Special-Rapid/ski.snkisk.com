"""Prototype rhythm scoring for independently reviewed transitions, offline only."""
import argparse
from bisect import bisect_left
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

from evaluate_turns import events, match, rows, timeline
from private_args import PrivateParser
from review_rhythm import milliseconds, target
from waveform import seconds


# Relative timing bands, inclusive. These are trial values, not validated ski thresholds.
BANDS = {"PERFECT": 5, "GREAT": 10, "GOOD": 20}
POINTS = {"PERFECT": 100, "GREAT": 80, "GOOD": 50, "MISS": 0}
MIN_INTERVALS = 3


def read_grid(path, windows):
    ends = {w.start: w.end for w in windows if w.kind == "turns"}
    grid = {}
    for start, beat, bpm, beats in rows(path, ("window_start_s", "beat_s", "bpm", "beats")):
        start, beat = seconds(start), seconds(beat)
        if start in grid or start not in ends or not start <= beat < ends[start]:
            raise ValueError
        grid[start] = (target(bpm, beats), beat, float(bpm), int(beats))
    return grid


def judgement(time, error, period):
    grade = next((g for g, limit in BANDS.items() if abs(error) * 100 <= limit * period), "MISS")
    return {"grade": grade, "time_ns": time, "error_ns": float(error)}


def self_interval(times):
    gaps = [b - a for a, b in zip(times, times[1:])]
    if len(gaps) < MIN_INTERVALS:
        return {"status": "UNKNOWN", "reason": "insufficient_intervals"}
    ordered = sorted(gaps)
    n = len(gaps)
    period = Fraction(ordered[(n - 1) // 2] + ordered[n // 2], 2)
    return {
        "status": "observed", "period_ns": float(period),
        "judgements": [judgement(t, gap - period, period) for t, gap in zip(times[1:], gaps)],
    }


def fixed_beat(window, times, grid):
    if grid is None:
        return {"status": "UNKNOWN", "reason": "missing_grid"}
    period, anchor, bpm, beats = grid
    tolerance = period * BANDS["GOOD"] / 100
    # Work in exact rational nanoseconds even for long, fractional-tempo grids.
    first = anchor - ((anchor - window.start) // period) * period
    onsets = []
    complete = []
    while first < window.end:
        onsets.append(first)
        if window.start <= first - tolerance and first + tolerance < window.end:
            complete.append(first)
        first += period

    pairs, _ = match(complete, times, tolerance)
    paired = {complete[i]: times[j] for i, j in pairs}
    results = []
    for at in onsets:
        if at - tolerance < window.start or at + tolerance >= window.end:
            entry = {"grade": "UNKNOWN", "time_ns": None, "error_ns": None}
        elif at not in paired:
            entry = {"grade": "MISS", "time_ns": None, "error_ns": None}
        else:
            t = paired[at]
            entry = judgement(t, t - at, period)
        results.append(dict(entry, target_ns=float(at)))
    return {
        "status": "observed" if complete else "UNKNOWN",
        "reason": None if complete else "incomplete_targets",
        "period_ns": float(period), "anchor_ns": anchor, "bpm": bpm, "beats": beats,
        "unmatched_transitions": len(times) - len(pairs), "judgements": results,
    }


def summarize(counts, combo):
    scored = sum(counts[g] for g in POINTS)
    points = sum(counts[g] * value for g, value in POINTS.items())
    return {
        "counts": dict(counts), "scored": scored, "max_combo": combo,
        "score_percent": (points * 100 // scored) / 100 if scored else None,
    }


def judge(windows, reference, chart=None):
    periods = timeline(windows)
    times = [e.time for e in events(reference, periods[-1].end)]
    grid = read_grid(chart, periods) if chart is not None else None
    totals = dict.fromkeys((*POINTS, "UNKNOWN"), 0)
    excluded = {}
    parts = []
    longest = 0
    start = 0
    for w in periods:
        stop = bisect_left(times, w.end, start)
        marks = times[start:stop]
        start = stop
        if w.kind != "turns":
            if marks:
                raise ValueError
            part = {"status": "UNKNOWN" if w.kind == "unknown" else "SKIP", "reason": w.kind}
        elif grid is None:
            part = self_interval(marks)
        else:
            part = fixed_beat(w, marks, grid.get(w.start))

        if part["status"] != "observed":
            reason = part["reason"]
            excluded[reason] = excluded.get(reason, 0) + w.end - w.start
        counts = dict.fromkeys(totals, 0)
        best = combo = 0
        for entry in part.get("judgements", []):
            grade = entry["grade"]
            counts[grade] += 1
            totals[grade] += 1
            combo = combo + 1 if grade in BANDS else 0
            best = max(best, combo)
        longest = max(longest, best)
        parts.append(dict(part, start_ns=w.start, end_ns=w.end, kind=w.kind, transitions=len(marks),
                          **summarize(counts, best)))
    return {
        "algorithm": "rhythm-v1", "provisional": True,
        "mode": "beat" if grid is not None else "self",
        "threshold_percent": dict(BANDS), "points": dict(POINTS), "minimum_intervals": MIN_INTERVALS,
        "duration_ns": periods[-1].end, "excluded_ns": excluded, "windows": parts,
        **summarize(totals, longest),
    }


def score_line(part):
    score = part["score_percent"]
    if score is None:
        return "採点対象なし"
    return f'{score:g}点　判定 {part["scored"]:,}件　最大コンボ {part["max_combo"]:,}回'


def show(result):
    mode = "指定拍とのずれ" if result["mode"] == "beat" else "自己周期のばらつき"
    print(f"リズムの試作判定　{mode}")
    print("仮の基準による結果です。スキーの技術は評価しません。")
    print(score_line(result))
    names = {
        "safety": "安全のための中断", "pause": "一時停止", "unknown": "未確認",
        "stationary": "静止", "walking": "歩行", "handling": "端末操作", "lift": "リフト",
        "missing_grid": "基準の拍が未指定", "incomplete_targets": "判定範囲が区間の外",
        "insufficient_intervals": "間隔が3件未満",
    }
    for index, part in enumerate(result["windows"], 1):
        prefix = f"区間 {index}　"
        if part["status"] != "observed":
            print(prefix + part["status"] + "　" + names[part["reason"]])
            continue
        print(prefix + score_line(part))
        print("  間隔 " + milliseconds(part["period_ns"]) + "　" +
              "　".join(f"{grade} {count:,}" for grade, count in part["counts"].items()))
        if "unmatched_transitions" in part:
            print(f'  判定に使わなかった切り替え {part["unmatched_transitions"]:,}回')


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("windows", type=Path, help="independently reviewed, contiguous windows")
    parser.add_argument("reference", type=Path, help="confirmed transitions in nanoseconds")
    parser.add_argument("--chart", type=Path, help="per-window target beats, tempo and beat counts")
    parser.add_argument("--text", action="store_true", help="Japanese summary without individual times")
    args = parser.parse_args(argv)
    try:
        report = judge(args.windows, args.reference, args.chart)
    except (ValueError, OSError, csv.Error, argparse.ArgumentTypeError):
        print("Check the review files and chart. Each beat origin must be inside its turns window.",
              file=sys.stderr)
        return 2
    if args.text:
        show(report)
    else:
        print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
