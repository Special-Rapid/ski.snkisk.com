import contextlib
from itertools import combinations
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import evaluate_turns as scoring


class MatchingTests(unittest.TestCase):
    def test_matching_count_before_distance_and_stable_ties(self):
        # Using 110 for the first reference strands the second.
        self.assertEqual(scoring.match([100, 160], [60, 110], 50), ([(0, 0), (1, 1)], 3))
        self.assertEqual(scoring.match([100], [60, 90, 112], 50)[0], [(0, 1)])
        self.assertEqual(scoring.match([100], [90, 110], 10)[0], [(0, 0)])
        self.assertEqual(scoring.match([90, 110], [100], 10)[0], [(0, 0)])
        self.assertEqual(scoring.match([100], [111], 10)[0], [])

    def test_sparse_chains_match_an_independent_exhaustive_oracle(self):
        sets = [points for n in range(6) for points in combinations(range(5), n)]
        for marks in sets:
            for found in sets:
                for limit in (0, 1, 2, 4):
                    pairs, _ = scoring.match(marks, found, limit)
                    self.assertEqual(sorted(set(i for i, _ in pairs)), [i for i, _ in pairs])
                    self.assertEqual(sorted(set(j for _, j in pairs)), [j for _, j in pairs])
                    costs = [abs(marks[i] - found[j]) for i, j in pairs]
                    self.assertTrue(all(x <= limit for x in costs))
                    best = (0, 0)
                    for count in range(1, min(len(marks), len(found)) + 1):
                        for expected in combinations(marks, count):
                            for prediction in combinations(found, count):
                                errors = [abs(t - p) for t, p in zip(expected, prediction)]
                                if max(errors) <= limit:
                                    best = max(best, (count, -sum(errors)))
                    self.assertEqual((len(pairs), -sum(costs)), best, (marks, found, limit))

    def test_long_sparse_input_and_limits(self):
        times = list(range(0, 7_200_000, 500))
        pairs, edges = scoring.match(times, times, 180)
        self.assertEqual(len(pairs), 14_400)
        self.assertEqual(edges, len(pairs))
        with self.assertRaises(ValueError):
            scoring.match([1, 2], [1, 2], 1, budget=3)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.windows = self.root / "private-windows.csv"
        self.reference = self.root / "private-manual.csv"
        self.predictions = self.root / "private-model.csv"
        self.abstain = self.root / "private-abstentions.csv"
        self.prepare("0,100,turns\n", "", "")

    def prepare(self, periods, marks, predictions):
        self.windows.write_text("start_ns,end_ns,kind\n" + periods, encoding="utf-8")
        for path, data in ((self.reference, marks), (self.predictions, predictions)):
            path.write_text("time_ns,direction\n" + data, encoding="utf-8")

    def score(self, tolerance=0, withheld=None):
        return scoring.compare(self.windows, self.reference, self.predictions, "synthetic-v1",
                               tolerance, withheld)

    def confirmed(self, entries, tolerance=0, receipts=None):
        return scoring.compare(self.windows, self.reference, self.predictions, "synthetic-v1",
                               tolerance, confirmations=entries, receipts=receipts)

    def test_receipt_offsets_keep_original_pairs_and_allow_tied_receipts(self):
        self.prepare("0,100,turns\n", "25,left\n50,right\n", "1,right\n20,left\n30,left\n")
        confirmations = [(1, "right", 5), (20, "left", 21), (30, "left", 32)]
        result = self.confirmed(confirmations, 1, [(5, 10), (21, 35), (32, 35)])
        self.assertEqual(result.pop("receipt_offset"), dict(scoring.errors([10, -15]),
                                                          outside_window=0, before_confirmation=0))
        self.assertEqual(result.pop("receipt_delay"), scoring.errors([14, 3]))
        self.assertEqual(result.pop("false_positive_timing")["turns"], {
            "count": 1, "confirmation_at_or_after_end": 0, "receipt_only_at_or_after_end": 0,
        })
        self.assertEqual(result, self.confirmed(confirmations, 1))

    def test_unmatched_prediction_times_use_the_original_window_and_match_indices(self):
        # Two adjacent turns windows. The matched event points the wrong way and confirms late.
        self.prepare("0,20,walking\n20,50,turns\n50,70,turns\n70,80,safety\n"
                     "80,85,pause\n85,90,unknown\n90,100,handling\n", "33,right\n",
                     "".join(f"{t},left\n" for t in (10, 12, 21, 28, 33, 45, 60, 74, 83, 89, 91)))
        confirmations = [(t, "left", c) for t, c in (
            (10, 19), (12, 20), (21, 25), (28, 49), (33, 50), (45, 51),
            (60, 70), (74, 80), (83, 85), (89, 90), (91, 99))]
        receipts = [(19, 20), (20, 21), (25, 24), (49, 50), (50, 55), (51, 56),
                    (70, 69), (80, 80), (85, 85), (90, 90), (99, 100)]
        score = self.confirmed(confirmations, receipts=receipts)
        self.assertEqual(score["detection"], scoring.detection(1, 7, 0))
        self.assertEqual(score["confirmation_offset"]["outside_window"], 1)
        timing = score["false_positive_timing"]
        self.assertEqual(set(timing), {"turns", "walking", "handling", "stationary", "lift"})
        self.assertEqual(timing["turns"], {
            "count": 4, "confirmation_at_or_after_end": 2, "receipt_only_at_or_after_end": 1,
        })
        self.assertEqual(timing["walking"], {
            "count": 2, "confirmation_at_or_after_end": 1, "receipt_only_at_or_after_end": 1,
        })
        self.assertEqual(timing["handling"], {
            "count": 1, "confirmation_at_or_after_end": 0, "receipt_only_at_or_after_end": 1,
        })
        self.assertEqual(sum(item["count"] for item in timing.values()), score["detection"]["fp"])
        self.assertNotIn("false_positive_timing", self.score())

    def test_receipt_at_or_beyond_window_end_is_excluded_once(self):
        for kind in ("pause", "safety", "unknown", "turns", "stationary"):
            self.prepare(f"0,50,turns\n50,80,{kind}\n80,100,turns\n",
                         "10,left\n30,right\n83,left\n", "10,left\n30,right\n83,left\n")
            result = self.confirmed([(10, "left", 19), (30, "right", 50), (83, "left", 90)],
                                    receipts=[(19, 50), (50, 79), (90, 89)])
            self.assertEqual(result["detection"]["tp"], 3)
            self.assertEqual(result["confirmation_offset"]["count"], 2)
            self.assertEqual(result["receipt_offset"], dict(scoring.errors([]),
                                                           outside_window=2, before_confirmation=1))
            self.assertEqual(result["receipt_delay"], scoring.errors([]))

    def test_reject_invalid_receipts_even_when_nothing_matches(self):
        self.prepare("0,100,turns\n", "", "10,left\n20,right\n")
        entries = [(10, "left", 26), (20, "right", 40)]
        first, second = (26, 30), (40, 50)
        for invalid in ([first], [first, second, second], [second, first], [first, first],
                        [(26, -1), second], [(26.0, 30), second], [first, (40, 29)],
                        [first, (40, 101)], [first, (40, 50.0)], [(26, False), second]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.confirmed(entries, receipts=invalid)
        with self.assertRaises(ValueError):
            self.confirmed(None, receipts=[first, second])
        self.assertNotIn("receipt_delay", self.score())

    def test_measurement_offset_keeps_the_match_despite_wrong_direction_and_late_confirmation(self):
        self.prepare("0,900000000,turns\n", "120000000,left\n", "120000000,right\n")
        result = self.confirmed([(120000000, "right", 398000000)])
        self.assertEqual(result["confirmation_offset"], {
            "count": 1, "outside_window": 0, "mean_signed_ns": 278000000,
            "mean_absolute_ns": 278000000, "max_absolute_ns": 278000000,
        })
        self.assertEqual(result["transition_error"]["max_absolute_ns"], 0)
        self.assertEqual(result["direction"]["accuracy_known_pairs"], 0)
        del result["confirmation_offset"]
        self.assertEqual(result, self.score())

    def test_confirmations_use_matched_prediction_indices_and_allow_negative_offsets(self):
        self.prepare("0,20,walking\n20,100,turns\n", "80,unknown\n",
                     "10,right\n29,right\n70,left\n")
        result = self.confirmed([(10, "right", 11), (29, "right", 30), (70, "left", 75)], 1)
        self.assertEqual(result["detection"]["fp"], 2)
        self.assertEqual(result["confirmation_offset"]["mean_signed_ns"], -5)
        self.assertEqual(result["confirmation_offset"]["mean_absolute_ns"], 5)

    def test_confirmations_never_cross_window_edges_or_reduce_hits(self):
        for next_kind in ("pause", "safety", "unknown", "turns", "stationary"):
            self.prepare(f"0,50,turns\n50,90,{next_kind}\n90,100,turns\n",
                         "10,right\n91,left\n", "10,right\n91,left\n")
            result = self.confirmed([(10, "right", 50), (91, "left", 100)])
            self.assertEqual(result["detection"]["tp"], 2)
            self.assertEqual(result["confirmation_offset"], {
                "count": 0, "outside_window": 2, "mean_signed_ns": None,
                "mean_absolute_ns": None, "max_absolute_ns": None,
            })

    def test_timing_change_can_change_the_offset_sample_without_moving_confirmation(self):
        windows = "0,2000000000,turns\n"
        marks = "600000000,right\n1200000000,left\n"
        self.prepare(windows, marks, "630000000,right\n1380000000,left\n")
        first = self.confirmed([(630000000, "right", 900000000),
                                (1380000000, "left", 1700000000)], 150)
        self.prepare(windows, marks, marks)
        second = self.confirmed([(600000000, "right", 900000000),
                                 (1200000000, "left", 1700000000)], 150)
        for result, count, mean in ((first, 1, 300000000), (second, 2, 400000000)):
            offsets = result["confirmation_offset"]
            self.assertEqual((offsets["count"], offsets["mean_signed_ns"]), (count, mean))
            self.assertEqual(offsets["outside_window"], 0)

    def test_no_match_has_no_confirmation_statistics(self):
        self.prepare("0,100,turns\n", "20,left\n", "40,left\n")
        item = self.confirmed([(40, "left", 45)])["confirmation_offset"]
        self.assertEqual((item["count"], item["outside_window"]), (0, 0))
        self.assertIsNone(item["mean_signed_ns"])
        self.assertNotIn("confirmation_offset", self.score())

    def test_reject_misaligned_or_invalid_confirmations_including_unmatched_events(self):
        self.prepare("0,100,turns\n", "", "10,left\n20,right\n")
        first, second = (10, "left", 26), (20, "right", 40)
        for invalid in ([first], [first, second, second], [second, first], [first, first],
                        [(11, "left", 26), second], [(10, "right", 26), second],
                        [(10, "left", 9), second], [first, (20, "right", 26)],
                        [first, (20, "right", 25)], [first, (20, "right", 101)],
                        [first, (20, "right", 35.0)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.confirmed(invalid)

    def test_exclusions_negative_windows_and_adjacent_intervals(self):
        self.prepare("0,100,turns\n100,110,unknown\n110,120,pause\n120,300,safety\n"
                     "300,60000000300,walking\n60000000300,60000000320,turns\n",
                     "10,left\n20,right\n30,left\n40,unknown\n60,right\n80,left\n60000000310,right\n",
                     "12,right\n19,right\n30,unknown\n38,left\n60,right\n79,left\n"
                     "100,left\n114,right\n120,left\n300,left\n60000000304,right\n")
        result = self.score(1)
        self.assertEqual(result["detection"], scoring.detection(7, 1, 0))
        self.assertEqual(result["turn_windows_only"]["f1"], 1)
        self.assertEqual(result["direction"]["known_pairs"], 5)
        self.assertEqual(result["direction"]["accuracy_known_pairs"], 4 / 5)
        self.assertEqual(result["direction"]["unknown_reference"], 1)
        self.assertEqual(result["direction"]["unknown_prediction_on_known"], 1)
        self.assertEqual(result["direction"]["accuracy_including_withheld"], 4 / 6)
        self.assertEqual(result["transition_error"], scoring.errors([2, -1, 0, -2, 0, -1, -6]))
        self.assertEqual(result["interval_error"], scoring.errors([-3, 1, -2, 2, -1]))
        self.assertEqual(result["by_activity"]["walking"]["false_positives_per_minute"], 1)
        for kind in scoring.EXCLUDED:
            self.assertEqual(result["by_activity"][kind]["predictions"], 1)
        self.assertEqual(result["unreviewed_fraction"], 10 / (60_000_000_120 + 10))

    def test_half_open_even_for_adjacent_turn_windows(self):
        self.prepare("0,50,turns\n50,100,turns\n", "49,left\n", "50,left\n")
        result = self.score(5000)
        self.assertEqual(result["detection"], scoring.detection(0, 1, 1))
        self.assertIsNone(result["transition_error"]["mean_signed_ns"])
        self.assertIsNone(result["direction"]["accuracy_known_pairs"])

    def test_direction_cannot_influence_choice_and_extras_break_periods(self):
        self.prepare("0,80,turns\n", "1,left\n10,right\n15,left\n30,right\n",
                     "1,right\n4,left\n10,right\n30,right\n")
        result = self.score()
        self.assertEqual(result["detection"], {"tp": 3, "fp": 1, "fn": 1, "precision": 0.75,
                                               "recall": 0.75, "f1": 0.75})
        self.assertEqual(result["interval_error"]["count"], 0)
        self.assertEqual(result["direction"]["accuracy_known_pairs"], 2 / 3)
        self.prepare("0,80,turns\n", "1,left\n", "1,right\n4,left\n")
        self.assertEqual(self.score(1)["direction"]["accuracy_known_pairs"], 0)

    def test_empty_input_is_not_perfect_and_excluded_time_is_not_a_miss(self):
        result = self.score()
        self.assertIsNone(result["detection"]["precision"])
        self.assertIsNone(result["detection"]["recall"])
        self.assertIsNone(result["detection"]["f1"])
        self.assertIsNone(result["detector_abstention"])
        self.prepare("0,1,safety\n1,20,pause\n", "", "0,left\n1,left\n")
        result = self.score()
        self.assertIsNone(result["unreviewed_fraction"])
        self.assertEqual(result["reviewed_ns"], 0)
        self.assertEqual(result["detection"]["fp"], 0)

    def test_abstention_never_removes_a_reference_or_negative_time(self):
        self.prepare("0,10,turns\n10,20,safety\n20,30,lift\n30,60,turns\n",
                     "2,left\n7,right\n36,left\n", "2,left\n36,left\n")
        self.abstain.write_text("start_ns,end_ns\n5,36\n40,46\n")
        result = self.score(withheld=self.abstain)
        self.assertEqual(result["detection"], scoring.detection(2, 0, 1))
        self.assertEqual(result["detector_abstention"],
                         {"reviewed_ns": 27, "reference_events_inside": 1, "fraction_of_reviewed": 27 / 50})
        self.assertEqual(result["by_activity"]["lift"]["false_positives_per_minute"], 0)
        self.assertIsNone(result["by_activity"]["handling"]["false_positives_per_minute"])

    def test_activity_coverage_handles_missing_report_empty_report_and_zero_duration(self):
        self.prepare("0,100,walking\n", "", "")
        for kind in scoring.SCORED:
            self.assertIsNone(self.score()["by_activity"][kind]["detector_coverage"])
        self.abstain.write_text("start_ns,end_ns\n")
        groups = self.score(withheld=self.abstain)["by_activity"]
        self.assertEqual(groups["walking"]["detector_coverage"],
                         {"abstained_ns": 0, "non_abstained_ns": 100, "fraction_abstained": 0})
        self.assertEqual(groups["lift"]["detector_coverage"],
                         {"abstained_ns": 0, "non_abstained_ns": 0, "fraction_abstained": None})

    def test_activity_coverage_splits_at_each_boundary_without_changing_rates(self):
        self.prepare("0,5,stationary\n5,10,walking\n10,18,pause\n18,20,safety\n20,21,unknown\n"
                     "21,22,turns\n22,26,walking\n26,30,lift\n30,35,handling\n", "21,left\n",
                     "5,right\n28,left\n30,unknown\n")
        self.abstain.write_text("start_ns,end_ns\n0,5\n6,9\n9,16\n16,24\n24,26\n26,28\n31,33\n")
        result = self.score(withheld=self.abstain)
        groups = result["by_activity"]
        for kind, (held, remaining) in {"stationary": (5, 0), "walking": (8, 1), "turns": (1, 0),
                                        "lift": (2, 2), "handling": (2, 3)}.items():
            self.assertEqual(groups[kind]["detector_coverage"],
                             {"abstained_ns": held, "non_abstained_ns": remaining,
                              "fraction_abstained": held / (held + remaining)})
        for kind in scoring.EXCLUDED:
            self.assertNotIn("detector_coverage", groups[kind])
        self.assertEqual(result["detector_abstention"]["reviewed_ns"], 18)
        self.assertEqual(result["detector_abstention"]["reference_events_inside"], 1)
        self.assertEqual(result["reviewed_ns"], 24)
        self.assertEqual(result["detection"], scoring.detection(0, 3, 1))
        self.assertEqual(groups["walking"]["false_positives_per_minute"], scoring.MINUTE / 9)

    def test_activity_coverage_distinguishes_no_false_alarm_from_full_abstention(self):
        self.prepare(f"0,{10 * scoring.MINUTE},walking\n", "", "")
        for minutes in (9, 10):
            self.abstain.write_text(f"start_ns,end_ns\n0,{minutes * scoring.MINUTE}\n")
            walking = self.score(withheld=self.abstain)["by_activity"]["walking"]
            self.assertEqual(walking["false_positives_per_minute"], 0)
            self.assertEqual(walking["detector_coverage"]["fraction_abstained"], minutes / 10)
            self.assertEqual(walking["detector_coverage"]["non_abstained_ns"], (10 - minutes) * scoring.MINUTE)

    def test_budget_is_shared_by_windows(self):
        self.prepare("0,10,turns\n10,20,turns\n", "1,left\n11,left\n", "2,right\n12,right\n")
        with patch.object(scoring, "MAX_CANDIDATES", 1), self.assertRaises(ValueError):
            self.score(1)

    def test_invalid_labels_and_windows_are_rejected(self):
        valid = "0,100,turns\n"
        for periods, marks, found in (
                ("", "", ""), ("1,100,turns\n", "", ""), ("0,0,turns\n", "", ""),
                ("0,50,turns\n51,100,unknown\n", "", ""), ("0,50,turns\n49,100,turns\n", "", ""),
                ("0,20,guessed\n", "", ""), ("0,10800000000001,turns\n", "", ""),
                ("0,100,walking\n", "10,right\n", ""), ("0,100,safety\n", "5,left\n", ""),
                (valid, "-1,right\n", ""), (valid, "1.5,left\n", ""), (valid, "1,right\n1,left\n", ""),
                (valid, "50,left\n40,right\n", ""), (valid, "", "100,left\n"),
                (valid, "", "1,other\n"), (valid, "", "1,unknown,too-many\n"),
                (valid, "1," + "x" * 512 + "\n", "")):
            self.prepare(periods, marks, found)
            with self.subTest(periods=periods, marks=marks, found=found), self.assertRaises(ValueError):
                self.score()

    def test_invalid_detector_periods_and_limits(self):
        self.prepare("0,100,turns\n", "50,left\n", "50,right\n")
        for text in ["10,40\n30,60\n", "0,101\n", "90,80\n", "50,51\n", "49,51\n"]:
            self.abstain.write_text("start_ns,end_ns\n" + text)
            with self.assertRaises(ValueError):
                self.score(withheld=self.abstain)
        for limit in [-1, 5001]:
            with self.assertRaises(ValueError):
                self.score(limit)
        with patch.object(scoring, "MAX_ROWS", 0), self.assertRaises(ValueError):
            self.score()
        self.predictions.write_text("other,direction\n")
        with self.assertRaises(ValueError):
            self.score()

    def test_command_line_inclusive_milliseconds_and_no_input_paths(self):
        self.prepare("0,500000000,turns\r\n", "130000000,left\n", "230000000,right\n")
        args = [str(self.windows), str(self.reference), str(self.predictions), "--algorithm", "a-v1",
                "--tolerance-ms", "100"]
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            self.assertEqual(scoring.main(args), 0)
            self.reference.write_bytes(b"time_ns,direction\n123,private-invalid-\xff")
            self.assertEqual(scoring.main(args), 2)
        result = json.loads(output.getvalue())
        self.assertEqual(result["detection"]["tp"], 1)
        self.assertEqual(result["transition_error"]["mean_signed_ns"], 100_000_000)
        self.assertEqual(result["tolerance_ms"], 100)
        self.assertEqual(result["algorithm"], "a-v1")
        self.assertNotIn("private", output.getvalue() + error.getvalue())


if __name__ == "__main__":
    unittest.main()
