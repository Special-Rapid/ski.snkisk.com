"""Only synthetic, session-relative timelines are used here."""
import unittest

from replay import ANDROID, TimelineError, replay
from session_quality import Pauses, inspect
from test_session_quality import NAME, session
from test_waveform import paths
from waveform import analyze


MS = 1_000_000
OFF = (0, "screen_off")
REST = (200, "pause")
BACK = (900, "resume")


def fixture(times=(0, 100, 900, 1000), events=(OFF, REST, BACK), duration=1100, change=None, **options):
    def android(rows, files):
        files["metadata.json"]["source"] = ANDROID
        if change:
            change(rows, files)
    return session(times, events=events, duration=duration, change=android, **options)


class PauseTests(unittest.TestCase):
    def test_interval_maxima_include_both_partial_edges_and_complete_periods(self):
        lengths = (19, 3, 51, 47, 22, 5, 11, 29, 34, 17, 92, 2, 4, 37, 80, 10, 12, 14, 31, 25)
        starts, resumes = [], []
        now = 0
        for length in lengths:
            now += length
            starts.append(now)
            now += 7
            resumes.append(now)
        timeline = Pauses(tuple(starts), tuple(resumes))
        for left in range(len(lengths)):
            for right in range(left + 1, len(lengths) + 1):
                before = starts[left] - 1
                after = resumes[right - 1] + 2
                actual = timeline.span(before, left, after, right)
                self.assertEqual(actual, max((1, 2) + lengths[left + 1:right]))
                self.assertEqual(timeline.active_gap(before, after), actual)
        self.assertIs(timeline._maxima, timeline._maxima)

    def test_pause_is_not_a_gap_and_does_not_count_towards_screen_off_duration(self):
        def summary(rows, files):
            files["end.json"].update(pause_count=1, paused_ns=str(700 * MS))
        archive = fixture(change=summary)
        result = inspect(archive)
        stream = result["streams"][NAME]
        self.assertEqual(result["issues"], [])
        self.assertEqual((result["pause_count"], result["paused_ns"]), (1, 700 * MS))
        self.assertEqual(result["screen_off_status"], "within_gap_limit")
        self.assertEqual(result["longest_screen_off_ns"], 200 * MS)
        self.assertEqual([s["count"] for s in stream["screen_off"]], [2, 2])
        self.assertEqual((stream["measured_hz"], stream["max_interval_ns"], stream["gaps"]), (10.0, 100 * MS, 0))
        self.assertIn("screen_off_duration_unverified", inspect(archive, 0.3)["issues"])
        for order in ("received", "measured"):
            samples = list(replay(archive, order=order))
            self.assertEqual([s.segment for s in samples], [0, 0, 1, 1])
            self.assertEqual([s.measured_ns for s in samples], [0, 100 * MS, 900 * MS, 1000 * MS])
            self.assertFalse(any(s.gap for s in samples))

    def test_even_a_brief_pause_splits_a_single_display_column(self):
        for back in (201, 900):
            archive = fixture((0, 100, back, back + 100), (OFF, REST, (back, "resume")))
            report, svg = analyze(archive, [NAME], width=1)
            stream = report["streams"][NAME]
            self.assertFalse(report["review"])
            self.assertEqual(stream["window"]["breaks"], 1)
            self.assertEqual(report["visible_pauses_ns"], [[200 * MS, back * MS]])
            self.assertIn("一時停止", svg)
            self.assertNotIn('stroke-dasharray="3 4"', svg)
            self.assertEqual(stream["max_interval_ns"], 100 * MS)
            self.assertEqual([p.count("M") for p in paths(svg)], [2, 2, 2])

    def test_first_measurement_after_an_initial_pause_checks_the_resume_edge(self):
        for first, expected in [(550, 0), (551, 1), (900, 1)]:
            archive = fixture((first, first + 100), ((0, "pause"), (300, "resume")))
            result = inspect(archive)
            stream = result["streams"][NAME]
            self.assertEqual(stream["gaps"], expected)
            self.assertEqual(stream["max_interval_ns"], (first - 300) * MS)
            self.assertEqual("measurement_gap" in result["issues"], bool(expected))
            self.assertEqual(stream["measured_hz"], 10.0)
            self.assertEqual(list(replay(archive))[0].gap, bool(expected))
            report, svg = analyze(archive, [NAME])
            self.assertEqual(report["review"], bool(expected))
            self.assertEqual('stroke-dasharray="3 4"' in svg, bool(expected))

    def test_clipped_window_shows_only_the_visible_pause(self):
        result, svg = analyze(fixture(), [NAME], start=500 * MS)
        self.assertEqual(result["visible_pauses_ns"], [[500 * MS, 900 * MS]])
        self.assertEqual(result["streams"][NAME]["window"]["breaks"], 0)
        self.assertIn("一時停止", svg)
        result, svg = analyze(fixture(), [NAME], start=900 * MS)
        self.assertEqual(result["visible_pauses_ns"], [])
        self.assertNotIn("一時停止", svg)

    def test_active_gap_on_either_side_is_preserved(self):
        for pause, back in [(351, 900), (200, 649)]:
            archive = fixture(events=(OFF, (pause, "pause"), (back, "resume")))
            result = inspect(archive)
            self.assertEqual(result["screen_off_status"], "insufficient_coverage")
            self.assertEqual(result["streams"][NAME]["max_interval_ns"], 251 * MS)
            self.assertIn("measurement_gap", result["issues"])
            self.assertTrue(list(replay(archive))[2].gap)
            self.assertTrue(analyze(archive, [NAME])[0]["review"])

    def test_pause_can_end_the_session_and_cannot_prove_screen_off_recording(self):
        for ending in ("stopped", "time_limit"):
            result = inspect(fixture((0, 100), (REST, (300, "screen_off")), reason=ending), 0.1)
            self.assertEqual(result["paused_ns"], 900 * MS)
            self.assertEqual(result["longest_screen_off_ns"], 0)
            self.assertEqual(result["screen_off_status"], "unknown")
            self.assertEqual(result["issues"], ["screen_off_duration_unverified"])
        result = inspect(fixture((0, 100), ((400, "pause"),)))
        self.assertIn("gap_before_pause", result["streams"][NAME]["issues"])
        result = inspect(fixture((0, 100), (OFF, REST), reason="interrupted"))
        self.assertIn("incomplete_session", result["issues"])
        self.assertEqual(result["screen_off_status"], "unknown")

    def test_screen_wake_observed_at_resume_cannot_create_an_empty_screen_interval(self):
        archive = fixture(events=(OFF, REST, (900, "screen_on"), BACK))
        result = inspect(archive)
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["longest_screen_off_ns"], 200 * MS)
        self.assertEqual(result["screen_off_status"], "within_gap_limit")
        self.assertEqual([r["count"] for r in result["streams"][NAME]["screen_off"]], [2])

    def test_screen_changes_during_pause_and_empty_active_segment(self):
        events = (OFF, REST, (210, "screen_on"), (300, "resume"), (400, "pause"), (450, "screen_off"), BACK)
        result = inspect(fixture(events=events))
        self.assertEqual(result["pause_count"], 2)
        self.assertEqual(result["paused_ns"], 600 * MS)
        stream = result["streams"][NAME]
        self.assertEqual([s["count"] for s in stream["screen_off"]], [2, 2])
        self.assertIn("empty_recording_interval", stream["issues"])
        self.assertEqual(result["screen_off_status"], "unknown")
        self.assertIn("empty_recording_interval", inspect(fixture((0, 100)))["streams"][NAME]["issues"])

    def test_late_and_out_of_interval_rows_are_not_reassigned(self):
        for archive in [fixture((0, 200, 900, 1000)), fixture(receive=(0, 200, 900, 1000)),
                        fixture(receive=(0, 900, 900, 1000)), fixture(events=(OFF, REST))]:
            result = inspect(archive)
            self.assertEqual(result["screen_off_status"], "unknown")
            self.assertIn("sample_during_pause", result["streams"][NAME]["issues"])
            self.assertIsNone(result["streams"][NAME]["measured_hz"])
            with self.assertRaises(TimelineError):
                list(replay(archive))

    def test_early_measurement_over_pause_edge_does_not_create_a_long_dropout(self):
        archive = fixture((0, 190, 210, 230, 960, 1000), receive=(0, 150, 170, 190, 920, 965))
        result = inspect(archive)
        stream = result["streams"][NAME]
        self.assertIn("sample_during_pause", stream["issues"])
        self.assertIn("negative_receipt_delay", stream["issues"])
        self.assertIsNone(stream["measured_hz"])
        self.assertEqual([s["count"] for s in stream["segments"]], [2, 2])
        self.assertEqual((stream["gaps"], stream["max_interval_ns"]), (0, 190 * MS))
        self.assertNotIn("measurement_gap", result["issues"])
        self.assertEqual(result["screen_off_status"], "unknown")
        with self.assertRaises(TimelineError):
            list(replay(archive))

    def test_pause_clips_the_leading_measurement_in_an_invalid_pair(self):
        archive = fixture((100, 450, 960), receive=(100, 180, 960))
        stream = inspect(archive)["streams"][NAME]
        self.assertIn("sample_during_pause", stream["issues"])
        self.assertIsNone(stream["measured_hz"])
        self.assertEqual((stream["gaps"], stream["max_interval_ns"]), (0, 100 * MS))

    def test_real_gap_after_a_pause_with_a_conflicting_sample_stays_visible(self):
        archive = fixture((100, 220, 1200), duration=1300, receive=(100, 180, 1201))
        stream = inspect(archive)["streams"][NAME]
        self.assertIn("sample_during_pause", stream["issues"])
        self.assertEqual((stream["gaps"], stream["max_interval_ns"]), (1, 300 * MS))

    def test_invalid_timeline_cannot_hide_a_gap(self):
        def wrong_count(rows, files):
            files["end.json"].update(pause_count=2)

        def wrong_time(rows, files):
            files["end.json"].update(paused_ns="10")

        def no_end_time(rows, files):
            del files["end.json"]["elapsed_ns"]

        for archive in [fixture(change=no_end_time), fixture(events=(OFF, BACK)), fixture(events=(OFF, REST, REST)),
                        fixture(events=(OFF, REST, (200, "resume"))), fixture(events=(REST, OFF, BACK)),
                        fixture(events=(OFF, REST, (1101, "resume"))), fixture(change=wrong_time),
                        fixture(change=wrong_count), fixture(events=None, change=wrong_count)]:
            result = inspect(archive)
            self.assertIn("measurement_gap", result["issues"])
            self.assertEqual(result["screen_off_status"], "unknown")
            with self.assertRaises(TimelineError):
                list(replay(archive))
