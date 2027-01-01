"""Generate two views of one synthetic motion, with reference marks. No recording is read."""
import io
import json
import math
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo

import android_motion
from motion_zip import FIXED_DATE
from prepare_review import binding, INTERVALS, MARKS
from private_args import PrivateParser
from replay import ANDROID, ELAPSED, G, IOS, SECOND
from turn_candidates import table


HZ = 50
SECONDS = 12
FRAMES = HZ * SECONDS
# Fixed example identifiers. Repeating the exercise does not create an independent recording.
ANDROID_ID = "00000000-0000-4000-8000-000000000004"
IPHONE_ID = "00000000-0000-4000-8000-000000000002"


def motion(index, iphone):
    """Face up, rotating about Z. Angular velocity is the derivative of the angle."""
    phase = math.pi * index / HZ
    half_angle = 0.6 / math.pi * math.sin(phase)
    return {
        "attitude" if iphone else "game-rotation-vector": (0, 0, math.sin(half_angle), math.cos(half_angle)),
        "rotation-rate" if iphone else "gyroscope": (0, 0, 1.2 * math.cos(phase)),
        "gravity": (0, 0, -1 if iphone else G),
        "linear-acceleration": (0, 0, 0),
    }


def archive(iphone):
    key = IPHONE_ID if iphone else ANDROID_ID
    columns = tuple(c for c in android_motion.COLUMNS if not iphone or c != "accuracy")
    streams = {name: [] for name in motion(0, iphone)}
    for i in range(FRAMES):
        measured = i * SECOND // HZ
        received = measured + (2 if iphone else 4) * 1_000_000
        for name, values in motion(i, iphone).items():
            row = [key, name, i + 1, measured, received]
            if not iphone:
                row.append(3)
            row.extend(("ok", " ".join(str(round(v, 9)) for v in values)))
            streams[name].append(row)

    meta = dict(schema=2 if iphone else 4, session_id=key, source=IOS if iphone else ANDROID,
                clock=ELAPSED, start_ns="0", requested_hz=HZ)
    end = dict(reason="stopped", elapsed_ns=str(SECONDS * SECOND), samples=len(streams) * FRAMES)
    if iphone:
        meta.update(attitude_frame="xArbitraryZVertical", attitude_direction="unknown")
        end.update(frames=FRAMES, excluded_before_start=0, timing_warnings=0)
    else:
        end.update(stream_counts={name: FRAMES for name in streams}, pause_count=0, paused_ns="0",
                   rate_changes=0, final_requested_hz=HZ)

    data = io.BytesIO()
    with ZipFile(data, "w") as output:
        output.writestr(ZipInfo("metadata.json", FIXED_DATE), json.dumps(meta))
        output.writestr(ZipInfo("end.json", FIXED_DATE), json.dumps(end))
        states = {name: "active" for name in streams}
        output.writestr(ZipInfo("sensor-capabilities.json", FIXED_DATE), json.dumps(states))
        if not iphone:
            output.writestr(ZipInfo("events.csv", FIXED_DATE), "session_elapsed_ns,event\n")
        for name, rows in streams.items():
            output.writestr(ZipInfo(name + ".csv", FIXED_DATE), table(columns, rows))
    return data


def write(path, content):
    with path.open("xb") as target:
        target.write(content)


def generate(output):
    # cos(pi * t) changes sign at every half-integer. Omit the two reversals in [5, 7).
    marks = [(s + 0.5, "left" if s % 2 else "right") for s in range(SECONDS) if not 5 <= s < 7]
    intervals = [(0, 5, "turns", 5), (5, 7, "safety", ""), (7, SECONDS, "turns", 5)]
    output.mkdir(mode=0o700)
    for name in ("android", "iphone"):
        data = archive(name == "iphone")
        write(output / f"{name}-example.zip", data.getvalue())
        review = output / f"{name}-review"
        review.mkdir(mode=0o700)
        write(review / "source.txt", binding(data, float("inf"), None).encode())
        write(review / "intervals.csv", table(INTERVALS, intervals).encode())
        write(review / "marks.csv", table(MARKS, marks).encode())

    summary = dict(synthetic=True, duration_s=SECONDS, samples_per_stream=FRAMES,
                   reference_events=len(marks), safety_s=2)
    write(output / "summary.json", (json.dumps(summary) + "\n").encode())
    return summary


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True, help="A new directory under an existing parent")
    args = parser.parse_args(argv)
    try:
        result = generate(args.output)
    except (OSError, ValueError):
        print("Cannot create the example. Choose a new directory under an existing parent.", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
