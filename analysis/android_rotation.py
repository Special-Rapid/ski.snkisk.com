"""Interpret an Android rotation vector without inferring an absolute heading."""
import math


STREAMS = ("rotation-vector", "game-rotation-vector", "geomagnetic-rotation-vector")


def quaternion(raw):
    """Return normalized xyzw or a single reason for rejecting this sample."""
    if not 3 <= len(raw) <= 5:
        return None, "component_count"
    if not all(math.isfinite(v) for v in raw):
        return None, "non_finite"
    if any(abs(v) > 1e12 for v in raw):
        return None, "out_of_range"
    q = raw[:4]  # A fifth component is heading accuracy.
    if len(q) == 3:
        q += (math.sqrt(max(0, 1 - math.fsum(v*v for v in q))),)
    norm = math.hypot(*q)
    if norm == 0:
        return None, "zero_quaternion"
    if abs(norm - 1) > 0.001:
        return None, "non_unit"
    return tuple(v / norm for v in q), None


class RotationQuality:
    """Keep only counts, postponing placement until the entire timeline is checked."""

    def __init__(self):
        self.reasons = {}
        self.initial = self.resumed = 0

    def observe(self, fields, finite, segment, first):
        if not finite:
            # Preserve the reader's short circuit on a non-finite number.
            error = "non_finite"
        else:
            _, error = quaternion(tuple(map(float, fields)))
        if error is None:
            return
        self.reasons[error] = self.reasons.get(error, 0) + 1
        if first and segment is not None:
            if segment == 0:
                self.initial += 1
            else:
                self.resumed += 1

    def report(self, assigned):
        total = sum(self.reasons.values())
        return {"invalid_rows": total, "reasons": self.reasons,
                "first_at_start": self.initial if assigned else 0,
                "first_after_resume": self.resumed if assigned else 0,
                "later": total - self.initial - self.resumed if assigned else 0,
                "unassigned": 0 if assigned else total}
