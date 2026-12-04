# Knockline

**Keep what happened before the knock.** A motion-event recorder with a rolling pre-trigger buffer, durable finalized captures, three-axis replay, and inspectable signal analysis.

A standalone hardware and signal-processing project by Harry Sandhu.

[Explore the public inspector](https://knockline-hsandhu.sandhu007.chatgpt.site) · [Connect a sensor](docs/hardware.md) · [Capture semantics](docs/architecture.md)

![Knockline signal workbench with a synthetic tap recording](docs/desktop.png)

## Run without hardware

Requires **Python 3.10+**, including its standard-library SQLite module. No Python packages, accounts, build tools, or external services are required to record or inspect a session.

```sh
git clone https://github.com/hsandhu01/knockline.git
cd knockline
python3 -m knockline serve
```

Open **http://127.0.0.1:4220**. Four clearly labeled synthetic recordings are included:

| Recording | Result |
| --- | --- |
| Three workbench taps | Three complete captures, each preserving 50 samples before the trigger and 100 after it. |
| A 12 Hz vibration | Three captures during sustained vibration; the dominant frequency estimate is approximately 11.9 Hz at the available bin spacing. |
| A sensor disappears | Three captures; the first ends early with `sensor_fault`. Thirty-one failed polls are counted without fabricated acceleration values. |
| A quiet baseline | Zero events; low motion is an observable result. |

Select an event, scrub or play its samples, toggle acceleration axes, inspect the frequency spectrum, or export a captured window. The **review threshold** changes the visual guide and above-line count; it does not rerun the trigger detector or alter the stored event.

**No physical Raspberry Pi or accelerometer was connected during verification.** The adapter is implemented and tested against temporary Linux IIO file fixtures. The hosted inspector contains synthetic recordings and cannot connect to a private Pi. Physical hardware compatibility, mounting, calibration, and real sampling quality remain unverified.

## Record from a Raspberry Pi

Knockline reads an **already configured Linux IIO accelerometer**. The Linux ADXL345 driver is an example interface; other devices must expose the same axis/scale contract. A Raspberry Pi has no implied built-in accelerometer. Driver availability and configuration depend on your board, OS, kernel, and sensor.

After following the [hardware guide](docs/hardware.md):

```sh
python3 -m knockline record \
  --device /sys/bus/iio/devices/iio:device0 \
  --seconds 30
```

The command prints the session ID and capture summary. It reads device attributes, converts m/s² to g, and writes finalized events into ignored `.data/knockline.sqlite`. It does not install drivers, change sensor settings, enable interfaces, control outputs, or modify system configuration.

Inspect the returned session ID:

```sh
python3 -m knockline serve --session YOUR_SESSION_ID
```

This serves a verified **snapshot** of that recording at localhost:4220. It is not a streaming sensor connection. If your Pi has no desktop, forward the loopback inspector from your computer:

```sh
ssh -L 4220:127.0.0.1:4220 YOUR_PI_USER@YOUR_PI_HOST
```

Or export the recording and import it into the browser inspector:

```sh
python3 -m knockline export YOUR_SESSION_ID --output .data/session.json
```

Imported files are processed in the browser, with no upload or analytics call. The inspector validates sample bounds, ordering, window consistency, and per-event sample checksums before accepting the recording. Frequency analysis is recomputed from its samples. Source labels and metadata are declarations, not authenticated proof of origin. The public hosting provider still serves page requests.

## How a capture works

1. Read X/Y/Z values and timestamp the completed software poll using a monotonic clock.
2. Track a slow gravity/orientation baseline with an exponential filter; compute the vector magnitude of acceleration relative to that baseline.
3. Keep one second of recent samples in a bounded ring while warming up the filter.
4. Trigger after two consecutive samples meet the capture threshold, **0.18 g by default**.
5. Preserve the ring, trigger sample, and the next two seconds of samples. An uninterrupted default capture contains **151 samples**.
6. Commit the finalized capture to SQLite in one transaction, then enter a one-second cooldown before allowing another trigger.

Faults and sequence/timing discontinuities close an active capture as incomplete, clear the ring/filter, and require fresh warmup. End of input also marks an unfinished window incomplete; no zeros or padding are inserted. Sustained vibration can produce another capture after the prior window and cooldown finish.

The signal is **not orientation invariant**: changing sensor orientation relative to gravity can produce dynamic acceleration. The baseline filter removes slow drift but is not a calibrated motion/tilt separator.

## Evidence and durability

Finalized windows, including their sample payload and SHA-256 checksum, are stored atomically with SQLite WAL and `synchronous=FULL`. Reopening the database rechecks sample bytes before exporting. Tests cover a database-write failure and abrupt child-process exit after a committed capture.

**The rolling ring and active post-trigger window live in memory.** A crash can lose them. This is event storage, not a continuous durable black box. An unclosed session remains `recording` rather than being falsely labeled complete. A graceful interrupt flushes the active window as incomplete and marks the session interrupted.

The database has a prototype limit of 1,000 finalized events across all sessions; it refuses new captures at capacity without evicting old evidence. One process owns a recording. There is no background uploader, remote control channel, automatic retention, or multi-process capture scheduler.

Checksums cover sample sequence, relative nanoseconds, raw XYZ acceleration, and dynamic acceleration. They detect accidental changes to those bytes; they do not sign metadata, authenticate a device, or prevent someone from intentionally changing data and recomputing a hash. See [the binary sample contract](docs/architecture.md#portable-sample-contract).

## Frequency analysis

The inspector chooses the acceleration axis with the highest centered energy, subtracts its mean, and applies a Hann window and a bounded direct DFT. It reports a one-sided amplitude spectrum and the strongest bin. For captures longer than 256 samples, analysis uses the first 256 samples, recentered within that prefix. Peak and RMS dynamic acceleration use the entire captured window.

The frequency estimate is withheld for fewer than 32 samples or any observed interval more than 10% away from the requested polling interval. This is a software timing check, **not** proof of the sensor’s true sampling frequency, simultaneous axes, anti-alias filtering, or physical measurement accuracy. Sysfs polling may reread hardware samples, miss impulses, or alias vibrations. The dominant bin does not identify a defect, cause, or machine.

The overview keeps the maximum envelope value in each group of five valid polls, with explicit breaks at faults. It is a navigation aid; event waveforms retain every captured sample. An overview cap is reported in session metadata and the UI.

## Verification

**26 Python tests** cover trigger windows, isolated spikes, cooldown, sensor loss, clock/sequence discontinuities, incomplete windows, bounded peak-preserving overview, known-frequency/amplitude analysis, IIO scale/offset conversion, malformed device files, persistence, corrupted sample bytes, atomic failure, capacity, process exit, the actual device CLI, and HTTP file boundaries.

```sh
python3 -m unittest discover -s tests -v
python3 -m knockline export-demo
python3 scripts/build.py
```

With **Node 22+** for development verification:

```sh
node scripts/check-signal.mjs
```

That check compares Python and browser spectra for all nine demo captures, verifies identical binary sample hashes, and checks corrupt/unordered/oversized data and irregular timing. CI repeats tests, scenario generation, signal comparisons, and the static build on Python 3.10, 3.12, and 3.13.

Optional Chrome verification, with the preview running separately:

```sh
google-chrome --headless --no-sandbox \
  --remote-debugging-port=9556 \
  --user-data-dir=/tmp/knockline-chrome about:blank
node scripts/browser-check.mjs
```

Browser checks cover event selection, scrubbing/playback, threshold review, axes, frequency/fault/quiet states, import rejection, successful import/export, setup guidance, and a 390px layout. A separate browser fixture uses the real IIO adapter with temporary files and a controlled clock, then routes that recording through SQLite and the local HTTP snapshot API. It is software-contract evidence, not a hardware test.

## Limits and next hardware checks

Hardware polling is best effort, not real-time acquisition. Reads are sequential, can block in a driver, and include scheduling and persistence overhead. Sensor output rate must be checked independently. No IIO buffered/FIFO capture, kernel timestamp decoding, calibration routine, anti-alias guarantee, physical watchdog, live streaming, or autonomous diagnosis is implemented.

Recordings are limited to ten minutes and requested rates of 10–200 Hz. Higher requested rates are not a throughput claim. The inspector accepts session files up to 16 MB and 200,000 total sample rows; a very large local export can exceed that browser limit. Storage durability depends on the filesystem and device honoring synchronization; physical power-loss behavior has not been tested.

Before presenting a physical demonstration, verify the actual sensor’s units/axes, stationary gravity magnitude, mounting, output rate, capture timing, disconnection behavior, and recovered stored events on your board. See [the hardware checklist](docs/hardware.md#verify-on-the-actual-board).

MIT licensed. See [LICENSE](LICENSE).
