"""Reproducible synthetic recordings run through the production detector and store."""
import hashlib
import json
import math
import tempfile
from pathlib import Path

from .core import Detector, Overview, Policy
from .storage import Store

CATALOG = {
    "tap": ("Three workbench taps", "Three damped bursts, with quiet space between them. Synthetic acceleration, not a physical measurement."),
    "motor": ("A 12 Hz vibration", "A synthetic 12 Hz signal sustained for nine seconds. Periodic capture resumes after each cooldown."),
    "gap": ("A sensor disappears", "The input disappears during a burst, then returns. The open capture is marked incomplete and the baseline must warm up again."),
    "quiet": ("A quiet baseline", "Small synthetic background motion stays below the trigger. No event is invented to fill the list.")
}


def samples(name):
    if name not in CATALOG:
        raise ValueError("Unknown scenario")
    for i in range(1200):
        t = i / 50
        if name == "gap" and 174 <= i < 205:
            yield i + 1, i * 20_000_000, None
            continue
        x = 0.004 * math.sin(2 * math.pi * 2.3 * t)
        y = 0.003 * math.cos(2 * math.pi * 1.7 * t)
        z = 1 + 0.004 * math.sin(2 * math.pi * 3.1 * t)
        if name in ("tap", "gap"):
            for start in ((3, 10, 18) if name == "tap" else (3, 11, 20)):
                age = t - start
                if 0 <= age < 1.5:
                    envelope = 0.85 * math.exp(-4 * age)
                    x += 0.48 * envelope * math.sin(2 * math.pi * 8 * age)
                    z += envelope * math.sin(2 * math.pi * 12 * age)
        if name == "motor" and 6 <= t < 15:
            z += 0.42 * math.sin(2 * math.pi * 12 * t)
        yield i + 1, i * 20_000_000, [x, y, z]


def run_demo(name, store, deterministic=True):
    policy = Policy()
    detector = Detector(policy)
    title, description = CATALOG[name]
    sid = store.start(title, {"kind": "synthetic", "description": description}, policy, session_id="demo-" + name if deterministic else None)
    overview, faults = Overview(), 0
    broken = False
    for seq, t_ns, axes in samples(name):
        if axes is None:
            faults += 1
            if not broken:
                for event in detector.discontinuity():
                    store.put(sid, event)
                overview.gap(t_ns)
            broken = True
            continue
        broken = False
        row, events = detector.push(seq, t_ns, axes)
        overview.add(row)
        for event in events:
            store.put(sid, event)
    for event in detector.finish():
        store.put(sid, event)
    overview.flush()
    stats = {"valid_samples": detector.samples, "faulted_polls": faults, "discontinuities": detector.gaps,
             "duration_s": 23.98, "overview": overview.points, "overview_truncated": overview.truncated}
    store.finish(sid, stats)
    exported = store.export(sid)
    if deterministic:
        exported["session"]["started_unix_s"] = 0  # Synthetic time, deterministic export.
    return exported["session"]


def bundle():
    with tempfile.TemporaryDirectory(prefix="knockline-demo-") as folder:
        store = Store(Path(folder) / "capture.sqlite")
        try:
            sessions = [run_demo(name, store) for name in CATALOG]
        finally:
            store.close()
    fingerprint = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        fingerprint.update(("knockline/" + path.name + "\n").encode())
        fingerprint.update(path.read_bytes())
        fingerprint.update(b"\n")
    return {"schema": "knockline-demo-v1", "source_sha256": fingerprint.hexdigest(), "sessions": sessions}


def export(path):
    data = bundle()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    return {"output": str(path), "events": {s["id"]: len(s["events"]) for s in data["sessions"]}}
