"""Best-effort polling; filesystem stalls and process loss are explicit limitations."""
import time

from .core import Detector, Overview
from .sensors import SensorFault


def record(sensor, store, policy, seconds, clock=time.monotonic_ns, sleep=time.sleep):
    detector = Detector(policy)
    sid = store.start("Local accelerometer recording", sensor.metadata(), policy)
    origin = clock()
    deadline = origin
    period = round(1e9 / policy.rate_hz)
    overview, faults, seq, status = Overview(), 0, 0, "complete"
    broken = False
    try:
        while clock() - origin < seconds * 1e9:
            seq += 1
            try:
                axes = sensor.read()
            except SensorFault:
                faults += 1
                if not broken:
                    for event in detector.discontinuity():
                        store.put(sid, event)
                    overview.gap(clock() - origin)
                broken = True
            else:
                broken = False
                row, events = detector.push(seq, clock() - origin, axes)
                overview.add(row)
                for event in events:
                    store.put(sid, event)
            deadline += period
            now = clock()
            if deadline < now:
                deadline = now
            sleep(max(0, (deadline - now) / 1e9))
    except KeyboardInterrupt:
        status = "interrupted"
    except Exception:
        # Preserve already finalized events and make failure visible on reopening.
        overview.flush()
        store.finish(sid, {"valid_samples": detector.samples, "faulted_polls": faults,
                           "discontinuities": detector.gaps, "duration_s": (clock() - origin) / 1e9,
                           "overview": overview.points, "overview_truncated": overview.truncated}, "failed")
        raise
    overview.flush()
    stats = {"valid_samples": detector.samples, "faulted_polls": faults, "discontinuities": detector.gaps,
             "duration_s": (clock() - origin) / 1e9, "overview": overview.points, "overview_truncated": overview.truncated}
    try:
        for event in detector.finish():
            store.put(sid, event)
    except Exception:
        store.finish(sid, stats, "failed")
        raise
    store.finish(sid, stats, status)
    return sid
