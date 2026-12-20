# Android collection contract

## Session lifetime

A user starts a recording from the visible activity. One start owns one app-private directory. The main thread serializes requests, tags each with an opaque run ID and accepts the first matching stop. An old notification cannot stop a new run. The activity observes progress only while visible. Recording never auto-restarts after process death.

- **Screen off enabled.** An unexported exercise service runs in the foreground with a low-importance notification. The user can stop from the app or notification. Android 14+ requires a foreground service type. The [health service prerequisites](https://developer.android.com/develop/background-work/services/fgs/service-types#health) include the high sampling rate sensor declaration used here. Motion-only sessions use the health type on Android 14 and later. No body-sensor permission is requested.
- **Screen only.** The app offers this mode after notification denial. The user must start it explicitly. Leaving the activity stops recording except during configuration changes. Android does not require notification permission to launch the service, but this app requires visible notification support for screen-off mode.
- **Bounded run.** Both modes stop accepting deliveries at two hours on the [elapsed clock](https://developer.android.com/reference/android/os/SystemClock#elapsedRealtimeNanos()), including deep sleep. If Android suspends execution, the next progress report requests termination when the deadline has passed. Screen-off mode holds a partial wake lock with a 30-second cleanup margin and releases it on exit. Revoking permission can terminate the process. If the service observes a disabled channel it stops. On [Android 14 and later](https://developer.android.com/about/versions/14/behavior-changes-all#non-dismissable-notifications), dismissing the ongoing notification invokes the same run-specific stop action. Device power policy can interrupt collection even with a wake lock.

## Capture settings

Before starting, choose 25 Hz (economy), 50 Hz (standard, the default) or 100 Hz (high). MotionCapture requests 40, 20 or 10 ms respectively for each of the eight optional sensors. The request is a hint. The screen shows received counts and the measured mean frequency where it can be computed. Higher rates may increase battery and storage use.

The same immutable selection drives the permission request, registration, active display and metadata. Canceling an edit leaves the previous choice intact. Settings remain locked during capture. There is no automatic fallback start after a permission denial. Settings are not saved as permanent preferences.

Sensor callbacks timestamp and copy data before handing it to a serial writer. A backlog over 4096 samples ends the session as overloaded. No events for two seconds triggers a per-stream warning. Stop drains accepted samples, closes streams and writes the summary before atomically publishing end.json. The activity only offers export after recording has ended.

## Optional speed and direction

GPS starts off on every run. Enabling the switch explains the purpose, use with the screen off, battery impact, local storage and export. Only after acceptance does the activity [request precise and approximate permissions together](https://developer.android.com/develop/sensors-and-location/location/permissions/runtime). Granting a permission alone never starts a recording. Denial, approximate access, missing hardware or disabled location leaves motion capture available. The user must tap start while the app is visible. An armed switch resets after use or leaving the setup screen.

Screen-off capture adds the [location service type](https://developer.android.com/develop/background-work/services/fgs/service-types#location) on Android 10+ only for an eligible selection. No background location permission is requested. The notification indicates GPS use without displaying values. The app requests a one-second GPS interval and receives updates on the input thread. It rejects measurements predating the session, ignores callbacks after cancellation and checks permission and availability throughout capture. A disabled provider ends the subscription for that run. Re-enabling the provider never silently resumes it. Loss of the permission may also cause Android to kill the process.

[TravelLog](src/main/java/com/snkisk/ski/TravelLog.kt) writes optional files to a separate `travel/` directory in the session. This keeps them out of ordinary exports, including legacy versions that copied every top-level CSV. Travel rows do not contribute to motion counts or diagnostic summaries.

- `travel.csv` holds a per-run sequence, measurement and receipt times relative to recording start in nanoseconds, timing status, speed and speed accuracy in m/s, and bearing and bearing accuracy in degrees. [Bearing](https://developer.android.com/reference/android/location/Location#getBearing()) is the direction of movement. It can differ from the direction the device faces. Missing or invalid values are blank. Zero is a valid reading. The app never writes coordinates or a provider payload.
- `travel-events.csv` tracks waiting, receipt, silence of at least five seconds, termination and availability changes with elapsed nanoseconds and the requested interval in milliseconds. The display stops showing the last speed during silence. A failed write may leave partial files. The motion recorder runs independently while storage is available.

Each export of a session with optional data requires a fresh choice. The standard archive excludes both files. Choosing GPSも追加 includes the available pair at the archive root and suggests a `-gps.zip` suffix. Canceling does not carry consent forward. Both modes leave the source intact. Even without coordinates, movement patterns and original motion timestamps can be sensitive. Keep all copies private.

## Device diagnostics

The visible activity checks the [battery percentage](https://developer.android.com/training/monitoring-device-state/battery-monitoring), [available space at the recording directory](https://developer.android.com/reference/android/os/StatFs#getAvailableBytes()), power saver and [thermal status](https://developer.android.com/reference/android/os/PowerManager#getCurrentThermalStatus()) when opened and about every 15 seconds while visible. These checks run off the UI thread. Battery level uses the last system battery report, with the capacity property as a fallback. Free space is rounded down to whole MiB. Android 10 and later report thermal throttling levels. A value of `none` means there is no throttling report. It does not measure temperature.

The screen shows reminders at 15% battery or lower, below 512 MiB available, or at severe or higher thermal status. These are provisional display thresholds. They neither predict how long a recording will last nor stop recording. Each query can fail independently and unavailable values display as unknown. Write failures still end recording with an error.

## Files

Schema 1 remains readable with or without the additional status and quality files. Files are stored locally. The app uses the system document picker and only writes a ZIP to a writable content document. An export failure keeps the original. The user's chosen document provider may sync files off-device.

- `metadata.json` stores a random session ID, monotonic start in ns, UTC anchor, requested frequency and screen-off mode. New sessions add `profile` (economy, standard or high) and `placement` with `source: self_reported`. Its optional choices are `position` (chest, waist, thigh, backpack), `top_edge` (up, down, left, right) and `attachment` (fixed, loose). Unspecified values are `unknown`. A placement is a user report and does not change coordinates. Older sessions may omit these additions.
- `sensor-capabilities.json` marks each stream active, unsupported or failed.
- Sensor CSVs retain measurement and receipt offsets from the same monotonic start. Treat ns as integers, including in JavaScript. Values use SensorEvent order in the device frame. Acceleration, linear acceleration and gravity use m/s², gyroscope rad/s, magnetic field µT and pressure hPa. Rotation vectors preserve native components and any supplied heading accuracy. Game rotation uses a relative reference. No body alignment is assumed.
- `events.csv` records start, observed screen state changes and stop reason. Screen state is sampled at roughly 500 ms intervals and can miss a short transition. A failed screen query records `screen_unknown` at the start of uncertainty. A new observation after recovery begins a separate interval. `device-status.csv` records interactive state, available battery percentage and power-save status at transitions, at roughly one-minute intervals and at stop. New logs append `available_mib` and `thermal_status`. The latter is `unsupported` below Android 10, or one of `none`, `light`, `moderate`, `severe`, `critical`, `emergency` and `shutdown`. Empty fields mean unknown. Readers should accept the original four columns.
- `time-anchors.csv` records a new UTC mapping when a receipt differs from the last anchor's projection by over one second. Native times stay unchanged. A shift can reflect suspension or a clock correction.
- The app and notification warn on a UTC shift or a measurement more than one second ahead of receipt. The latter sets `sensor_clock_mismatch` in `end.json`. Smaller early receipts are still counted. Neither warning changes the timestamps or stops collection.
- `recording-quality.json` summarizes counts, mean rate from first to last sample, timing anomalies, gaps, maximum signed receipt delay and early receipts per active stream. A measurement gap over 250 ms is a diagnostic hint. The mean rate is null when timestamps repeat, go backwards or there are fewer than two samples.
- `end.json` records the terminal reason, elapsed time, UTC end, clock shift count and sample total. Reasons include stopped, interrupted, time_limit, notifications_disabled, overloaded and error. A missing end marker means an unclean exit. Export labels it unclean. Treat the final CSV row as potentially incomplete. The writer flushes every second while scheduled. A flush does not guarantee persistence across power loss.

## Session quality

Choose 記録品質を見る in history. The details screen reads only the selected session’s summary files on the history queue. It checks active sensor counts against the end marker, preserves the stop reason and indicates an unconfirmed total for missing or inconsistent summaries. It does not scan the CSV payload. Use the [offline checker](../analysis/README.md) to verify the actual rows.

New summaries add `reversals` and `duplicates` for consecutive measurement timestamps and `max_early_ns` for the largest amount by which receipt preceded measurement. The original signed maximum delay stays in the file. When every receipt is early, the screen shows no applicable nonnegative delay. Any early receipt puts timing assessment on hold. The app never corrects the original clock values. Missing fields in older summaries stay unknown. Unsupported sensors, registration failures and active sensors without samples have distinct states.

## Standard ZIP contents

The [standard export](src/main/java/com/snkisk/ski/MotionArchive.kt) copies only the eight named motion streams and the recording files described above, including saved annotations. It omits unknown files and subdirectories, even for an interrupted session. An absent end marker produces an `unclean` marker in the ZIP only. A recognized entry that is not a regular file fails the export so it can be retried. The originals remain on the device.

This archive contains precise motion, session identifiers, original clock readings, device status and any annotation history. Keep it private. Any future optional source needs a separate file and an explicit review of what can be shared.

## Post-session labels

History uses the recorded start time, with a file timestamp for recovery. A session with positive duration and samples is editable after a manual stop or the two-hour limit. Incomplete and interrupted sessions remain exportable. The editor accepts overlapping half-open intervals in elapsed seconds. An empty end field preserves the exact recording end. The categories describe self-reported activity, including handling the phone. They do not establish individual turns, technique or performance.

A new optional `annotations.json` uses schema 1. It binds a session ID and duration in ns to an ordered `history` of revisions and the corresponding `current` entries. Each creation uses its revision number as the ID. Updates keep that ID, and deletion removes the current entry but retains its history **in the exported ZIP**. Ranges store integer nanoseconds as decimal strings. The author is `self` and the method is `manual_after_session`. Confidence can be unknown, low, medium or high. Edit times are UTC, and revision numbers determine order across clock changes.

The app queues reads, edits and exports on one executor. A save rechecks the completed session and previous revisions, serializes at most 1 MiB of annotations, syncs a temporary file and atomically replaces the document. Only then is success reported. A stale save, a failed write or an unreadable document requires reopening the saved state. The original sensor files never change. ZIP export ignores temporary files. Sessions without annotations still work.

## Verification

Run the root verification command. Regenerate the monochrome notification vector from [recording.svg](artwork/recording.svg) with `python3 app/artwork/generate.py` and check it with `python3 app/artwork/generate.py --check`. The 24 dp vector maps the SVG view box directly to the Android viewport.

1. In a safe stationary setting, try each rate. Set placement, rotate the screen and check that canceling changes keeps the last confirmed values. Compare the requested rate and placement in metadata with the selection. Check counts and measured rates, turn the screen off and verify a recording notification after wake. End from that notification, reopen the app and compare the displayed counts with the archived CSV files.
2. Start again. Return from Home, check that elapsed time advances and stop from the app. Confirm the notification and wake lock are gone.
3. Deny notification permission and explicitly start in screen-only mode. Verify interruption on leaving the screen. Force-stop a test run, relaunch and export the unfinished session.
4. On a physical phone repeat for 30–60 minutes offline. Compare screen transitions, per-stream coverage, time anchors and battery use, including in power-saving mode. Keep logs and device details out of public issues and CI. Emulator results cannot establish real-device continuity, thermal behavior or on-slope readiness.
5. In history, label a finished recording, rotate the screen mid-edit, change a span and delete it. Confirm a blank end matches the exact recording length. Export again and compare all original ZIP members byte for byte. Verify the current labels and complete edit history. Try an out-of-range span and check that an interrupted recording still offers export only.
6. Open quality details for both a new and a legacy session. Compare counts, intervals and both receipt extremes to the ZIP, then rotate the display and try larger text. Check that missing reversal counts remain unknown in older logs.
