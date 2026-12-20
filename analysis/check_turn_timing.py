"""Compare the two event times on deterministic synthetic turns. No input files."""
import csv
import json
import math
from pathlib import Path
import random
import statistics
from tempfile import TemporaryDirectory

from evaluate_turns import compare
from test_replay import make
from test_turn_candidates import z_rotation
from turn_candidates import detect, save


SECOND = 1_000_000_000
SECONDS = 120
TOLERANCE_MS = 150
WAVES = ((2, 1.2), (3, 0.85), (4, 0.63), (6, 0.82))


def fixture(hz, period, amplitude, seed):
    """Create a noisy gravity vector and two independent noisy motion signals."""
    randomizer = random.Random(seed)
    times = [0] + [round((k + randomizer.uniform(-0.14, 0.14)) * SECOND / hz)
                   for k in range(1, hz * SECONDS)] + [SECONDS * SECOND]
    angular, gravity, rotations = [], [], []
    omega = 2 * math.pi / period
    drift = 0
    for ns in times:
        seconds = ns / SECOND
        rate = amplitude * math.cos(omega * seconds) + 0.012 + randomizer.gauss(0, 0.042)
        drift = drift * 0.93 + randomizer.gauss(0, 0.0006)
        angle = amplitude / omega * math.sin(omega * seconds) + drift + 0.003 * seconds
        angular.append((ns, ns, (randomizer.gauss(0, 0.02), randomizer.gauss(0, 0.02), rate)))
        rotations.append((ns, ns, z_rotation(angle)))
        gravity.append((ns, ns, (randomizer.gauss(0, 0.2), randomizer.gauss(0, 0.2),
                                 9.80665 + randomizer.gauss(0, 0.04))))
    return make({"game-rotation-vector": rotations, "gyroscope": angular, "gravity": gravity},
                duration_ns=SECONDS * SECOND)


def reference(period):
    # Ideal rate is cos(2*pi*t/period). Its sign changes at the odd quarter periods.
    return [(round((period / 4 + i * period / 2) * SECOND), "right" if i % 2 == 0 else "left")
            for i in range(SECONDS * 2 // period)]


def check_case(root, hz, period, amplitude, seed):
    stream_data = fixture(hz, period, amplitude, seed)
    marks = reference(period)
    expected = root / "reference.csv"
    with expected.open("w", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("time_ns", "direction"))
        writer.writerows(marks)
    windows = root / "windows.csv"
    windows.write_text(f"start_ns,end_ns,kind\n0,{SECONDS * SECOND},turns\n")
    for stream in ("game-rotation-vector", "gyroscope"):
        original = None
        for timing in ("threshold", "zero-crossing"):
            report, events, withheld = detect(stream_data, stream, timing)
            label = report["algorithm"]
            folder = root / label
            save(folder, report, events, withheld)
            evaluation = compare(windows, expected, folder / "predictions.csv", label,
                                 TOLERANCE_MS, folder / "unavailable.csv")
            # The unrestricted mean error below assumes a complete one-to-one sequence.
            if withheld or report["review"] or [e.direction for e in events] != [d for _, d in marks]:
                raise ValueError("Unexpected sequence or unavailable data in timing fixture")
            if original is None:
                original = events
            elif any((e.direction, e.threshold_ns, e.confirmed_ns, e.rotation_rad) !=
                     (o.direction, o.time_ns, o.confirmed_ns, o.rotation_rad)
                     for e, o in zip(events, original)):
                raise ValueError("The timing option changed detection")
            errors = [abs(e.time_ns - t) for e, (t, _) in zip(events, marks)]
            yield label, evaluation["detection"]["tp"], errors


def run():
    results = {}
    seed = 1274
    for hz in (25, 50, 100):
        for period, amplitude in WAVES:
            seed += 1
            with TemporaryDirectory() as folder:
                for label, hits, errors in check_case(Path(folder), hz, period, amplitude, seed):
                    item = results.setdefault(label, {"within_tolerance": 0, "errors": []})
                    item["within_tolerance"] += hits
                    item["errors"].extend(errors)
    for item in results.values():
        errors = item.pop("errors")
        item["events"] = len(errors)
        item["mean_absolute_ms"] = statistics.mean(errors) / 1e6
    return {"synthetic": True, "tolerance_ms": TOLERANCE_MS, "results": results}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, allow_nan=False))
