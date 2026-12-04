# Capture semantics and resource boundaries

```mermaid
flowchart LR
  I[Configured Linux IIO device] --> P[Read-only sequential poll]
  P --> G[Gravity baseline and dynamic envelope]
  G --> R[Bounded rolling pre-trigger ring]
  R --> T[Consecutive-sample trigger]
  T --> W[Bounded post-trigger window]
  W --> D[(Atomic finalized SQLite event)]
  D --> E[Verified session export]
  E --> B[Browser validation and replay]
  B --> F[Recomputed Hann spectrum]
```

## Detector state

`Detector` has a single owner. Its inputs are a strictly increasing sequence number, a strictly increasing monotonic relative timestamp, and three finite acceleration values in g. Values outside ±32 g or reversed input fail before state advances.

The baseline begins at the first valid vector and updates as `baseline += alpha × (sample - baseline)` for each axis, with alpha 0.04 by default. The dynamic envelope is the vector norm of the current sample minus the **previous** baseline. This is a simple high-pass response; it cannot distinguish tilt from translational motion.

The first 50 valid samples warm up the baseline. Two consecutive dynamic values at or above 0.18 g start a capture. The trigger is timestamped at the confirming sample, not retroactively at the first exceedance. The ring contains up to 50 samples before that sample. The next 100 valid samples finish the event. Trigger checks are disabled while an event is open and during the following 50-sample cooldown.

These counts are the default 50 Hz policy. The CLI derives pre/post/warmup/cooldown counts from a requested rate of 10–200 Hz. Sampling is best effort. Actual elapsed windows are shown from timestamps, while capture completion follows sample counts.

An input fault closes an open event with `sensor_fault`; a skipped sequence or interval longer than three requested periods closes it with the corresponding discontinuity reason. The ring, baseline, confirmation count, and cooldown reset. Input time/sequence must still increase after reset. Faulted polls produce no acceleration row; repeated faults in one outage count as multiple failed polls but a single discontinuity. A source returning to service must warm up again.

End of input or graceful interruption closes the open event as `end_of_input`. Complete windows have exactly the configured post-sample count. Incomplete windows are never padded.

## Persistence boundary

The ring and open window live in memory. A finalized event is serialized, sample-hashed, and inserted in one SQLite transaction. The database uses WAL and FULL synchronization. It stores one row per event containing the complete bounded sample payload; there is no partial sample-table append that could look like a complete capture.

The session row is created before polling. A clean finish records summary counts and status. An exception marks it failed where the database remains usable; an abrupt process exit leaves it `recording`, which the inspector labels **Not finalized**. Finalized prior events remain exportable. A recording that stays active in the database after a crash is not automatically resumed.

The database refuses new events after 1,000 total finalized captures. No eviction or compaction occurs. The recorder stops on storage failure rather than continuing to claim successful evidence capture. Synchronization still depends on filesystem/device behavior; no physical power-cut test is claimed.

## Memory and work limits

Policy pre/post counts are capped at 400 each, making an event at most 801 rows. A CLI recording lasts at most 600 requested seconds. Blocking sysfs reads can exceed that deadline; there is no watchdog. A session overview groups five valid polls by their maximum dynamic value, flushes partial groups at faults/end, and uses at most 25,000 points. Further overview points are omitted with `overview_truncated: true`, shown in the UI. This cap does not delete finalized event samples.

The browser accepts at most 16 MB of imported JSON, 1,000 events, 801 rows per event, and 200,000 total rows. Larger valid database exports can require splitting outside this prototype. It validates finite numbers, safe integer timestamps, sequence/time ordering, capture window consistency, and the sample digest before displaying a recording. Text is escaped before insertion into the UI. Metadata and overview are schema-checked but not sample-hash authenticated.

## Portable sample contract

An event sample is an array:

```text
[sequence, relative_nanoseconds, x_g, y_g, z_g, dynamic_g]
```

The sample hash is SHA-256 over the concatenation of 48 bytes per sample in row order:

| Byte offset | Encoding |
| --- | --- |
| 0 | Big-endian unsigned 64-bit sequence |
| 8 | Big-endian unsigned 64-bit relative nanoseconds |
| 16 | Big-endian IEEE 754 binary64 X acceleration |
| 24 | Big-endian IEEE 754 binary64 Y acceleration |
| 32 | Big-endian IEEE 754 binary64 Z acceleration |
| 40 | Big-endian IEEE 754 binary64 dynamic acceleration |

JSON number serialization is not used for hashing. This avoids Python/JavaScript textual formatting differences. Floating-point signed zero is normalized to positive zero in both encoders so browser JSON export preserves the digest. Timestamps are bounded to one day of relative nanoseconds and remain JavaScript safe integers. Python `struct` and browser `DataView` produce the same bytes. NaN, infinity, malformed rows, and unsafe integers are rejected.

The digest covers samples only. It is not an HMAC, device signature, metadata signature, calibration certificate, or identity claim. An intentional editor can recompute it. The inspector recomputes analysis from the accepted sample payload rather than trusting imported spectrum bins.

## Signal analysis

Centered energy across the entire window selects the X, Y, or Z axis. At most the first 256 samples from that axis are recentered, Hann-windowed, and passed through a direct DFT. The one-sided amplitude normalization uses the window gain and handles an even-length Nyquist bin separately. Frequency spacing is observed median rate divided by analyzed sample count; no zero-padding or sub-bin precision claim is made.

A capture needs at least 32 samples. Every observed interval must be within 10% of the requested period, and median rate must also be within 10%. Otherwise the frequency estimate is withheld. This checks software timestamps only. True sensor output timing, simultaneous axes, driver blocking, repeated hardware samples, anti-alias filtering, and mounting resonance remain external concerns.

Dynamic peak/RMS use the entire envelope, not the selected FFT/DFT axis. The UI’s raw XYZ values retain gravity; displayed axis waveforms are centered for comparison. The review line counts envelope samples above a chosen visual threshold and leaves the detector policy and stored capture unchanged.

## Local service and hosting

The Python server binds only `127.0.0.1`. It allowlists static assets and one read-only `/api/session` snapshot, serialized before HTTP threads start. It never serves database paths, Python source, a mutable recording API, or arbitrary files. No SQLite connection is shared across server threads.

The public deployment is static. The browser loads example recordings and optionally a same-origin session snapshot, then verifies and renders them locally. File import uses the browser File API and WebCrypto, so HTTPS or localhost is required for checksum verification. It performs no upload, device discovery, private-network request, or ongoing live poll.

## Verified and unverified

Automated tests verify deterministic capture behavior, scale/offset parsing, known synthetic frequencies/amplitudes, bounded storage, checksum detection, write rollback, committed-event survival after process exit, device CLI operation with files, and API file boundaries. Browser checks exercise local import/export, replay, fault states, mobile bounds, and a fixture recording passed through the actual IIO adapter and database.

Unverified: physical sensor behavior, board/driver compatibility, exact hardware sample timing, calibration, wiring, electrical faults, power-cut durability, sustained load, and deployment on an actual Pi. No machine-health classifier, diagnosis, remote actuation, FIFO reader, or streaming fleet service is included.
