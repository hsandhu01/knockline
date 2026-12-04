"""Browser test fixture. Real IIO adapter; temporary fake files and clock, no hardware."""
import json
import math
import signal
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from knockline.core import Policy
from knockline.record import record
from knockline.sensors import G, IIO
from knockline.server import make_server
from knockline.storage import Store

with tempfile.TemporaryDirectory(prefix="knockline-browser-fixture-") as folder:
    root = Path(folder)
    for name, value in {"name": "fixture-adxl345", "in_accel_scale": str(G / 256), "in_accel_x_raw": "0",
                        "in_accel_y_raw": "0", "in_accel_z_raw": "256"}.items():
        (root / name).write_text(value + "\n")
    class Clock:
        now = 0
        def clock(self):
            return self.now
        def sleep(self, seconds):
            self.now += max(1, round(seconds * 1e9))
            t = self.now / 1e9
            z = 256 + (round(110 * math.sin(2 * math.pi * 12 * t)) if 1.6 <= t < 3 else 0)
            (root / "in_accel_z_raw").write_text(str(z))
    clock = Clock()
    store = Store(root / "captures.sqlite")
    try:
        sid = record(IIO(root), store, Policy(), 4, clock=clock.clock, sleep=clock.sleep)
        snapshot = store.export(sid)
    finally:
        store.close()
    server = make_server(0, snapshot)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.05), daemon=True)
    thread.start()
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    print(json.dumps({"port": server.server_port}), flush=True)
    try:
        stop.wait()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
