import copy
import json
import math
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from knockline.analysis import analyze
from knockline.core import Detector, Overview, Policy, sample_digest
from knockline.demo import bundle, run_demo
from knockline.record import record
from knockline.sensors import G, IIO, SensorFault
from knockline.server import make_server
from knockline.storage import Store


def event_fixture():
    d = Detector()
    events = []
    for i in range(230):
        z = 1 + (0.42 * math.sin(2 * math.pi * 12 * i / 50) if 80 <= i < 220 else 0)
        _, done = d.push(i + 1, i * 20_000_000, [0, 0, z])
        events += done
    return events[0]


def sensor_fixture(folder):
    p = Path(folder)
    for name, value in {"name": "fixture-adxl345", "in_accel_scale": str(G / 256),
                        "in_accel_x_raw": "0", "in_accel_y_raw": "0", "in_accel_z_raw": "256"}.items():
        (p / name).write_text(value + "\n")
    return IIO(p)


class DetectorTests(unittest.TestCase):
    def test_policy_rejects_nonfinite_bool_and_unbounded_settings(self):
        for values in ({"rate_hz": True}, {"rate_hz": 500}, {"threshold_g": float("nan")}, {"post_samples": 999}, {"alpha": 0}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Policy(**values)

    def test_full_event_keeps_pre_trigger_and_exact_post_window(self):
        event = event_fixture()
        self.assertEqual((event["pre_captured"], event["post_captured"], len(event["samples"])), (50, 100, 151))
        self.assertEqual(event["samples"][50][0], event["trigger_seq"])
        self.assertEqual(event["trigger_ns"] - event["samples"][0][1], 1_000_000_000)
        self.assertTrue(event["complete"])
        self.assertEqual(sample_digest(event["samples"]), event["sha256"])

    def test_quiet_data_and_one_sample_spike_do_not_trigger(self):
        d = Detector()
        for i in range(500):
            _, events = d.push(i + 1, i * 20_000_000, [0, 0, 2 if i == 100 else 1])
            self.assertEqual(events, [])
        self.assertEqual(d.finish(), [])
        self.assertLessEqual(len(d.history), 50)

    def test_sensor_fault_truncates_event_and_requires_new_warmup(self):
        d = Detector()
        for i in range(100):
            d.push(i + 1, i * 20_000_000, [0, 0, 1 if i < 80 else 1.5])
        events = d.discontinuity("sensor_fault")
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["complete"])
        self.assertEqual(events[0]["end_reason"], "sensor_fault")
        for i in range(100, 149):
            d.push(i + 2, i * 20_000_000, [0, 0, 1 + (i % 2)])
            self.assertIsNone(d.active)
        self.assertEqual(d.gaps, 1)  # Missing poll not double-counted as a sequence gap.

    def test_timing_gap_does_not_bridge_capture_windows(self):
        d = Detector()
        for i in range(100):
            d.push(i + 1, i * 20_000_000, [0, 0, 1 if i < 80 else 1.5])
        row, events = d.push(101, 3_000_000_000, [0, 0, 1])
        self.assertEqual(events[0]["end_reason"], "timing_gap")
        self.assertLess(events[0]["samples"][-1][1], row[1])
        self.assertEqual(len(d.history), 1)

    def test_invalid_or_reversed_sample_does_not_advance_state(self):
        d = Detector()
        d.push(1, 0, [0, 0, 1])
        for args in ((1, 1, [0, 0, 1]), (2, 0, [0, 0, 1]), (2, 20_000_000, [0, float("nan"), 1]), (True, 20, [0, 0, 1])):
            with self.assertRaises(ValueError):
                d.push(*args)
        self.assertEqual(d.samples, 1)
        self.assertEqual(d.last_seq, 1)

    def test_binary_digest_normalizes_signed_zero_for_json_round_trips(self):
        self.assertEqual(sample_digest([[1, 0, -0.0, 0.0, 1.0, -0.0]]), sample_digest([[1, 0, 0.0, -0.0, 1.0, 0.0]]))

    def test_end_of_input_marks_incomplete_without_padding_samples(self):
        d = Detector()
        for i in range(86):
            d.push(i + 1, i * 20_000_000, [0, 0, 1 if i < 80 else 1.5])
        event = d.finish()[0]
        self.assertFalse(event["complete"])
        self.assertEqual(event["end_reason"], "end_of_input")
        self.assertLess(event["post_captured"], 100)
        self.assertEqual(len(event["samples"]), 1 + event["pre_captured"] + event["post_captured"])

    def test_cooldown_prevents_immediate_retrigger(self):
        d = Detector()
        completions = []
        for i in range(500):
            z = 1 if i < 80 else (1 + (0.5 if i % 4 < 2 else -0.5))
            _, events = d.push(i + 1, i * 20_000_000, [0, 0, z])
            completions += events
        self.assertGreaterEqual(len(completions), 2)
        for a, b in zip(completions, completions[1:]):
            self.assertGreaterEqual(b["trigger_seq"] - a["trigger_seq"], 152)


class AnalysisTests(unittest.TestCase):
    def test_known_sine_frequency_amplitude_and_gravity_removal(self):
        rows = [[i + 1, i * 20_000_000, 0, 0, 1 + 0.42 * math.sin(2 * math.pi * 12 * i / 50), 0] for i in range(151)]
        a = analyze({"samples": rows}, 50)
        self.assertTrue(a["spectrum_valid"])
        self.assertEqual(a["axis"], "z")
        self.assertAlmostEqual(a["dominant_hz"], 12, delta=.2)
        self.assertAlmostEqual(max(b[1] for b in a["bins"]), .42, delta=.06)

    def test_irregular_or_short_capture_withholds_frequency_estimate(self):
        event = event_fixture()
        event["samples"][90][1] += 7_000_000
        self.assertFalse(analyze(event, 50)["spectrum_valid"])
        self.assertIsNone(analyze(event, 50)["dominant_hz"])
        self.assertEqual(analyze({"samples": event["samples"][:10]}, 50)["bins"], [])


class OverviewTests(unittest.TestCase):
    def test_bucket_keeps_a_brief_peak_and_gap_breaks_the_signal(self):
        overview = Overview()
        for i in range(5):
            overview.add([i + 1, i * 20_000_000, 0, 0, 1, 1.5 if i == 1 else 0])
        self.assertEqual(overview.points, [[.08, 1.5]])
        overview.add([6, 100_000_000, 0, 0, 1, .2])
        overview.gap(120_000_000)
        self.assertEqual(overview.points[-2:], [[.1, .2], [.12, None]])

    def test_overview_capacity_is_explicit_and_does_not_grow(self):
        overview = Overview(limit=2)
        for i in range(5):
            overview.gap(i * 20_000_000)
        self.assertEqual(len(overview.points), 2)
        self.assertTrue(overview.truncated)


class SensorTests(unittest.TestCase):
    def test_shared_scale_and_axis_offset_are_converted_from_ms2_to_g(self):
        with tempfile.TemporaryDirectory() as folder:
            sensor_fixture(folder)
            p = Path(folder)
            (p / "in_accel_x_offset").write_text("10")
            (p / "in_accel_x_raw").write_text("118")
            sensor = IIO(p)
            before = {f.name: f.read_bytes() for f in p.iterdir()}
            self.assertEqual(sensor.read(), [.5, 0, 1])
            self.assertEqual(before, {f.name: f.read_bytes() for f in p.iterdir()})

    def test_missing_malformed_and_changed_sensor_files_are_faults(self):
        with tempfile.TemporaryDirectory() as folder:
            sensor = sensor_fixture(folder)
            p = Path(folder)
            for value in ("nan", "junk", "10000000000000000000000000000"):
                (p / "in_accel_x_raw").write_text(value)
                with self.assertRaises(SensorFault):
                    sensor.read()
            (p / "in_accel_x_raw").unlink()
            with self.assertRaises(SensorFault):
                sensor.read()
            sensor_fixture(folder)
            (p / "in_accel_scale").write_text("0.04")
            with self.assertRaises(SensorFault):
                sensor.read()

    def test_nonfinite_or_zero_metadata_is_rejected(self):
        for scale in ("nan", "0", "inf", "-1"):
            with tempfile.TemporaryDirectory() as folder:
                sensor_fixture(folder)
                (Path(folder) / "in_accel_scale").write_text(scale)
                with self.assertRaises(SensorFault):
                    IIO(folder)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "events.sqlite"
        self.store = Store(self.path)
        self.sid = self.store.start("Fixture recording", {"kind": "synthetic"}, Policy())

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_finalized_capture_survives_connection_restart(self):
        event = event_fixture()
        self.store.put(self.sid, event)
        self.store.close()
        self.store = Store(self.path)
        data = self.store.export(self.sid)["session"]
        self.assertEqual(data["events"][0]["samples"], event["samples"])
        self.assertEqual(data["status"], "recording")  # Process loss cannot falsely finalize a session.

    def test_injected_write_failure_keeps_no_partial_event(self):
        self.store.db.executescript("CREATE TRIGGER reject_event BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'fixture storage failure'); END;")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.put(self.sid, event_fixture())
        self.assertEqual(self.store.export(self.sid)["session"]["events"], [])

    def test_changed_sample_fails_on_write_and_export(self):
        event = event_fixture()
        changed = copy.deepcopy(event)
        changed["samples"][0][2] += .1
        with self.assertRaises(ValueError):
            self.store.put(self.sid, changed)
        self.store.put(self.sid, event)
        with self.store.db:
            self.store.db.execute("UPDATE events SET body=?", (json.dumps(changed),))
        with self.assertRaises(ValueError):
            self.store.export(self.sid)

    def test_capacity_refuses_new_capture_without_eviction(self):
        event = event_fixture()
        self.store.put(self.sid, event)
        event2 = copy.deepcopy(event)
        event2["number"] = 2
        with patch("knockline.storage.MAX_EVENTS", 1), self.assertRaises(ValueError):
            self.store.put(self.sid, event2)
        self.assertEqual(len(self.store.export(self.sid)["session"]["events"]), 1)

    def test_finished_recording_cannot_accept_more_events(self):
        self.store.finish(self.sid, {"fixture": True})
        with self.assertRaises(ValueError):
            self.store.put(self.sid, event_fixture())

    def test_finalized_capture_survives_abrupt_child_process_exit(self):
        event = event_fixture()
        script = "import os,sys,json; from knockline.storage import Store; s=Store(sys.argv[1]); s.put(sys.argv[2],json.load(sys.stdin)); os._exit(0)"
        subprocess.run([sys.executable, "-c", script, str(self.path), self.sid], input=json.dumps(event), text=True, check=True)
        self.assertEqual(self.store.export(self.sid)["session"]["events"][0]["sha256"], event["sha256"])


class IntegrationTests(unittest.TestCase):
    def test_demo_has_expected_events_and_fault_evidence(self):
        data = bundle()
        tap, motor, gap, quiet = data["sessions"]
        self.assertEqual([len(s["events"]) for s in data["sessions"]], [3, 3, 3, 0])
        self.assertTrue(all(e["complete"] for e in tap["events"]))
        self.assertEqual(gap["events"][0]["end_reason"], "sensor_fault")
        self.assertEqual(gap["stats"]["faulted_polls"], 31)
        self.assertEqual(gap["stats"]["discontinuities"], 1)
        for event in motor["events"]:
            self.assertAlmostEqual(event["analysis"]["dominant_hz"], 12, delta=.2)

    def test_actual_iio_adapter_record_loop_and_database_with_fake_clock(self):
        with tempfile.TemporaryDirectory() as folder:
            sensor = sensor_fixture(folder)
            class Clock:
                now = 0
                def clock(self):
                    return self.now
                def sleep(self, seconds):
                    self.now += max(1, round(seconds * 1e9))
                    z = 256 + (110 if 1.6 <= self.now / 1e9 < 2.1 else 0)
                    (Path(folder) / "in_accel_z_raw").write_text(str(z))
            clock = Clock()
            store = Store(Path(folder) / "store.sqlite")
            try:
                sid = record(sensor, store, Policy(), 4, clock=clock.clock, sleep=clock.sleep)
                result = store.export(sid)["session"]
                self.assertEqual(result["stats"]["valid_samples"], 200)
                self.assertEqual(len(result["events"]), 1)
                self.assertEqual(result["source"]["kind"], "linux_iio_poll")
                self.assertTrue(result["events"][0]["complete"])
            finally:
                store.close()

    def test_device_cli_accepts_file_fixture_without_hardware(self):
        with tempfile.TemporaryDirectory() as folder:
            sensor_fixture(folder)
            database = str(Path(folder) / "store.sqlite")
            result = subprocess.run([sys.executable, "-m", "knockline", "record", "--device", folder, "--database", database, "--seconds", ".12"], capture_output=True, text=True, check=True)
            output = json.loads(result.stdout)
            self.assertGreater(output["stats"]["valid_samples"], 0)
            self.assertEqual(output["events"], 0)

    def test_preview_api_uses_snapshot_and_never_serves_private_files(self):
        server = make_server(0, {"schema": "fixture"})
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urllib.request.urlopen(base + "/api/session") as response:
                self.assertEqual(json.load(response), {"schema": "fixture"})
            for path in ("/.data/knockline.sqlite", "/knockline/core.py", "/../README.md", "/%2e%2e/README.md"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + path)
                self.assertEqual(error.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
