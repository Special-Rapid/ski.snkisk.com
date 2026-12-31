"""Suggest a local solo chart from reviewed intervals. Never copy raw marks to a chart."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

from evaluate_turns import MINUTE
from private_args import PrivateParser
from review_rhythm import milliseconds, review
from ski_chart import FORMAT, MAX_SECTIONS, integer, validate


def closest(median_ns):
    """Find the smallest absolute period error, without rounding a half-ns median."""
    center = Fraction(median_ns)
    if not Fraction(MINUTE, 240) <= center <= Fraction(MINUTE * 8, 40):
        return None
    choices = []
    for beats in range(1, 9):
        length = beats * MINUTE
        # Period decreases monotonically with BPM. Only adjacent integers can win.
        lower = length // center
        for candidate in (lower, lower + 1):
            bpm = min(max(candidate, 40), 240)
            distance = abs(Fraction(length, bpm) - center)
            choices.append((distance, abs(bpm - 120), beats, bpm))
    _, _, beats, bpm = min(choices)
    return bpm, beats


def suggest(windows, reference):
    results = []
    for n, span in enumerate(review(windows, reference)["windows"], 1):
        option = {"number": n, "intervals": span["intervals"], "status": span["status"]}
        results.append(option)
        if option["status"] != "observed":
            continue
        natural = span["natural"]
        median = natural["median_ns"]
        option.update(median_ns=median, mad_ns=natural["median_absolute_deviation_ns"],
                      max_deviation_ns=natural["max_absolute_deviation_ns"])
        choice = closest(median)
        if choice is None:
            option["status"] = "out_of_range"
            continue
        bpm, beats = choice
        difference = Fraction(MINUTE * beats, bpm) - Fraction(median)
        option.update(bpm=bpm, beats=beats, difference_ns=float(difference))
    return {"candidates": results}


def select(report, order, targets=8, rest_ms=2500):
    options = report["candidates"]
    integer(targets, 1, 120)
    integer(rest_ms, 0, 600_000)
    integer(len(order), 1, MAX_SECTIONS)
    parts = []
    for n in order:
        candidate = options[integer(n, 1, len(options)) - 1]
        if candidate["status"] != "observed":
            raise ValueError
        if parts and rest_ms:
            parts.append({"rest_ms": rest_ms})
        # Emit an allowlist of practice settings only, with a fresh count and break.
        parts.append({"bpm": candidate["bpm"], "beats": candidate["beats"], "targets": targets})
    return validate({"format": FORMAT, "sections": parts})


def show(report):
    print("区間ごとの練習候補　自分のリズムを振り返るための目安です。")
    if not report["candidates"]:
        print("確認済みのターン区間がありません。")
    for c in report["candidates"]:
        print(f'候補 {c["number"]}　間隔 {c["intervals"]}件')
        if c["status"] == "insufficient_intervals":
            print("  間隔が3件未満のため、候補を作れません。")
            continue
        print("  間隔の中央値 " + milliseconds(c["median_ns"]))
        print("  中央値からのずれ　中央値 " + milliseconds(c["mad_ns"]) +
              "　最大 " + milliseconds(c["max_deviation_ns"]))
        if c["status"] == "out_of_range":
            print("  譜面で指定できる間隔の範囲外です。")
            continue
        delta = c["difference_ns"]
        fit = "中央値と同じ間隔" if delta == 0 else (
            "中央値より " + milliseconds(abs(delta)) + (" 短い" if delta < 0 else " 長い"))
        print(f'  {c["bpm"]} BPM　{c["beats"]}拍ごと　{fit}')


class StoreOnce(argparse.Action):
    """Never drop a selection or setting when a flag occurs twice."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("Supply each chart option only once.")
        setattr(namespace, self.dest, values)


def number(value):
    if not re.fullmatch(r"[0-9]{1,6}", value):
        raise argparse.ArgumentTypeError("Use an integer.")
    return int(value)


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("windows", type=Path)
    parser.add_argument("reference", type=Path)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--text", action="store_true", help="show Japanese candidate summaries")
    output.add_argument("--select", nargs="+", type=number, action=StoreOnce,
                        help="list all candidate numbers in order after a single --select")
    parser.add_argument("--targets", type=number, action=StoreOnce, help="targets per section (default 8)")
    parser.add_argument("--rest-ms", type=number, action=StoreOnce,
                        help="rest between sections (default 2500, 0 omits rests)")
    args = parser.parse_args(argv)
    if not args.select and (args.targets is not None or args.rest_ms is not None):
        parser.error("Specify --select when choosing settings.")
    try:
        report = suggest(args.windows, args.reference)
        if args.text:
            show(report)
        else:
            if args.select:
                report = select(report, args.select, 8 if args.targets is None else args.targets,
                                2500 if args.rest_ms is None else args.rest_ms)
            print(json.dumps(report, allow_nan=False, indent=2))
    except (ValueError, OSError, csv.Error):
        print("Check the reviewed inputs, candidate numbers and chart limits.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
