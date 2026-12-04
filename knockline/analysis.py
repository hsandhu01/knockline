"""Bounded Hann-window DFT of the most energetic centered acceleration axis."""
import math
from statistics import median


def analyze(event, rate_hz):
    rows = event["samples"]
    values = [[row[index] for row in rows] for index in (2, 3, 4)]
    means = [sum(axis) / len(axis) for axis in values]
    centered = [[v - mean for v in axis] for axis, mean in zip(values, means)]
    energies = [sum(v * v for v in axis) for axis in centered]
    axis_index = max(range(3), key=lambda i: energies[i])
    steps = [(b[1] - a[1]) / 1e9 for a, b in zip(rows, rows[1:])]
    effective_rate = 1 / median(steps) if steps else rate_hz
    jitter = max((abs(dt * rate_hz - 1) for dt in steps), default=0)
    reliable = len(rows) >= 32 and jitter <= 0.1 and abs(effective_rate / rate_hz - 1) <= 0.1
    bins = []
    # Cap computation and avoid implying uniformly sampled analysis on irregular input.
    if reliable:
        signal = centered[axis_index][:256]
        # Recenter the analyzed prefix when the full capture exceeds 256 samples.
        mean = sum(signal) / len(signal)
        signal = [value - mean for value in signal]
        size = len(signal)
        window = [0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)) for i in range(size)]
        gain = sum(window)
        for k in range(1, size // 2 + 1):
            real = sum(v * w * math.cos(2 * math.pi * k * i / size) for i, (v, w) in enumerate(zip(signal, window)))
            imag = sum(v * w * math.sin(2 * math.pi * k * i / size) for i, (v, w) in enumerate(zip(signal, window)))
            amplitude = math.hypot(real, imag) * (1 if size % 2 == 0 and k == size // 2 else 2) / gain
            bins.append([k * effective_rate / size, amplitude])
    peak = max(bins, key=lambda pair: pair[1]) if bins else None
    return {"peak_g": max(row[5] for row in rows), "rms_g": math.sqrt(sum(row[5] ** 2 for row in rows) / len(rows)),
            "duration_s": (rows[-1][1] - rows[0][1]) / 1e9, "axis": "xyz"[axis_index],
            "effective_rate_hz": effective_rate, "max_interval_error_pct": jitter * 100,
            "spectrum_valid": reliable, "spectrum_reason": None if reliable else "Requires at least 32 samples and intervals within 10% of the requested rate",
            "bins": bins, "dominant_hz": peak[0] if peak else None}
