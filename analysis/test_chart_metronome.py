"""Test timing and local output without an audio device or network."""
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
import io
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

import chart_metronome as met
import ski_chart


def chart(*sections):
    return {"format": "ski-chart-v1", "sections": list(sections)}


def part(bpm, beats=1, targets=1):
    return {"bpm": bpm, "beats": beats, "targets": targets}


class TimingTests(unittest.TestCase):
    def test_count_in_and_final_spacing(self):
        result = met.plan(chart(part(120, 3, 2)))
        self.assertEqual(result["frames"], 240_000)
        self.assertEqual(result["wav_bytes"], 480_044)
        self.assertEqual(result["sections"], [{
            "section": 1, "start_frame": 0, "end_frame": 240_000,
            "signals": [{"frame": i * 24_000, "kind": kind} for i, kind in enumerate(
                ["count_in"] * 4 + ["target", "between", "between"] * 2)],
        }])

    def test_rational_schedule_across_tempo_changes(self):
        source = chart(part(67, 8, 120), {"rest_ms": 11}, {"rest_ms": 13}, part(137, 5, 111),
                       part(211, 1, 120), {"rest_ms": 1})
        expected = ski_chart.preview(ski_chart.validate(source))
        result = met.plan(source)
        clock = Fraction()
        for section, planned, original in zip(source["sections"], result["sections"], expected["sections"]):
            self.assertEqual(planned["start_frame"], round(clock * 48_000))
            if "bpm" in section:
                interval = Fraction(60, section["bpm"])
                targets = [signal["frame"] for signal in planned["signals"] if signal["kind"] == "target"]
                self.assertEqual(len(targets), len(original["targets"]))
                for i, target in enumerate(original["targets"]):
                    exact = clock + interval * (4 + i * section["beats"])
                    self.assertEqual(target["time_ns"], round(exact * 10**9))
                    self.assertEqual(targets[i], round(exact * 48_000))
                clock += interval * (4 + section["beats"] * section["targets"])
            else:
                self.assertFalse(planned["signals"])
                clock += Fraction(section["rest_ms"], 1000)
            self.assertEqual(planned["end_frame"], round(clock * 48_000))
        self.assertEqual(result["frames"], round(clock * 48_000))

    def test_audio_and_silence_at_extremes(self):
        result = met.plan(chart({"rest_ms": 1}, part(240, 2), {"rest_ms": 99}, {"rest_ms": 23},
                                part(40), {"rest_ms": 2}))
        data = io.BytesIO()
        met.write_pcm(data, result)
        self.assertEqual(data.tell(), result["wav_bytes"])
        data.seek(0)
        with wave.open(data, "rb") as audio:
            self.assertEqual(audio.getparams()[:5], (1, 2, 48_000, result["frames"], "NONE"))
            samples = audio.readframes(result["frames"])
        self.assertEqual(len(samples), result["frames"] * 2)
        amplitudes = {"count_in": 3600, "between": 1800, "target": 7200}
        end = 0
        for section in result["sections"]:
            for signal in section["signals"]:
                begin = signal["frame"] * 2
                self.assertEqual(samples[end:begin], bytes(begin - end))
                self.assertEqual(struct.unpack_from("<h", samples, begin)[0], amplitudes[signal["kind"]])
                end = begin + len(met.PULSES[signal["kind"]])
                self.assertLessEqual(end, section["end_frame"] * 2)
        self.assertEqual(samples[end:], bytes(len(samples) - end))

    def test_hour_is_streamed_in_small_chunks(self):
        class Sink:
            total = largest = 0

            def write(self, block):
                self.total += len(block)
                self.largest = max(self.largest, len(block))
                return len(block)

            def tell(self):
                return self.total

            def flush(self):
                pass

        full = chart(part(60), *([{"rest_ms": 600_000}] * 5), {"rest_ms": 595_000})
        sink = Sink()
        met.write_pcm(sink, met.plan(full))
        self.assertEqual(sink.total, 345_600_044)
        self.assertLessEqual(sink.largest, 96_000)
        full["sections"][-1]["rest_ms"] += 1
        with self.assertRaises(ValueError):
            met.plan(full)


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private-chart.json"
        self.source.write_text(json.dumps(chart(part(240, 2, 1))))
        self.output = self.root / "private-track.wav"

    def invoke(self, *args, ok=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = met.main([str(self.source)] + list(map(str, args)))
        self.assertEqual(code, 0 if ok else 2)
        self.assertNotIn(str(self.root), out.getvalue() + err.getvalue())
        self.assertNotIn("private-", out.getvalue() + err.getvalue())
        if ok:
            self.assertEqual(err.getvalue(), "")
        else:
            self.assertTrue(err.getvalue())
            self.assertEqual(out.getvalue(), "")
        return out.getvalue()

    def test_preview_writes_nothing_and_matches_saved_file(self):
        schedule = json.loads(self.invoke())
        self.assertEqual(schedule["format"], "ski-metronome-v1")
        self.assertIn("作成していません", self.invoke("--text"))
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(json.loads(self.invoke("--wav", self.output)), schedule)
        self.assertEqual(self.output.stat().st_size, schedule["wav_bytes"])
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})

    def test_invalid_input_and_destination(self):
        self.invoke("--wav", self.root / "private-bad.txt", ok=False)
        self.invoke("--wav", self.root / "absent" / self.output.name, ok=False)
        for invalid in (b'{"format":"ski-chart-v1","sections":[]}', b'[' * 70_000, b'\xff'):
            self.source.write_bytes(invalid)
            self.invoke("--wav", self.output, ok=False)
            self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_duplicate_output_does_not_silently_change_the_destination(self):
        err = io.StringIO()
        with self.assertRaises(SystemExit) as failure, redirect_stderr(err):
            met.main([str(self.source), "--wav", str(self.output), "--wav", str(self.root / "other.wav")])
        self.assertEqual(failure.exception.code, 2)
        self.assertNotIn("private-", err.getvalue())
        self.assertNotIn(str(self.root), err.getvalue())
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_existing_file_and_concurrent_creation_are_preserved(self):
        def create_while_saving(_, destination):
            destination.write_bytes(b"concurrent")
            raise FileExistsError

        with patch.object(met.os, "link", side_effect=create_while_saving):
            self.invoke("--wav", self.output, ok=False)
        self.invoke("--wav", self.output, ok=False)
        self.assertEqual(self.output.read_bytes(), b"concurrent")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})

    def test_failed_write_sync_and_publication_leave_no_file(self):
        def partial(stream, _):
            stream.write(b"partial")
            raise OSError

        for failure in (patch.object(met, "write_pcm", partial),
                        patch.object(met.os, "fsync", side_effect=OSError),
                        patch.object(met.os, "link", side_effect=OSError)):
            with failure:
                self.invoke("--wav", self.output, ok=False)
            self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
