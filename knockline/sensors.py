"""Read-only Linux IIO sysfs polling. Channel reads are sequential, not simultaneous."""
import math
from pathlib import Path

G = 9.80665


class SensorFault(ValueError):
    pass


class IIO:
    def __init__(self, directory):
        self.directory = Path(directory)
        try:
            self.name = self._text("name")
            if not self.name or len(self.name) > 80:
                raise SensorFault("Invalid IIO device name")
            self.scales = [self._attribute(axis, "scale", required=True) for axis in "xyz"]
            self.offsets = [self._attribute(axis, "offset", required=False) for axis in "xyz"]
            if any(not 0 < v <= 100 for v in self.scales):
                raise SensorFault("Invalid acceleration scale")
        except (OSError, ValueError) as exc:
            raise SensorFault("IIO metadata is unavailable or invalid") from exc

    def _text(self, name):
        with (self.directory / name).open() as file:
            value = file.read(257)
        if len(value) > 256:
            raise SensorFault("IIO attribute is too long")
        return value.strip()

    def _attribute(self, axis, attribute, required):
        specific = f"in_accel_{axis}_{attribute}"
        shared = f"in_accel_{attribute}"
        name = specific if (self.directory / specific).exists() else shared
        if not (self.directory / name).exists() and not required:
            return 0.0
        value = float(self._text(name))
        if not math.isfinite(value):
            raise SensorFault("Nonfinite IIO attribute")
        return value

    def read(self):
        try:
            # Fail closed if someone reconfigures the scale/offset mid-session.
            if self.scales != [self._attribute(a, "scale", True) for a in "xyz"] or self.offsets != [self._attribute(a, "offset", False) for a in "xyz"]:
                raise SensorFault("IIO scale or offset changed; start a new recording")
            raw = [int(self._text(f"in_accel_{axis}_raw")) for axis in "xyz"]
            values = [(r + offset) * scale / G for r, offset, scale in zip(raw, self.offsets, self.scales)]
            if any(not math.isfinite(v) or abs(v) > 32 for v in values):
                raise SensorFault("IIO acceleration outside parser bounds")
            return values
        except (OSError, ValueError, OverflowError) as exc:
            raise SensorFault("IIO sample could not be read; no zero sample substituted") from exc

    def metadata(self):
        return {"kind": "linux_iio_poll", "device": self.name, "scale_ms2": self.scales, "offset_raw": self.offsets,
                "note": "Sequential sysfs reads; software poll timestamps; no FIFO or simultaneous-axis guarantee"}
