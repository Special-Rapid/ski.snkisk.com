"""Plot one page of a scored practice section, in target order, without recording times."""
from judge_rhythm import BANDS
from review_rhythm import milliseconds
from waveform_svg import INK, MUTE, RULE, label


PAGE_SIZE = 12
ROW = 54
ZERO = 495
SCALE = 16
MINT = "#77f4d7"
PALETTE = {
    "PERFECT": "#00675f", "GREAT": "#2058a1", "GOOD": "#924900",
    "MISS": "#ab3524", "UNKNOWN": MUTE, "SKIP": MUTE,
}


def pages(part):
    if part["status"] == "rest":
        return 1
    return (len(part["judgements"]) + PAGE_SIZE - 1) // PAGE_SIZE


def box(x, y, width, height, color):
    return f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{color}"/>'


def summary(part):
    score = part["score_percent"]
    values = (
        ("区間の得点", "採点対象なし" if score is None else f"{score:g} 点"),
        ("最大コンボ", f'{part["max_combo"]} 回'),
        ("採点した目標", f'{part["scored"]} / {len(part["judgements"])} 回'),
        ("判定に使わなかった切り替え", f'{part["unmatched_transitions"]} 回'),
    )
    for x, (name, value) in zip((48, 342, 624, 920), values):
        yield label(x, 169, name, 18, MUTE)
        yield label(x, 215, value, 32, INK, 700)


def axis():
    yield label(48, 301, "目標", 18, MUTE)
    yield label(875, 301, "判定", 18, MUTE)
    yield label(1056, 301, "ずれ・理由", 18, MUTE)
    yield label(ZERO, 263, "目標間隔に対するずれ", 18, INK, 700, "middle")
    yield label(175, 263, "← 早い", 18, MUTE)
    yield label(815, 263, "遅い →", 18, MUTE, 400, "end")
    for value in (-20, -10, -5, 0, 5, 10, 20):
        yield label(ZERO + SCALE * value, 301, f"{abs(value)}%", 16, MUTE, 400, "middle")


def plot_row(i, center, item, step, detail):
    grade, error = item["grade"], item["error_ns"]
    color = PALETTE[grade]
    yield box(48, center - ROW // 2, 1264, 1, RULE)
    yield label(48, center + 7, f"{i:02}", 20, MUTE, 700)
    yield label(875, center + 7, grade, 20, color, 700)
    yield label(1056, center + 7, detail, 19, INK)
    if error is None:
        return
    middle = center - 18
    for band, fill in (("GOOD", "#f7f1df"), ("GREAT", "#e5eff9"), ("PERFECT", "#d7f3eb")):
        half = SCALE * BANDS[band]
        yield box(ZERO - half, middle, half * 2, 36, fill)
    yield box(ZERO - 1, middle, 2, 36, "#658182")
    offset = error * 100 / step * SCALE
    if offset:
        yield box(ZERO + min(offset, 0), center - 2, abs(offset), 4, color)
    yield (f'<circle cx="{ZERO + offset:.4f}" cy="{center}" r="9" fill="{color}" '
           'stroke="#ffffff" stroke-width="2"/>')


def render(spec, part, page, step, detail):
    """The CLI validates both one-based indices and supplies the computed result directly."""
    start = page * PAGE_SIZE
    hits = part.get("judgements", [])[start:start + PAGE_SIZE]
    height = 421 + ROW * len(hits)
    title = f'区間 {part["section"]}　' + ("切り替えのタイミング" if hits else "休止")
    page_label = f'ページ {page + 1} / {pages(part)}'
    if hits:
        page_label += f"　目標 {start + 1}〜{start + len(hits)} 回目"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xml:lang="ja" width="1360" height="{height}" '
        f'viewBox="0 0 1360 {height}">',
        f'<title>{title}　{page_label}</title>',
        '<desc>仮のリズム判定。上部の集計は区間全体です。スキー技術は評価しません。</desc>',
        '<g font-family="Hiragino Sans, Noto Sans CJK JP, sans-serif">',
        box(0, 0, 1360, height, "#ffffff"),
        box(0, 0, 1360, 124, INK),
        box(0, 0, 10, 124, MINT),
        label(48, 42, "SKI MOTION    /    仮のリズム判定", 18, MINT, 700),
        label(48, 92, title, 34, "#ffffff", 700),
        label(1312, 42, page_label, 18, "#ffffff", 400, "end"),
    ]
    if not hits:
        pause = milliseconds(spec["rest_ms"] * 1_000_000)
        out.extend([
            label(48, 217, f"休止時間　{pause}", 30, INK, 700),
            label(48, 270, "この区間には目標がありません。得点とコンボの対象外です。", 22),
        ])
    else:
        settings = f'{spec["bpm"]} BPM　{spec["beats"]}拍ごと　目標間隔 {milliseconds(step)}'
        out.append(label(1312, 91, settings, 21, "#ffffff", 700, "end"))
        out.extend(summary(part))
        out.extend(axis())
        for j, item in enumerate(hits):
            out.extend(plot_row(start + j + 1, 340 + ROW * j, item, step, detail(item)))
        out.append(label(48, height - 61,
                         "図は目標番号順です。上の集計は区間全体です。判定には丸める前の値を使います。", 17, MUTE))
    out.extend([
        box(48, height - 98, 1264, 1, RULE),
        label(48, height - 26, "MISS は0点です。UNKNOWN と SKIP は採点対象外です。", 17, MUTE),
        label(1312, height - 26, "スキーの技術は評価しません。", 17, MUTE, 400, "end"),
        "</g></svg>",
    ])
    return "\n".join(out)
