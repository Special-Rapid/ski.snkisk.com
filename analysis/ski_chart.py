"""Build and review a bounded, offline solo rhythm chart. Writes only to stdout."""
import argparse
import csv
from bisect import bisect_left, bisect_right
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

import chart_svg
from evaluate_turns import MINUTE, events, rows, timeline
from judge_rhythm import BANDS, POINTS, judgement, score_line, summarize
from private_args import PrivateParser
from review_rhythm import milliseconds
from waveform import seconds


FORMAT = "ski-chart-v1"
COUNT_IN = 4
MAX_BYTES = 65_536
MAX_SECTIONS = 64
MAX_TARGETS = 1024
MAX_DURATION = 60 * MINUTE
TURN = {"any": "指定なし", "long": "大回り", "middle": "中回り", "short": "小回り"}
DIRECTION = {"any": "指定なし", "left": "左", "right": "右"}
EXAMPLE = {
    "format": FORMAT,
    "sections": [
        {"bpm": 120, "beats": 2, "targets": 8, "turn": "middle", "first": "left"},
        {"rest_ms": 2500},
        {"bpm": 90, "beats": 1, "targets": 4, "turn": "short", "first": "right"},
    ],
}


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def small_integer(text):
    if len(text) > 6:
        raise ValueError
    return int(text)


def decode(text):
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError
    return json.loads(text, object_pairs_hook=unique, parse_int=small_integer)


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError
    return value


def index(value, high):
    if not re.fullmatch("[1-9][0-9]?", value):
        raise ValueError
    return integer(int(value), 1, high) - 1


def period(s):
    return Fraction(MINUTE * s["beats"], s["bpm"])


def validate(chart):
    if type(chart) is not dict or set(chart) != {"format", "sections"} or chart["format"] != FORMAT:
        raise ValueError
    parts = chart["sections"]
    if type(parts) is not list or not 1 <= len(parts) <= MAX_SECTIONS:
        raise ValueError
    total = count = 0
    for s in parts:
        if type(s) is not dict:
            raise ValueError
        if set(s) == {"rest_ms"}:
            total += integer(s["rest_ms"], 1, 600_000) * 1_000_000
            continue
        if not {"bpm", "beats", "targets"} <= set(s) <= {"bpm", "beats", "targets", "turn", "first"}:
            raise ValueError
        if s.get("turn", "any") not in tuple(TURN) or s.get("first", "any") not in tuple(DIRECTION):
            raise ValueError
        integer(s["bpm"], 40, 240)
        integer(s["beats"], 1, 8)
        count += integer(s["targets"], 1, 120)
        total += Fraction(MINUTE * COUNT_IN, s["bpm"]) + period(s) * s["targets"]
    if not 1 <= count <= MAX_TARGETS or total > MAX_DURATION:
        raise ValueError
    return chart


def read(path):
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError
    return validate(decode(raw.decode("utf-8")))


def edit(chart, op, section, value):
    parts = list(chart["sections"])
    at = index(section, len(parts) + (op == "insert"))
    if op in ("remove", "duplicate"):
        if value is not None:
            raise ValueError
        if op == "remove":
            parts.pop(at)
        else:
            parts.insert(at + 1, parts[at])
    elif value is None:
        raise ValueError
    elif op == "move":
        parts.insert(index(value, len(parts)), parts.pop(at))
    elif op == "insert":
        parts.insert(at, decode(value))
    elif op == "replace":
        parts[at] = decode(value)
    else:
        raise ValueError
    return validate({"format": FORMAT, "sections": parts})


def direction(s, i):
    first = s.get("first", "any")
    if first == "any" or i % 2 == 0:
        return first
    return "right" if first == "left" else "left"


def preview(chart):
    parts = []
    clock = count = 0
    for n, s in enumerate(chart["sections"], 1):
        part = {"section": n, "start_ns": round(clock)}
        if "rest_ms" in s:
            part.update(s)
            clock += s["rest_ms"] * 1_000_000
        else:
            clock += Fraction(COUNT_IN * MINUTE, s["bpm"])
            step = period(s)
            targets = []
            for i in range(s["targets"]):
                targets.append({"time_ns": round(clock), "direction": direction(s, i)})
                clock += step
            count += len(targets)
            part.update(bpm=s["bpm"], beats=s["beats"], turn=s.get("turn", "any"), targets=targets)
        part["end_ns"] = round(clock)
        parts.append(part)
    return {"format": FORMAT, "count_in_beats": COUNT_IN, "targets": count,
            "duration_ns": round(clock), "sections": parts}


def load_anchors(path, parts, end):
    anchors = {}
    for section, first in rows(path, ("section", "first_target_s")):
        n = index(section, len(parts)) + 1
        start = seconds(first)
        if n in anchors or "rest_ms" in parts[n - 1] or start >= end:
            raise ValueError
        anchors[n] = start
    return anchors


def assess(at, step, periods, starts, times):
    """Only one complete band in one confirmed window can contribute to the score."""
    tolerance = step * BANDS["GOOD"] / 100
    left, right = at - tolerance, at + tolerance
    w = bisect_right(starts, at) - 1
    window = periods[w]
    if at >= window.end:
        return "UNKNOWN", "outside_recording", None
    if window.kind != "turns":
        return ("UNKNOWN" if window.kind == "unknown" else "SKIP"), window.kind, None
    if left < window.start or right >= window.end:
        return "UNKNOWN", "incomplete_target", None
    # The two neighbours on either side of the target contain the nearest mark.
    i = bisect_left(times, at)
    candidates = [t for t in times[max(0, i - 1):i + 1] if left <= t <= right]
    if not candidates:
        return "MISS", "no_match", None
    chosen = min(candidates, key=lambda t: (abs(t - at), t))
    return judgement(chosen, chosen - at, step)["grade"], None, chosen


def score(chart, windows, reference, alignment):
    periods = timeline(windows)
    starts = [w.start for w in periods]
    times = [e.time for e in events(reference, periods[-1].end)]
    if any(periods[bisect_right(starts, t) - 1].kind != "turns" for t in times):
        raise ValueError
    anchors = load_anchors(alignment, chart["sections"], periods[-1].end)
    totals = dict.fromkeys((*POINTS, "UNKNOWN", "SKIP"), 0)
    previous_end = None
    outside = len(times)
    longest = unused = 0
    results = []
    for n, s in enumerate(chart["sections"], 1):
        if "rest_ms" in s:
            results.append({"section": n, "status": "rest", "rest_ms": s["rest_ms"]})
            continue
        step = period(s)
        anchor = anchors.get(n)
        inside = 0
        if anchor is not None:
            # Never borrow a tap from a neighbour, even at a shared inclusive edge.
            tolerance = step * BANDS["GOOD"] / 100
            begin = anchor - tolerance
            if previous_end is not None and begin <= previous_end:
                raise ValueError
            previous_end = anchor + step * (s["targets"] - 1) + tolerance
            inside = bisect_right(times, previous_end) - bisect_left(times, begin)
            outside -= inside
        counts = dict.fromkeys(totals, 0)
        hits = []
        last_window = None
        best = combo = matched = 0
        for i in range(s["targets"]):
            if anchor is None:
                at = chosen = None
                grade, reason = "UNKNOWN", "missing_anchor"
            else:
                at = anchor + i * step
                grade, reason, chosen = assess(at, step, periods, starts, times)
            if chosen is None:
                combo = 0
                error = None
            else:
                w = bisect_right(starts, chosen) - 1
                combo = combo + 1 if w == last_window else 1
                last_window = w
                matched += 1
                best = max(best, combo)
                error = float(chosen - at)
            hits.append({"target_ns": None if at is None else round(at), "grade": grade,
                         "reason": reason, "error_ns": error, "time_ns": chosen})
            totals[grade] += 1
            counts[grade] += 1
        longest = max(longest, best)
        unused += inside - matched
        summary = summarize(counts, best)
        results.append({"section": n, "status": "observed" if summary["scored"] else "unscored",
                        "reason": "missing_anchor" if anchor is None else None,
                        "unmatched_transitions": inside - matched, "judgements": hits, **summary})
    return {"format": FORMAT, "mode": "chart", "algorithm": "rhythm-v1", "provisional": True,
            "threshold_percent": dict(BANDS), "points": dict(POINTS),
            "reviewed_transitions": len(times), "outside_sections": outside,
            "unmatched_transitions": unused, "sections": results, **summarize(totals, longest)}


def time_text(ns):
    return f"{ns / 1_000_000_000:.3f}".rstrip("0").rstrip(".") + "秒"


def show_plan(plan):
    print(f'練習譜面　{plan["targets"]}回　全体 {time_text(plan["duration_ns"])}')
    for s in plan["sections"]:
        label = f'区間 {s["section"]}　{time_text(s["start_ns"])}から　'
        if "rest_ms" in s:
            print(label + "休止 " + time_text(s["rest_ms"] * 1_000_000))
        else:
            print(label + f'{s["bpm"]} BPM　{s["beats"]}拍ごと　{TURN[s["turn"]]}　{COUNT_IN}拍のカウント')
            for i, item in enumerate(s["targets"], 1):
                print(f'  {i}回目　{time_text(item["time_ns"])}　{DIRECTION[item["direction"]]}')


def timing_detail(item):
    error = item["error_ns"]
    if error is not None:
        if error == 0:
            return "ずれなし"
        return milliseconds(abs(error)) + (" 早い" if error < 0 else " 遅い")
    reasons = {
        "missing_anchor": "最初の目標時刻が未指定",
        "no_match": "範囲内の切り替えなし", "incomplete_target": "判定範囲が区間の外",
        "outside_recording": "記録の範囲外", "unknown": "未確認", "pause": "休止",
        "safety": "安全のための中断", "stationary": "静止", "walking": "歩行",
        "lift": "リフト", "handling": "端末操作",
    }
    return reasons[item["reason"]]


def show_score(report):
    print("仮のリズム判定　" + score_line(report))
    print("方向やターンの種類、スキーの技術は評価しません。")
    for s in report["sections"]:
        label = f'区間 {s["section"]}　'
        if s["status"] == "rest":
            print(label + "休止")
            continue
        print(label + score_line(s))
        print("  " + "　".join(f"{key} {count}" for key, count in s["counts"].items()))
        if s["reason"] == "missing_anchor":
            print("  最初の目標時刻が未指定です。")
            continue
        for i, item in enumerate(s["judgements"], 1):
            print(f'  {i}回目　{item["grade"]}　{timing_detail(item)}')
    print(f'判定に使わなかった切り替え　区間内 {report["unmatched_transitions"]}回　'
          f'区間外 {report["outside_sections"]}回')


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("example", help="print an editable example")
    for name in ("preview", "edit", "score"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("chart", type=Path)
        if name == "edit":
            sub.add_argument("operation", choices=("insert", "replace", "remove", "duplicate", "move"))
            sub.add_argument("section", help="one-based section number")
            sub.add_argument("value", nargs="?", help="section JSON or new position for move")
        else:
            output = sub.add_mutually_exclusive_group()
            output.add_argument("--text", action="store_true", help="Japanese summary")
        if name == "score":
            output.add_argument("--svg", nargs=2, metavar=("SECTION", "PAGE"), action="append",
                                help="plot one section, 12 targets per page (both start at 1)")
            for filename in ("windows", "reference", "anchors"):
                sub.add_argument(filename, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "example":
            result = validate(EXAMPLE)
        else:
            chart = read(args.chart)
            if args.action == "edit":
                result = edit(chart, args.operation, args.section, args.value)
            elif args.action == "preview":
                result = preview(chart)
                if args.text:
                    show_plan(result)
                    return 0
            else:
                result = score(chart, args.windows, args.reference, args.anchors)
                if args.text:
                    show_score(result)
                    return 0
                if args.svg:
                    if len(args.svg) != 1:
                        raise ValueError
                    section, page = args.svg[0]
                    i = index(section, len(chart["sections"]))
                    spec = chart["sections"][i]
                    part = result["sections"][i]
                    selected = index(page, chart_svg.pages(part))
                    step = None if "rest_ms" in spec else float(period(spec))
                    print(chart_svg.render(spec, part, selected, step, timing_detail))
                    return 0
        print(json.dumps(result, allow_nan=False, indent=2))
    except (ValueError, OSError, csv.Error, RecursionError, argparse.ArgumentTypeError):
        print("Check the chart, edit or reviewed inputs. Use --help for command syntax.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
