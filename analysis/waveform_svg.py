"""Render fixed labels and numeric device-axis values in a self-contained SVG."""
from html import escape
import math

from session_quality import SECOND


NAMES = {
    "relative-altitude": "初回からの相対高度", "pressure": "気圧", "gravity": "重力", "accelerometer": "加速度", "linear-acceleration": "線形加速度",
    "gyroscope": "角速度（生ジャイロ）", "rotation-rate": "角速度（処理済み）",
    "accelerometer-uncalibrated": "未校正の加速度", "gyroscope-uncalibrated": "未校正の角速度",
    "magnetometer": "磁場", "magnetometer-uncalibrated": "未校正の磁場",
    "accelerometer-uncalibrated-bias": "加速度の推定バイアス",
    "gyroscope-uncalibrated-bias": "角速度の推定ドリフト",
    "magnetometer-uncalibrated-bias": "磁場の推定オフセット",
    "geomagnetic-rotation-vector": "相対姿勢（地磁気回転ベクトル）",
    "rotation-vector": "相対姿勢（回転ベクトル）",
    "game-rotation-vector": "相対姿勢（ゲーム回転ベクトル）", "attitude": "相対姿勢",
}
UNITS = {"m": "m", "hPa": "hPa", "uT": "µT", "m/s^2": "m/s²", "rad/s": "rad/s", "relative_xyzw": "xyzw"}
COLORS = ("#006b70", "#305cba", "#ac441f", "#713d99")
INK, MUTE, RULE = "#132d43", "#415b70", "#d9e3eb"
LEFT, SPAN, LANE = 130, 1092, 70


def label(x, y, value, size=16, color=INK, weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>')


def scale(axis):
    maximum = max(max(abs(c.low[1]), abs(c.high[1])) for c in axis)
    maximum = max(maximum, 0.01)
    step = 10 ** (math.floor(math.log10(maximum)) - 1)
    return math.ceil(maximum / step) * step


def pressure_scale(axis):
    """Fit the visible absolute pressure, with room for labels even on a flat trace."""
    low = min(c.low[1] for c in axis)
    high = max(c.high[1] for c in axis)
    center = (low + high) / 2
    extent = max((high - low) * 0.55, 0.005, abs(center) * 1e-6)
    return center, extent


def pressure_label(value):
    text = f"{value:.3f}" if abs(value) < 10000 else f"{value:.7g}"
    return "0.000" if text == "-0.000" else text


def signal(axis, mid, extent, start, span, color, center=0):
    """A new M command starts every continuous piece. Singletons need a visible dot."""
    commands = []
    points = 0
    for column in axis:
        if column.cut:
            if points == 1:
                commands.append("l0 0")
            points = 0
        for t, value in column.points():
            x = LEFT + SPAN * (t - start) / span
            y = mid - (LANE / 2 - 9) * (value - center) / extent
            commands.append(f'{"L" if points else "M"}{x:.3f} {y:.3f}')
            points += 1
    if points == 1:
        commands.append("l0 0")
    return (f'<path stroke="{color}" stroke-width="1.8" fill="none" '
            f'stroke-linecap="round" stroke-linejoin="round" d="{" ".join(commands)}"/>')


def tick_labels(start, end):
    span = end - start
    unit, suffix = (SECOND, "s") if span >= SECOND else (
        (1_000_000, "ms") if span >= 1_000_000 else (1, "ns"))
    # A subsecond window late in a long session can have 14-digit nanosecond labels.
    ticks = min(3 if unit != SECOND else 6, span)
    for i in range(ticks + 1):
        offset = round(span * i / ticks)
        value = (start + offset) / unit
        x = LEFT + SPAN * offset / span
        digits = 0 if unit == 1 or span >= SECOND * 900 else 1 if span >= SECOND * 60 else 3
        text = f"{value:.{digits}f}"
        if digits:
            text = text.rstrip("0").rstrip(".")
        yield round(x, 3), f"{text} {suffix}"


def render(report, traces):
    start, end = report["start_ns"], report["end_ns"]
    ticks = tuple(tick_labels(start, end))
    channels = list(traces.items())
    height = 148 + sum(128 + LANE * max(1, len(t.columns)) for _, t in channels) + 68
    delay_note = "受信の遅れは同じフォルダーの summary.json で確認できます。"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="{height}" '
        f'viewBox="0 0 1280 {height}" role="img" aria-labelledby="title desc" xml:lang="ja">',
        '<title id="title">Ski Motion センサー波形</title>',
        '<desc id="desc">選択したセンサーの測定値です。横軸は記録開始からの経過時間です。'
        f'測定間隔は記録全体で集計します。{delay_note}</desc>',
        f'<rect width="1280" height="{height}" fill="#f4f8fa"/>',
        '<g font-family="Hiragino Sans, Noto Sans CJK JP, sans-serif">',
        label(44, 42, "SKI MOTION", 18, COLORS[0], 700),
        label(44, 92, "センサー波形", 34, INK, 700),
        label(44, 124, "横軸は記録開始からの経過時間です。縦軸の目盛りは各グラフで異なります。", 16, MUTE),
        label(1230, 44, report["platform"], 19, MUTE, 600, "end"),
        label(1230, 90, f"{ticks[0][1]}  –  {ticks[-1][1]}", 25, INK, 600, "end"),
        label(1230, 124, "時刻・欠測の確認が必要です" if report["review"] else "表示範囲内の測定値",
              16, COLORS[2] if report["review"] else MUTE, 500, "end")
    ]
    top = 148
    for name, trace in channels:
        chart = top + 68
        bottom = chart + LANE * max(1, len(trace.columns))
        threshold = "10 秒" if "reference_elapsed_ns" in report else "250 ms"
        if trace.bias:
            stats = f"推定値あり {trace.samples:,} 件　　推定値なし {trace.unavailable:,} 件"
        else:
            stats = (f"{trace.samples:,} 件　　測定間隔 {threshold}超 {trace.gaps:,} 回"
                     f"　　欠番 {trace.missing:,} 件　　受信先行 {trace.early:,} 件")
        if trace.flagged:
            stats += f"　　元の時刻警告 {trace.flagged:,} 件"
        warning = trace.flagged or trace.gaps or trace.missing or trace.early or trace.unavailable or not trace.in_view
        out.extend([
            f'<rect x="24" y="{top}" width="1232" height="{bottom - top + 44}" fill="#fff"/>',
            label(44, top + 29, NAMES[name] + "   " + UNITS[trace.unit], 22, INK, 600),
            label(1230, top + 29, f"表示区間 {trace.in_view:,} 件", 16,
                  MUTE if trace.in_view else COLORS[2], 500, "end"),
            label(44, top + 53, "記録全体 " + stats, 15, COLORS[2] if warning else MUTE, 500),
        ])
        for a, b in report["visible_pauses_ns"]:
            x = LEFT + SPAN * (a - start) / (end - start)
            width = SPAN * (b - a) / (end - start)
            out.append(f'<rect x="{x:.3f}" y="{chart}" width="{max(1, width):.3f}" '
                       f'height="{bottom - chart}" fill="#e2e9ee"><title>一時停止</title></rect>')
            if width >= 90 and trace.columns:
                out.append(label(round(x + width / 2, 3), chart + 23, "一時停止", 14, MUTE, 500, "middle"))
        if not trace.columns:
            message = "この時間帯には推定値がありません" if trace.bias else "この時間帯には測定値がありません"
            out.append(label(LEFT, chart + 42, message, 18, COLORS[2]))
        for x, text in ticks:
            out.append(f'<path d="M{x} {chart}V{bottom}" stroke="{RULE}"/>')
            out.append(label(x, bottom + 25, text, 14, MUTE, 400, "end" if x == LEFT + SPAN else "middle"))
        if trace.columns and (trace.flagged or trace.gaps or trace.missing or trace.unavailable):
            markers = []
            for column in trace.columns[0]:
                if column.warning:
                    x = LEFT + SPAN * (column.first[0] - start) / (end - start)
                    markers.append(f"M{x:.3f} {chart}V{bottom}")
            if markers:
                out.append(f'<path d="{" ".join(markers)}" stroke="#a14412" stroke-dasharray="3 4"/>')
        for i, axis in enumerate(trace.columns):
            mid = chart + LANE * i + LANE // 2
            color = COLORS[i]
            if name in ("pressure", "relative-altitude"):
                center, extent = pressure_scale(axis)
                for index in (-1, 0, 1):
                    y = mid - index * (LANE // 2 - 9)
                    value = pressure_label(center + index * extent)
                    out.append(label(LEFT - 10, y + 5, value, 13, color if index else MUTE, 500, "end"))
                    out.append(f'<path d="M{LEFT} {y}h{SPAN}" stroke="{RULE}"/>')
                out.append(signal(axis, mid, extent, start, end - start, color, center))
                continue
            extent = scale(axis)
            out.extend([
                label(48, mid - 1, "XYZW"[i], 18, color, 700),
                label(48, mid + 20, f"±{extent:.3g}", 13, MUTE),
                f'<path d="M{LEFT} {mid}h{SPAN}" stroke="#bfceda" stroke-dasharray="4 4"/>',
                signal(axis, mid, extent, start, end - start, color),
            ])
        top = bottom + 60
    note = ("灰色の帯は一時停止、オレンジの縦線は欠測か欠番です。" if report["visible_pauses_ns"]
            else "欠測区間は補間していません。")
    out.append(label(44, height - 49, delay_note, 16, MUTE))
    out.append(label(44, height - 22, note + "動作の特徴を含むため、非公開で保管してください。", 16, MUTE))
    out.append("</g></svg>")
    return "\n".join(out) + "\n"
