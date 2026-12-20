"""Estimate a reversal from adjacent signed rates without changing its confirmation."""


class CrossingClock:
    """Track the last two sign changes since a reset, using session-relative ns."""

    MAX_BRACKET = 120_000_000
    MAX_AGE = 500_000_000
    ZERO_RATE = 1e-9

    def __init__(self):
        self.point = None
        self.latest = self.previous = None

    def observe(self, before, now, rate):
        # An interval-average rate belongs at its midpoint. Keep the half ns
        # until the interpolation and let a short run of zeros straddle a root.
        if abs(rate) <= self.ZERO_RATE:
            return
        middle = (before + now) / 2
        if self.point is not None:
            t0, r0 = self.point
            if (r0 > 0) != (rate > 0):
                width = middle - t0
                crossing = round(t0 + width * abs(r0) / (abs(r0) + abs(rate)))
                self.previous = self.latest
                self.latest = (crossing, 1 if rate > 0 else -1, width)
        self.point = (middle, rate)

    def estimate(self, direction, before, now):
        """Snapshot the estimate as the sustained motion starts, before confirmation."""
        if self.latest is None or self.latest[1] != direction:
            return before, "no_bracket"
        crossing, _, width = self.latest
        if width > self.MAX_BRACKET:
            return before, "wide_bracket"
        if now - crossing > self.MAX_AGE:
            return before, "expired"
        if self.previous is not None and now - self.previous[0] <= self.MAX_AGE:
            return before, "multiple_crossings"
        return crossing, "interpolated"
