# iOS recording core

The Swift Foundation writer accepts one processed motion frame at a time. This directory currently contains the writer and synthetic interoperability test. Core Motion capture, a phone UI and on-device export remain separate work.

## Recording contract

Create one `SessionWriter` in an existing private directory on a serial write queue. Pass the capture start, measured time and receipt time as seconds in the same uptime domain. Pass the receipt's UTC clock reading separately. The caller supplies an explicit attitude direction and uses the arbitrary horizontal reference with vertical Z. The writer never reads a system sensor or requests permissions.

- A frame produces four schema-1 CSV rows with a common sequence and timestamp. They store attitude in xyzw order, rotation rate in rad/s, gravity in g and user acceleration in g. No sign or unit conversion is applied here. Each channel's original measurement time in seconds is kept in `native_time_s`. Uptime values are rounded individually to integer ns before subtraction. The requested Hz in metadata is a target.
- Backward or repeated measurement times, a reversal in receipt time, gaps over 250 ms and early receipts are flagged in the CSV. The writer preserves those observations. A change of more than one second in the UTC mapping produces another row in `time-anchors.csv`.
- The writer flushes pending data after a second of incoming events or 128 frames. On finish, it synchronizes and closes every channel before publishing `end.json` via atomic replacement. Unexpected termination may lose the most recent buffered frames. Never interpret a missing marker as a complete recording.
- A bad sample or write failure leaves the recorded prefix for recovery and closes this writer. An invalid end time or an empty normal session cannot produce a success marker. A second close or late write fails. The caller must manage capture lifetime and bound any upstream queue.

The [replay tool](../analysis/README.md#replay-and-comparison) handles unit and attitude conversions. Genuine paired device measurements are still needed to verify direction, signs and uptime behavior. This test does not establish background collection on iOS.

## Verify

With a Swift 6 compiler and Python 3.9 or later, run from the repository root.

```sh
python3 -B ios/Tests/check_archive.py
```

The test compiles the core and a synthetic recording harness into a temporary directory. It checks timing, clock changes, invalid frames, completion failures and periodic writes. Python creates a test ZIP and validates all four streams with both replay orders. Only generated test values enter CI. This does not build, sign or submit an iOS app.
