"""Exercise ordered transfer checks with synthetic exports and private filenames."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_iphone_recovery import KEY, archive
from test_replay import elapsed_fixture
from test_session_quality import PRIVATE
from test_verify_backup import android
import verify_backup
import verify_transfers as batch


class TransfersTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.payload = android().getvalue()
        self.number = 0

    def pair(self, content=None):
        self.number += 1
        files = [self.root / f"private name-{self.number}-{suffix}.zip" for suffix in ("original", "backup")]
        for f in files:
            f.write_bytes(self.payload if content is None else content)
        return files

    def invoke(self, pairs, expected, *, progress=False):
        args = ["--progress"] if progress else []
        for source, copy in pairs:
            args.extend(["--pair", str(source), str(copy)])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(batch.main(args), expected)
        for forbidden in (str(self.root), "private name", KEY, PRIVATE):
            self.assertNotIn(forbidden, out.getvalue() + err.getvalue())
        if expected == 130:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("cancelled", err.getvalue())
            return
        if progress:
            self.assertIn(f"Pair {len(pairs)} of {len(pairs)}", err.getvalue())
        else:
            self.assertEqual(err.getvalue(), "")
        result = json.loads(out.getvalue())
        self.assertEqual(result["method"], "verify-transfers-v1")
        self.assertEqual(result["requested"], len(pairs))
        self.assertEqual([i["pair"] for i in result["results"]], list(range(1, len(pairs) + 1)))
        codes = [item["code"] for item in result["results"]]
        self.assertEqual(expected, max(codes))
        for code, field in enumerate(("verified", "review", "unverified")):
            self.assertEqual(codes.count(code), result[field])
        return result["results"]

    def test_distinct_copies_warning_and_independent_results(self):
        pairs = [self.pair(android(times=(0, 500)).getvalue()), self.pair(elapsed_fixture().getvalue())]
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        results = self.invoke(pairs, 0, progress=True)
        self.assertEqual([item["platform"] for item in results], ["android", "ios"])
        self.assertGreater(results[0]["quality_warnings"], 0)
        for item in results:
            self.assertEqual((item["archive"], item["recording"], item["copy"]),
                             ("crc_checked", "counts_match", "identical"))
            self.assertEqual(item["filesystem"], "same")
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})

    def test_mixed_results_match_single_checks_and_continue_after_errors(self):
        missing, different, unavailable = self.pair(), self.pair(), self.pair()
        missing[1].unlink()
        different[1].write_bytes(b"different")
        unavailable[0].unlink()
        pairs = [self.pair(), missing, different, self.pair(archive()), unavailable,
                 self.pair(android(reason="interrupted").getvalue()), self.pair(b"corrupt"),
                 self.pair(elapsed_fixture().getvalue())]
        results = self.invoke(pairs, 2)
        self.assertEqual([item["code"] for item in results], [0, 2, 1, 1, 2, 1, 2, 0])
        for (source, copy), item in zip(pairs, results):
            report, code = verify_backup.verify(source, copy)
            self.assertEqual(item["code"], code)
            if "status" in report:
                self.assertEqual(item["problem"], report["status"])
            else:
                for field in ("archive", "recording", "copy"):
                    self.assertEqual(item[field], report[field]["status"])
        self.assertEqual(results[3]["recording"], "recovered_prefix")
        self.assertEqual(results[5]["recording"], "interrupted")
        self.assertEqual(results[6]["copy"], "identical")

    def test_same_file_alias_or_shared_input_is_not_an_extra_backup(self):
        first, other, single = self.pair(), self.pair(), self.pair()
        link = self.root / "alias.zip"
        os.link(first[1], link)
        pairs = [first, first, first[::-1], [other[0], link], [single[0], single[0]], self.pair()]
        results = self.invoke(pairs, 1)
        self.assertEqual([r["code"] for r in results], [0, 1, 1, 1, 1, 0])
        for row in results[1:4]:
            self.assertEqual(row["reused_from"], [1])
            self.assertEqual(row["copy"], "identical")
        self.assertEqual(results[4]["copy"], "same_file")
        self.assertNotIn("reused_from", results[4])

    def test_disappearing_or_modified_files_lose_earlier_positive_results(self):
        first, second, third, last = [self.pair() for _ in range(4)]

        def change(source, *args, **kwargs):
            if source == third[0]:
                first[1].unlink()
                second[0].write_bytes(b"new data")
                replacement = self.root / "replacement.zip"
                replacement.write_bytes(self.payload)
                replacement.replace(last[1])
            return verify_backup.verify(source, *args, **kwargs)

        with patch.object(batch, "verify", side_effect=change):
            results = self.invoke([first, second, third, last], 2)
        for index in (0, 1, 3):
            self.assertEqual(results[index], {"pair": index + 1, "code": 2,
                                               "problem": "file_changed_or_unavailable"})
        self.assertEqual(results[2]["code"], 0)

    def test_deadline_inside_and_between_pairs(self):
        pairs = [self.pair() for _ in range(3)]
        with patch.object(batch, "time") as clock:
            start = time.monotonic()
            clock.monotonic.side_effect = [start, start, start + batch.MAX_SECONDS, start + batch.MAX_SECONDS]
            # Only the batch clock advances. The underlying single check can finish.
            results = self.invoke(pairs, 2)
        self.assertEqual(results[0]["code"], 0)
        self.assertEqual([r["problem"] for r in results[1:]], ["not_checked", "not_checked"])
        self.assertEqual(verify_backup.verify(*pairs[0], deadline=0), ({"status": "limit_reached"}, 2))
        with patch.object(verify_backup, "MAX_SECONDS", -1):
            results = self.invoke(pairs, 2)
        self.assertTrue(all(item["problem"] == "limit_reached" for item in results))

    def test_size_invalid_arguments_and_cancellation(self):
        pair = self.pair()
        self.invoke([pair] * batch.MAX_PAIRS, 1)
        for args in ([], ["--pair", str(pair[0])], ["--pa", *map(str, pair)],
                     ["--pair", *map(str, pair)] * (batch.MAX_PAIRS + 1)):
            with patch.object(batch, "check") as called, patch.object(sys, "stderr", io.StringIO()) as err, \
                    self.assertRaises(SystemExit) as error:
                batch.main(args)
            self.assertEqual(error.exception.code, 2)
            self.assertNotIn("private name", err.getvalue())
            called.assert_not_called()
        with patch.object(batch, "verify", side_effect=KeyboardInterrupt):
            self.invoke([pair], 130)


if __name__ == "__main__":
    unittest.main()
