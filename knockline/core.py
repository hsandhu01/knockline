"""A single-owner streaming detector. No device access or wall-clock dependency."""
import hashlib
import math
import struct
from collections import deque
from dataclasses import asdict, dataclass


def number(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("Invalid " + label)
    return value


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid " + label)
    return value


@dataclass(frozen=True)
class Policy:
    rate_hz: int = 50
    threshold_g: float = 0.18
    pre_samples: int = 50
    post_samples: int = 100
    warmup_samples: int = 50
    confirmations: int = 2
    cooldown_samples: int = 50
    alpha: float = 0.04

    def __post_init__(self):
        integer(self.rate_hz, 10, 200, "rate")
        number(self.threshold_g, 0.02, 8, "threshold")
        for key in ("pre_samples", "post_samples", "warmup_samples", "confirmations", "cooldown_samples"):
            integer(getattr(self, key), 1, 400, key)
        number(self.alpha, 0.001, 0.5, "filter alpha")

    def json(self):
        return asdict(self)


def validate_sample(row):
    if not isinstance(row, list) or len(row) != 6:
        raise ValueError("A capture sample needs six fields")
    integer(row[0], 1, 1_000_000_000, "sequence")
    integer(row[1], 0, 86_400_000_000_000, "relative nanoseconds")
    for v in row[2:5]:
        number(v, -32, 32, "axis acceleration")
    number(row[5], 0, 120, "dynamic acceleration")
    return row


def sample_digest(rows):
    """SHA256 of big-endian uint64 seq/time and four IEEE754 doubles per row."""
    digest = hashlib.sha256()
    for row in rows:
        validate_sample(row)
        # JSON.stringify canonicalizes -0 to 0; use positive zero for both encoders.
        digest.update(struct.pack(">QQdddd", row[0], row[1], *(0.0 if v == 0 else v for v in row[2:])))
    return digest.hexdigest()


class Detector:
    def __init__(self, policy=None):
        self.policy = policy or Policy()
        self.history = deque(maxlen=self.policy.pre_samples)
        self.baseline = None
        self.warm = self.hits = self.cooldown = 0
        self.last_seq = self.last_time = None
        self.active = None
        self.event_count = 0
        self.gaps = 0
        self.samples = 0
        self.broken = False

    def _finish(self, reason):
        event, self.active = self.active, None
        event["end_reason"] = reason
        event["complete"] = reason == "post_window_complete"
        event["sha256"] = sample_digest(event["samples"])
        self.cooldown = self.policy.cooldown_samples
        return event

    def discontinuity(self, reason="sensor_fault"):
        if reason not in ("sensor_fault", "timing_gap", "sequence_gap"):
            raise ValueError("Unknown discontinuity")
        self.gaps += 1
        finished = [self._finish(reason)] if self.active else []
        self.history.clear()
        self.baseline = None
        self.warm = self.hits = self.cooldown = 0
        self.broken = True
        return finished

    def push(self, seq, t_ns, axes):
        integer(seq, 1, 1_000_000_000, "sequence")
        integer(t_ns, 0, 86_400_000_000_000, "relative nanoseconds")
        if not isinstance(axes, (tuple, list)) or len(axes) != 3:
            raise ValueError("Three axes are required")
        for value in axes:
            number(value, -32, 32, "axis acceleration")
        if self.last_seq is not None and (seq <= self.last_seq or t_ns <= self.last_time):
            raise ValueError("Sample sequence and time must increase")
        finished = []
        if self.last_seq is not None and not self.broken:
            if seq != self.last_seq + 1:
                finished += self.discontinuity("sequence_gap")
            elif t_ns - self.last_time > 3 * 1_000_000_000 / self.policy.rate_hz:
                finished += self.discontinuity("timing_gap")
        self.last_seq, self.last_time = seq, t_ns
        self.broken = False
        self.samples += 1
        if self.baseline is None:
            self.baseline = list(axes)
        dynamic = math.sqrt(sum((value - base) ** 2 for value, base in zip(axes, self.baseline)))
        self.baseline = [base + self.policy.alpha * (value - base) for value, base in zip(axes, self.baseline)]
        row = [seq, t_ns, *axes, dynamic]
        if self.active:
            self.active["samples"].append(row)
            self.active["post_captured"] += 1
            if self.active["post_captured"] == self.policy.post_samples:
                finished.append(self._finish("post_window_complete"))
        elif self.warm >= self.policy.warmup_samples and not self.cooldown:
            self.hits = self.hits + 1 if dynamic >= self.policy.threshold_g else 0
            if self.hits >= self.policy.confirmations:
                self.event_count += 1
                self.active = {"number": self.event_count, "trigger_seq": seq, "trigger_ns": t_ns,
                               "pre_captured": len(self.history), "post_captured": 0,
                               "samples": list(self.history) + [row]}
                self.hits = 0
        else:
            self.hits = 0
            if self.cooldown:
                self.cooldown -= 1
        self.warm += 1
        self.history.append(row)
        return row, finished

    def finish(self):
        return [self._finish("end_of_input")] if self.active else []


class Overview:
    """Five-valid-poll peak buckets. Fault markers split buckets; output is bounded."""
    def __init__(self, limit=25000):
        self.points, self.pending = [], []
        self.limit, self.truncated = limit, False

    def _append(self, point):
        if len(self.points) < self.limit:
            self.points.append(point)
        else:
            self.truncated = True

    def flush(self):
        if self.pending:
            self._append([self.pending[-1][0], max(p[1] for p in self.pending)])
            self.pending.clear()

    def add(self, row):
        self.pending.append([row[1] / 1e9, row[5]])
        if len(self.pending) == 5:
            self.flush()

    def gap(self, t_ns):
        self.flush()
        self._append([t_ns / 1e9, None])
