"""Summarize a private Android screen-off trial and its optional second copy."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sys
import time
from zipfile import ZipFile

import device_report
from private_args import PrivateParser
from session_quality import (PRIMARY, SECOND, accuracy_fields, excess_ms, instant, number,
                             read_csv, read_json, require)
from verify_backup import (MAX_BYTES, READ_ERRORS, Progress, compare, identity,
                           recording, snapshot)
from waveform import LimitError, limit


MIN_DURATION = 1800 * SECOND
MIN_NUMERATOR, MIN_DENOMINATOR = 4, 5


ANCHORS = "time-anchors.csv"
CLOCK_HEADER = ("session_elapsed_ns", "received_utc", "shift_ms")
MAX_ANCHORS = 10_000


def utc_millis(value):
    # Match Instant.toEpochMilli() before subtracting, even before the epoch.
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z", value))
    return (instant(value) - datetime(1970, 1, 1)) // timedelta(milliseconds=1)


def clock_changes(source, deadline):
    """Check the logger's session-wide anchors separately from individual sensor intervals."""
    try:
        with ZipFile(source) as archive:
            limit(time.monotonic() <= deadline)
            if ANCHORS not in archive.namelist():
                return {"status": "missing"}
            size = archive.getinfo(ANCHORS).file_size
            if not size:
                return {"status": "empty"}
            if size > 1024**2:
                return {"status": "too_large"}
            start = read_json(archive, "metadata.json")["start_utc"]
            end = read_json(archive, "end.json")
            duration = number(end["elapsed_ns"])
            declared = end.get("clock_shifts")
            if "clock_shifts" in end:
                require(type(declared) is int and 0 <= declared < 2**31)
            forward = backward = 0
            largest = previous = None
            for index, row in enumerate(read_csv(archive, ANCHORS, CLOCK_HEADER, exact=True)):
                limit(time.monotonic() <= deadline)
                if index >= MAX_ANCHORS:
                    return {"status": "too_large"}
                stamp = number(row["session_elapsed_ns"])
                shift = number(row["shift_ms"])
                require(0 <= stamp <= duration and str(stamp) == row["session_elapsed_ns"]
                        and str(shift) == row["shift_ms"])
                wall = utc_millis(row["received_utc"])
                if index == 0:
                    require(stamp == shift == 0 and row["received_utc"] == start)
                else:
                    require(stamp >= previous and abs(shift) > 1000)
                    require(shift == wall - previous_wall - (stamp - previous) // 1_000_000)
                    if shift > 0:
                        forward += 1
                    else:
                        backward += 1
                    if largest is None or abs(shift) > abs(largest):
                        largest = shift
                previous, previous_wall = stamp, wall
            if previous is None:
                return {"status": "empty"}
            count = forward + backward
            status = "counts_match" if count == declared else "count_mismatch"
            return {"status": "undeclared" if declared is None else status,
                    "count": count, "declared_count": declared, "forward": forward,
                    "backward": backward, "largest_shift_ms": largest}
    except LimitError:
        raise
    except READ_ERRORS:
        return {"status": "invalid"}


def window_rate(window):
    span = window.get("sample_span_ns")
    return (window["count"] - 1) * SECOND / span if span else None


def interval_detail(quality):
    """Reuse the measurement windows. Device evidence covers only the first longest one."""
    for index, interval in enumerate(quality["screen_segments"]):
        segment = interval["segment"]
        streams = {}
        for name in PRIMARY:
            item = quality["streams"].get(name)
            if item is None:
                continue
            window = item["screen_off"][index]
            state = item["segments"][segment]["state"] if segment is not None else "unknown"
            if state == "observed":
                if {"clock_inconsistent", "non_increasing_time", "sample_during_pause"}.intersection(item["issues"]):
                    state = "inconsistent"
                elif not window["count"]:
                    state = "empty"
            streams[name] = {
                "state": state, "samples": window["count"],
                **accuracy_fields(window.get("accuracy_counts")),
                "measured_hz": window_rate(window) if state == "observed" else None,
                "max_gap_ns": window["max_gap_including_edges_ns"] if state == "observed" else None,
                "receipt_delay": window["receipt_delay"] if state == "observed" else None,
            }
        yield dict(interval, streams=streams)


def stream_detail(item, requested):
    windows = item["screen_off"]
    window = max(windows, key=lambda w: w["duration_ns"], default={})
    span = window.get("sample_span_ns")
    measured = window_rate(window)
    rates = {segment["requested_hz"] for segment in item["segments"]}
    stable = requested in (25, 50, 100) and rates == {requested}
    ratio = measured / requested if measured is not None and stable and not item["issues"] else None
    return {
        "samples": window.get("count"), "measured_hz": measured,
        **accuracy_fields(window.get("accuracy_counts")),
        "max_gap_ns": window.get("max_gap_including_edges_ns"),
        "within_gap_limit": window.get("within_gap_limit"),
        "requested_hz": requested if stable else None,
        "sample_span_ns": span, "fraction_of_request": ratio,
        "receipt_delay": item.get("screen_receipt_delay"),
        **({"delay_distribution": item["screen_delay_distribution"]}
           if "screen_delay_distribution" in item else {}),
        **({"early_receipts": item["screen_early_receipts"]} if "screen_early_receipts" in item else {}),
        "whole_session_early_receipts": item["early_receipts"],
        "whole_session_outside_times": item["outside_times"],
        "whole_session_issues": item["issues"],
    }


def screen_detail(quality):
    streams = {name: stream_detail(item, quality["requested_hz"])
               for name, item in quality["streams"].items()}
    reasons = set(quality["issues"])
    if quality["longest_screen_off_ns"] < MIN_DURATION:
        reasons.add("need_30_minutes")
    low, unknown = [], []
    for name in PRIMARY:
        item = streams.get(name)
        if not item or item["fraction_of_request"] is None:
            unknown.append(name)
        # Compare integer counts and nanoseconds. A rounded 40 Hz can be below 80% of 50 Hz.
        elif ((item["samples"] - 1) * SECOND * MIN_DENOMINATOR
              < item["sample_span_ns"] * item["requested_hz"] * MIN_NUMERATOR):
            low.append(name)
    if low:
        reasons.add("low_primary_rate")
    if unknown:
        reasons.add("unknown_primary_rate")
    if any(state == "failed" for state in quality["inactive"].values()):
        reasons.add("registration_failed")
    if quality["screen_off_status"] != "within_gap_limit":
        reasons.add("coverage_needs_review")
    return {
        "longest_ns": quality["longest_screen_off_ns"], "gap_limit_ns": quality["gap_limit_ns"],
        "minimum_ns": MIN_DURATION, "minimum_primary_fraction": MIN_NUMERATOR / MIN_DENOMINATOR,
        "low_rate": low, "unknown_rate": unknown, "inactive": quality["inactive"],
        "unselected": quality["unselected"], "streams": streams, "reasons": sorted(reasons),
    }


def device_detail(source, screen):
    try:
        info = device_report.inspect(source, include_screen=screen is not None)
    except LimitError:
        raise
    except READ_ERRORS:
        return {"status": "unverified"}
    if info["status"] != "recorded":
        return {"status": info["status"]}
    thermal = info.get("thermal_status", {})
    battery = info.get("battery_percent", {})
    level = thermal.get("highest")
    unsupported = thermal.get("unsupported", 0)
    if unsupported and unsupported == info["observations"]:
        level = "unsupported"
    if screen is not None:
        snapshots = info["screen_intervals"]
        if screen["longest_ns"]:
            # Compare interactive state with the same first longest interval used for rates.
            require(snapshots)
            longest = max(snapshots, key=lambda item: item["duration_ns"])
            require(longest["duration_ns"] == screen["longest_ns"])
            screen["device_observation"] = longest["device_observation"]
        if "intervals" in screen:
            require(len(snapshots) == len(screen["intervals"]))
            for item, snapshot in zip(screen["intervals"], snapshots):
                require(item["duration_ns"] == snapshot["duration_ns"])
                item["power_save"] = snapshot["power_save"]
                if "power_connected" in snapshot:
                    item["power_connected"] = snapshot["power_connected"]
    return {
        "status": info["status"], "observations": info["observations"],
        "battery_change_points": battery.get("change"), "peak_thermal": level,
        **({"power_connected": info["power_connected"]} if "power_connected" in info else {}),
        "unsupported_readings": unsupported, "issues": info["issues"],
    }


def trial(path, copy=None, verbose=False, *, intervals=False, delay_distribution=False, early_receipts=False):
    progress = Progress(verbose)
    require(path.is_file())
    with path.open("rb") as source:
        before = snapshot(path, source)
        limit(before.st_size <= MAX_BYTES)
        transfer = {}
        captured = recording(source, progress, transfer, include_android_quality=True,
                             delay_distribution=delay_distribution, early_receipts=early_receipts)
        require(transfer["platform"] == "android" and not captured.get("motion_only"))
        report = {
            "method": "screen-check-v1", "archive": transfer["archive"]["status"],
            "recording": captured["status"], "end": captured["reason"],
            "stop_source": captured["stop_source"],
            "recording_problems": captured.get("problems", []),
            "timing_warnings": captured.get("quality_warnings", []),
        }
        if "quality" in captured:
            report["screen_off"] = screen_detail(captured["quality"])
            if intervals:
                report["screen_off"]["intervals"] = list(interval_detail(captured["quality"]))
        report["clock_changes"] = clock_changes(source, progress.deadline)
        screen = report.get("screen_off")
        report["device"] = device_detail(source, screen)
        if screen is not None:
            observed = screen.setdefault("device_observation", "unknown")
            if observed != "observed":
                screen["reasons"].append("screen_" + observed)
        report["copy"] = {"status": "not_requested"}
        if copy is not None:
            try:
                report["copy"] = compare(source, before, copy, progress)
            except LimitError:
                raise
            except READ_ERRORS:
                report["copy"] = {"status": "unverified"}
        require(identity(snapshot(path, source)) == identity(before))
        progress.check("Finished", 1)

    attention = []
    if captured["status"] != "counts_match":
        attention.append("recording")
    if "screen_off" not in report or report["screen_off"]["reasons"]:
        attention.append("screen_off")
    device = report["device"]
    if (device["status"] != "recorded" or device["issues"] or
            device["battery_change_points"] is None or device["peak_thermal"] != "none" or
            device["unsupported_readings"]):
        attention.append("device")
    if report["copy"] != {"status": "identical", "filesystem": "different"}:
        attention.append("copy")
    report["needs_review"] = attention
    return report


SECTIONS = {"recording": "終了状態・件数", "screen_off": "消灯中の測定",
            "device": "端末状態", "copy": "コピー"}
COPY_STATUS = {
    "not_requested": "未指定", "same_file": "原本と同じファイル",
    "identical": "内容は一致", "different": "内容が不一致", "unverified": "確認できません",
}
THERMAL = {"none": "制限の報告なし", "unsupported": "非対応", "light": "軽度", "moderate": "中程度",
           "severe": "重度", "critical": "重大", "emergency": "緊急", "shutdown": "停止"}
RECORDING = {"counts_match": "件数一致", "review": "件数や構成を要確認", "interrupted": "中断"}
STOP_SOURCE = {
    "app": "アプリ内の「記録を終了」", "notification_action": "通知の「記録を終了」",
    "notification_delete": "通知の削除を検知", "missing": "記録なし",
    "not_applicable": "対象外", "inconsistent": "終了理由または記録設定と不一致",
    "unrecognized": "形式または値が不明",
}


CLOCK_STATUS = {
    "counts_match": "終了時の件数と一致", "count_mismatch": "終了時の件数と不一致",
    "undeclared": "終了時の件数なし", "missing": "対応表なし", "empty": "基準行なし",
    "invalid": "記録の形式または内容に不整合", "too_large": "集計上限を超過",
}


def show_clock(changes):
    status = CLOCK_STATUS[changes["status"]]
    if "count" not in changes:
        print(f"端末時計のずれ（参考）　件数不明（{status}）")
        return
    largest = changes["largest_shift_ms"]
    detail = f"　最大 {largest:+d} ms" if largest is not None else ""
    if changes["status"] == "count_mismatch":
        status += f"、終了時は{changes['declared_count']}件"
    print(f"端末時計のずれ（参考）　全体で{changes['count']}件"
          f"（進み{changes['forward']}件、遅れ{changes['backward']}件）{detail}　{status}")


def show_outside_times(outside):
    missing_end = outside["after_end"] is None
    if not outside["rows"] and not missing_end:
        return
    if missing_end:
        print("　記録全体　終了時刻が不明のため、開始前の行だけを確認しました。")
    else:
        print(f"　記録全体の範囲外　{outside['rows']}行")
    for key, label in (("before_start", "開始前"), ("after_end", "終了後")):
        side = outside[key]
        if side is None or (not missing_end and not any(v["count"] for v in side.values())):
            continue
        parts = [f"{outside['rows']}行"] if missing_end else []
        for kind, title in (("measurement", "測定"), ("receipt", "受信")):
            entry = side[kind]
            maximum = f"（最大{excess_ms(entry['max_ns'])} ms）" if entry["count"] else ""
            parts.append(f"{title}{entry['count']}件{maximum}")
        print(f"　　{label}　" + "　".join(parts))


def show_delay(delay):
    ns = delay["maximum_ns"]
    maximum = "不明" if ns is None else f"{ns / 1e6:.6f}".rstrip("0").rstrip(".") + " ms"
    reference = delay["reference_ns"] // 1_000_000
    print(f"　消灯中の受信遅れ（参考）　最大 {maximum}　{reference} ms超 {delay['above_reference']}件"
          f"　受信先行 {delay['early']}件")


def show_early_receipts(samples, early):
    print(f"　最長の消灯区間　測定 {samples:,}件　受信時刻が測定時刻より早い行 {early['samples']:,}件")
    if not early["samples"]:
        print("　該当する行がないため、時間差の分布はありません。")
        return
    limit = excess_ms(early["limit_us"] * 1000)
    step = excess_ms(early["step_us"] * 1000)
    print(f"　受信時刻が早い行の時間差　最大 {excess_ms(early['maximum_ns'])} ms　"
          f"{limit} ms超 {early['above_limit']:,}件")
    parts = []
    for percent in (50, 95, 99):
        us = early["upper_us"][f"p{percent}"]
        bound = f"{excess_ms(us * 1000)} ms以内" if us is not None else f"{limit} ms超"
        parts.append(f"{percent}%点は{bound}")
    print("　" + "　".join(parts) + f"（{step} ms単位で切り上げ）")


def show_distribution(distribution):
    print(f"　最長消灯中の受信遅れ　対象 {distribution['samples']}件"
          f"　受信先行 {distribution['excluded_early']}件を除外")
    if not distribution["samples"]:
        print("　対象がないため分布は不明です。")
        return
    bounds = distribution["upper_ms"]
    limit = distribution["limit_ms"]
    parts = []
    for percent in (50, 95, 99):
        ms = bounds[f"p{percent}"]
        parts.append(f"{percent}%が{ms} ms以内" if ms is not None else f"{percent}%点は{limit} ms超")
    print("　" + "　".join(parts) + "（1 ms単位で切り上げ）")


def show_power(counts, prefix):
    if sum(counts.values()):
        detail = f'接続あり{counts["connected"]}件　なし{counts["disconnected"]}件　不明{counts["unknown"]}件'
    else:
        detail = "観測なし"
    print(f"{prefix}外部電源　{detail}")


def show_accuracy(item):
    counts = item.get("accuracy_counts")
    if not counts:
        return
    levels = {"no_contact": "接触なし", "unreliable": "信頼性なし", "low": "低", "medium": "中",
              "high": "高", "blank": "空欄", "unknown": "不明"}
    detail = "、".join(f"{label} {counts[key]}件" for key, label in levels.items() if key in counts)
    caution = "　注意" if counts.keys() - {"high", "medium"} else ""
    print(f"　センサーの申告精度（参考）　{detail}{caution}")


def show_intervals(intervals):
    print("消灯区間ごとの測定（参考）")
    if not intervals:
        print("確認できる消灯区間がありません。")
        return
    if "power_save" in intervals[0]:
        print("省電力モードの欄には、各状態を観測した回数を表示します。切り替え時刻や継続時間は分かりません。")
    labels = {"accelerometer": "加速度", "gyroscope": "角速度"}
    reasons = {"registration_failed": "再登録失敗", "inconsistent": "時刻や登録に矛盾あり",
               "unknown": "記録設定が不明", "empty": "測定なし"}
    for index, item in enumerate(intervals, 1):
        segment = item["segment"]
        phase = "記録区間不明" if segment is None else ("開始後" if segment == 0 else f"再開{segment}回目")
        setting = f'{item["requested_hz"]} Hz' if item["requested_hz"] else "不明"
        print(f'消灯{index}　{item["duration_ns"] / SECOND:.3f} 秒　{phase}　指定 {setting}')
        if "power_save" in item:
            counts = item["power_save"]
            detail = (f'オン{counts["on"]}件　オフ{counts["off"]}件　不明{counts["unknown"]}件'
                      if sum(counts.values()) else "観測なし")
            print(f"　省電力モード　{detail}")
        if "power_connected" in item:
            show_power(item["power_connected"], "　")
        for name, label in labels.items():
            stream = item["streams"].get(name)
            if stream is None:
                print(f"　{label}　記録対象外")
                continue
            summary = f'　{label}　{stream["samples"]}件'
            if stream["state"] != "observed":
                print(summary, reasons[stream["state"]])
                show_accuracy(stream)
                continue
            measured = stream["measured_hz"]
            rate = f"{measured:.8g} Hz" if measured is not None else "不明"
            print(f'{summary}　実測 {rate}　最大間隔 {stream["max_gap_ns"] / 1e6:.2f} ms（端を含む）')
            show_delay(stream["receipt_delay"])
            show_accuracy(stream)


def show(report):
    attention = "、".join(SECTIONS[key] for key in report["needs_review"])
    print(f"要確認　{attention}" if attention else "集計上の要確認項目はありません")
    print("ZIPのCRCを確認済み　" + RECORDING[report["recording"]])
    print("終了操作（参考）　" + STOP_SOURCE[report["stop_source"]])
    if "missing_evidence" in report["recording_problems"]:
        print("終了時の集計または確認用ファイルが不足しています。")
    if "utc_clock_shift" in report["timing_warnings"]:
        print("端末の時計と経過時間にずれがあります。")
    show_clock(report["clock_changes"])
    copy = report["copy"]
    where = {"same": "同じファイルシステム", "different": "別のファイルシステム"}
    print("コピー　" + COPY_STATUS[copy["status"]], where.get(copy.get("filesystem"), ""))
    print("別の機器にコピーできたかは保存先で確認してください。")
    screen = report.get("screen_off")
    if screen:
        duration = screen["longest_ns"]
        label = "30分以上" if duration >= MIN_DURATION else "30分未満"
        print(f"最長の連続消灯　{duration // SECOND} 秒（{label}）")
        if screen["device_observation"] == "conflict":
            print("消灯区間に端末が操作可能だった記録があります。")
        elif screen["device_observation"] == "unknown":
            print("端末状態の記録からは消灯を確認できません。")
        if any("accuracy_counts" in item for item in screen["streams"].values()):
            print("申告精度は測定ごとに集計します。消灯試験の判定には使いません。")
        print("センサー　実測 / 指定　最大間隔（端を含む）　全体の受信先行")
        for name, item in screen["streams"].items():
            measured = item["measured_hz"]
            requested = item["requested_hz"]
            gap = item["max_gap_ns"]
            rate = f"{measured:.8g} / {requested or '不明'} Hz" if measured is not None else "不明"
            longest = f"{gap / 1e6:.2f} ms" if gap is not None else "不明"
            detail = ""
            if name in screen["low_rate"]:
                threshold = requested * MIN_NUMERATOR // MIN_DENOMINATOR
                if float(f"{measured:.8g}") >= threshold:
                    rate = f"{threshold}未満 / {requested} Hz"
                detail = "　指定の8割未満"
            elif name in screen["unknown_rate"]:
                detail = "　頻度比は不明"
            if item["within_gap_limit"] is False:
                detail += "　250 ms超または受信なし"
            print(f"{name}　{rate}　{longest}　{item['whole_session_early_receipts']}件{detail}")
            delay = item.get("receipt_delay")
            if delay is not None:
                show_delay(delay)
            if "delay_distribution" in item:
                show_distribution(item["delay_distribution"])
            if "early_receipts" in item:
                show_early_receipts(item["samples"], item["early_receipts"])
            show_accuracy(item)
            show_outside_times(item["whole_session_outside_times"])
        for name, state in screen["inactive"].items():
            print(name, "非対応" if state == "unsupported" else "登録失敗")
        for name in screen["unknown_rate"]:
            if name not in screen["streams"] and name not in screen["inactive"]:
                print(name, "対象に含まれていません")
        if "intervals" in screen:
            show_intervals(screen["intervals"])
    else:
        print("消灯中の測定を確認できません。中断した記録は原本を残してください。")
    device = report["device"]
    change = device.get("battery_change_points")
    level = THERMAL.get(device.get("peak_thermal"), "不明")
    battery = f"{change:+d}ポイント" if change is not None else "不明"
    print(f"記録全体の端末状態　電池残量の変化 {battery}　熱状態 {level}")
    if "power_connected" in device:
        show_power(device["power_connected"], "記録全体の")
        print("接続の観測件数です。観測の合間の変化や充電量は分かりません。")
    if report["timing_warnings"] or device.get("issues") or report["recording_problems"]:
        print("警告の詳細は --json で確認してください。")


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="Android standard ZIP for the indoor screen-off trial")
    parser.add_argument("--copy", type=Path, help="Existing second copy to compare")
    parser.add_argument("--progress", action="store_true")
    parser.add_argument("--intervals", action="store_true", help="Show primary measurements, delivery and available power observations for each screen-off interval")
    parser.add_argument("--delay-distribution", action="store_true",
                        help="Show 50th, 95th and 99th percentile delivery bounds for acceleration and "
                             "angular velocity in the first longest screen-off interval")
    parser.add_argument("--early-receipts", action="store_true",
                        help="Show how far receipt timestamps precede measurements for acceleration and "
                             "angular velocity in the first longest screen-off interval")
    parser.add_argument("--json", action="store_true", help="Print a machine-readable summary")
    args = parser.parse_args(argv)
    try:
        report = trial(args.archive, args.copy, args.progress, intervals=args.intervals,
                       delay_distribution=args.delay_distribution, early_receipts=args.early_receipts)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
        else:
            show(report)
        return 1 if report["needs_review"] else 0
    except KeyboardInterrupt:
        print("確認を中止しました。", file=sys.stderr)
        return 130
    except READ_ERRORS:
        print("確認できませんでした。Androidの標準ZIPと保存先を確認してください。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
