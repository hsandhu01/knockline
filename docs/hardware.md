# Connect a Linux IIO accelerometer

This guide targets a Raspberry Pi **computer running Linux**, not a bare microcontroller firmware project. Physical board operation was not available during verification. The implemented adapter reads sysfs files; it does not provide a sensor driver or configure a bus.

## Hardware and driver boundary

Use an accelerometer and kernel driver that expose X/Y/Z raw acceleration, a scale in m/s² per raw unit, and optional additive raw offsets under Linux IIO. The [kernel ADXL345 driver documentation](https://docs.kernel.org/iio/adxl345.html) describes a compatible interface and supported ADXL345/375 devices. This does not imply every module or Raspberry Pi OS image supports that interface without configuration.

Follow your exact sensor module’s documentation for power, logic voltage, bus wiring, address/chip select, mounting, and the matching driver. Power the board down before changing wiring. The [official Raspberry Pi GPIO documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio) describes board pin/logic constraints; the [official firmware overlay reference](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README) documents available device-tree overlays. Read the version on your own OS rather than copying an unrelated overlay or assuming an IIO device number.

Knockline never edits boot configuration, loads modules, writes IIO attributes, enables an interface, or changes permissions. If your driver only exposes an input-event interface or a vendor library, it is outside the implemented adapter contract.

## Inspect your device before recording

List directories and inspect the device name using your OS tools. Once you have selected the correct IIO directory, read its files:

```sh
cat /sys/bus/iio/devices/iio:device0/name
cat /sys/bus/iio/devices/iio:device0/in_accel_x_raw
cat /sys/bus/iio/devices/iio:device0/in_accel_y_raw
cat /sys/bus/iio/devices/iio:device0/in_accel_z_raw
cat /sys/bus/iio/devices/iio:device0/in_accel_scale
```

`iio:device0` is an example, not an autodetection rule. Select your actual device. Some drivers use axis-specific scale/offset files; Knockline prefers those when present, then falls back to the shared attribute. Missing offsets mean zero. Missing scales are an error. `calibbias` is not added again in userspace.

The conversion for each axis is:

```text
acceleration_g = (raw + offset) × scale_m/s² / 9.80665
```

The kernel’s documented scale is m/s², not g. Do not hardcode a register multiplier from a different full-scale mode. Knockline reads the actual scale/offset files and rejects changed values during a session; begin a new recording after deliberate reconfiguration. It does not measure whether the sensor’s stated scale is calibrated. Parser bounds of ±32 g are an application constraint, not a sensor range guarantee.

At rest, the gravity vector should generally have magnitude near 1 g, with components determined by orientation. Unexpected scale, sign, repeated values, zero vectors, or clipping require investigation on the actual device.

## Sampling assumptions

Check your driver’s output data rate, measurement range, filtering and read semantics using its documentation and configuration tools. A sysfs read is a sequential channel read, not a synchronized XYZ frame. Knockline timestamps after all three reads using the host’s monotonic clock. It does not use the sensor’s FIFO, interrupt timestamps, or buffered IIO character device.

The default target is 50 software polls/second. It is not a measured device-throughput claim. Configure/check the hardware output rate independently, and use signals comfortably below the useful sampling bandwidth. Repeated sensor readings and aliasing can occur even if host poll intervals look regular. Frequency estimates from this adapter are exploratory.

The adapter also rereads scale/offset attributes to detect configuration changes. That extra sysfs work adds overhead. A blocked device read is not guarded by a watchdog; the duration limit is checked between polls, so a driver stall can exceed it.

## Record, inspect, and export

From the repository checkout, with Python 3.10+:

```sh
python3 -m knockline record \
  --device /sys/bus/iio/devices/iio:device0 \
  --seconds 30 --rate 50 --threshold 0.18
```

The command prints a session ID. With the defaults it warms up for 50 valid samples, preserves 50 pre-trigger samples plus the trigger, collects 100 post-trigger samples, commits an event, then cools down for 50 valid samples. A requested rate change adjusts those counts to maintain nominal one/two/one-second windows. Only completed or explicitly truncated event windows are stored.

```sh
python3 -m knockline serve --session YOUR_SESSION_ID
python3 -m knockline export YOUR_SESSION_ID --output .data/session.json
```

The server is loopback-only, read-only, and serves a verified snapshot created at startup. It does not stream the current sensor. To view a headless Pi from another computer:

```sh
ssh -L 4220:127.0.0.1:4220 YOUR_PI_USER@YOUR_PI_HOST
```

Open http://127.0.0.1:4220 on that computer. To use the public browser inspector instead, transfer the exported JSON using your own file-transfer workflow and choose **Import recording**. Import does not transmit the file to a server.

The SQLite database and exports under `.data/` are ignored by Git. They are not encrypted. Keep permissions appropriate to the sensitivity of your own captures. No account, device key, or remote enrollment exists in this prototype.

## Verify on the actual board

1. Confirm the selected device, raw units, scale, offsets, and stationary gravity vector.
2. Mount the sensor securely and record modest, repeatable motion appropriate to the module. Do not attach it to hazardous or operating equipment to test the software.
3. Confirm pre-trigger samples precede the trigger and that a complete capture has the expected sample counts. Inspect observed rate and maximum interval error.
4. Disconnect or disable the sensor through an appropriate controlled procedure; verify fault counts and incomplete event labeling, with no inserted zeros.
5. Stop the process gracefully during a capture and verify an incomplete event and interrupted session. Separately inspect what survives an unexpected process loss; in-memory windows are not durable.
6. Reopen the stored recording, export it, and confirm the browser accepts the sample checksums and recomputes its analysis.
7. Document your board model, kernel, driver, sensor module, range, output rate, mounting, and measured timing before describing the result as hardware verified.

The included automated fixtures verify software parsing, state transitions, storage, and browser integration. They do not establish electrical correctness, ARM compatibility, calibrated vibration measurements, SD-card power-loss behavior, or long-duration reliability.
