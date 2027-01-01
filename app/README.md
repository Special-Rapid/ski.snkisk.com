# Android collection contract

## Recording app version

The [Android version fields](https://developer.android.com/studio/publish/versioning) are defined in [build.gradle](build.gradle). The initial experimental app uses `versionName` 0.1.0 and Android `versionCode` 1. Earlier development APKs had no declared version. The initial version identifies the existing recording contract with two optional metadata fields. The ZIP schema remains 1.

Use a three-part semantic version for compatible fixes, additions and breaking changes. Increase the independent positive build code for each new distribution, checking prior uploads before assigning it. Rebuilding locally does not allocate a store build or synchronize the number with another platform. For test upgrades, keep the package and signing identity unchanged. Removing the app also removes its local recordings.

## Android build and display

Use Android SDK Platform 36 and Build Tools 35.0.0 with JDK 17. The app targets Android 16 (API 36) and supports Android 8.0 (API 26) and later. From the repository root run

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug bundleRelease lintRelease \
  :app:testReleaseUnitTest --tests com.snkisk.ski.ReleaseBundleTest
```

CI checks the debug APK build, ZIP integrity and absence of signing files in the release bundle. [ReleaseBundleTest](src/testRelease/java/com/snkisk/ski/ReleaseBundleTest.kt) reads the [final bundle](https://developer.android.com/reference/tools/gradle-api/8.13/com/android/build/api/artifact/SingleArtifact.BUNDLE) to check the permission list, optional location hardware, private recording service and backup settings. It follows the compiled resource ID to check the file exclusions for cloud backups and device transfers in every packaged version of the rules. The AAPT2 and protobuf dependencies in [build.gradle](build.gradle) are for Release unit tests only. Keep them aligned with the Android Gradle plugin when upgrading. These checks cover the declarations. Repeat the device tests below to verify recording behavior. CI keeps both builds on the runner. Store signing and distribution require separate steps.

The recording, history details, waveform, notes and interval screens share [ScreenLayout](src/main/java/com/snkisk/ski/ScreenLayout.kt). On Android 11 and later the layout reserves the union of system bars, display cutouts and the keyboard. On Android 15 and later it adapts the navigation button background to the system appearance, rotation and navigation mode. Test text entry and saving in portrait and landscape with both navigation modes. Check that an active recording survives rotation, pausing and screen-off operation, and can be stopped from its notification.

## Indoor rhythm practice

Choose **室内でリズム練習** on the idle recorder and stay seated. Pick 60, 90 or 120 BPM and one, two or four beats between taps. After a four-beat count, tap the moving target as it crosses the central ring. The whole dark area accepts a press. Space also works. With system animations disabled the target appears at the centre. This silent exercise uses no recording, location, audio or network service. It does not assess skiing ability or provide cues during a run.

[RhythmRound](src/main/java/com/snkisk/ski/RhythmRound.kt) uses the same provisional fixed grid as [rhythm-v1](../analysis/judge_rhythm.py). The eight targets run from beat 4 through beat `4 + 7 × interval`, with beat zero at the start of the count. Each target takes the closest tap within 20% of the interval, preferring the earlier tap on ties. The inclusive 5%, 10% and 20% bands earn 100, 80 and 50 points. An empty band earns zero and ends the combo. The score averages all eight. Extra presses inside the round earn no bonus. Taps before the first band and after the last are ignored. Millisecond offsets are rounded only for display.

Display and input share the uptime clock. Touch and key presses use the down event, and accessibility clicks use their delivery time. A frame gap or event delay over 250 ms cancels the exercise. A final grace period of 250 ms allows queued input to arrive without extending the last band. This limit does not calibrate display or touch latency.

The main-thread RecordingControl grants one practice ID only while idle and free of file operations. It excludes new recordings, removal and motion saves until the holder releases the same ID. A paused recording still owns the recorder. Leaving the screen, losing focus or stopping early cancels without a score. An unsaved result lives in memory until the next attempt, a change of settings or exit.

### Keep a practice result

Choose **この結果を保存** on a completed round. Open **保存した練習** from practice setup to see the newest first. Choose a result to review each offset, then **この条件を選ぶ** to return to setup without starting. Use **この結果を削除** and confirm to remove just that result. At 50 entries, the app offers a shortcut to remove a result before retrying the pending save. No existing result expires automatically.

[PracticeHistory](src/main/java/com/snkisk/ski/PracticeHistory.kt) stores one private file under `noBackupFilesDir/rhythm`, separate from recordings, ZIP exports and Android backup. Format 1 records the rule name (`rhythm-v1`), a revision and up to 50 entries. Each contains a random attempt ID, tempo, interval, unmatched count and eight signed offsets in milliseconds multiplied by BPM (or a missing value). This preserves the original grade even at a rounding boundary. The app derives scores and combos on read. It stores no touch timestamps, session links, location or sensor readings in this file.

The shared I/O queue serializes saves and deletions. A repeated save of an identical entry succeeds once. A different entry with the same ID or a stale revision fails. A deletion checks both the revision and the full entry. Even an empty history retains its revision. Changes use a synced temporary file and atomic replacement in the same directory. A bad checksum, an unsupported format or an unreadable file blocks writes. An older app can ignore this file without changing the recordings.

### Solo chart timing

[ChartReader](src/main/java/com/snkisk/ski/ChartReader.kt) accepts the [PC solo chart format](../analysis/README.md#make-a-solo-practice-chart). It reads up to 65,537 bytes to distinguish a full 64 KiB UTF-8 document from an oversized input, even if the provider reports no length. The parser handles only the two object shapes and scalar values in `ski-chart-v1`, rejects duplicate or unknown keys and never coerces strings or floats to integers.

[SkiChart](src/main/java/com/snkisk/ski/SkiChart.kt) uses a common integer tick scale for all BPM values in the chart. A new section starts one full interval after the last target. Rest time and the next four-beat count follow the same clock. Preview times round to nanoseconds, with ties to even. Matching uses the original rational times. A chart's scheduled times are independent of the anchors supplied when scoring reviewed recordings on a computer.

[ChartRound](src/main/java/com/snkisk/ski/ChartRound.kt) matches the closest tap to each target using the same bands and tie rule as the eight-tap exercise. The window of the first target opens before the count reaches zero. A tap outside the span from the first window opening to the last window closing is counted separately from extra taps inside that span. Neither affects points. Each section starts a new combo. The overall score averages all targets, truncated to two decimal places. A rest has no targets. Directions and turn types are hints only.

An uninterrupted round runs through the last rest and allows up to 250 ms for queued input at the last window. Cancellation, a reversed frame clock or a delay over 250 ms discards the result. The calculation does not create a recording or write practice history.

### Preview a chart

Open **譜面を見る** to see the built-in [example](src/main/res/raw/practice_chart.json). The overview uses the scheduled length of each section, including the count. The list below it shows exact section details. Select a practice section to read its target times in minutes and seconds from the start of the chart. Target directions alternate from the first side if given. Turn types and directions are labels only.

To try a [chart created on a computer](../analysis/README.md#make-a-solo-practice-chart), put a copy on the Android device and choose **ファイルから開く**. The Android picker requests local, openable files. A provider controls what it offers and may still need a connection. Choose one UTF-8 JSON file of at most 64 KiB. The app uses a temporary read grant. It neither requests broad storage access nor persists the grant.

[ChartDocument](src/main/java/com/snkisk/ski/ChartDocument.kt) uses a separate worker pool, independent of recording I/O. Cancel, invalid data or a ten-second timeout leaves the previous chart intact. A provider may ignore cancellation. At most two reads can remain active, with a busy message instead of an unbounded queue. A late result cannot replace a newer selection. The preview survives rotation in memory. Close it, choose **見本に戻す** or restart the app to discard the selection. The original file stays in place.

### Play a chart while seated

Wait for any standard or GPS-inclusive ZIP export to finish or cancel the file picker before starting a timed exercise. Picking a destination and writing the ZIP both prevent practice from starting. The same rule applies to the eight-tap exercise. A regular sensor recording can still start during an export.

In **譜面を見る**, check the duration and tap **この譜面で始める**. Press the pad or Space as a dot reaches the ring. Each practice section counts four beats at its own tempo. During **休止** there are no targets. The next tempo and interval appear above the pad. With system animations off, only the central cue appears. The exercise is silent. Never operate it while skiing.

[ChartPlayer](src/main/java/com/snkisk/ski/ChartPlayer.kt) uses the same recording exclusion and interruption rules as the eight-target exercise. [ChartCues](src/main/java/com/snkisk/ski/ChartCues.kt) also requires a visible cue in the target window. If a cue cannot be drawn, or if a frame or input event is over 250 ms late, the app stops without scoring. The drawing check cannot measure physical screen or touch latency.

After completion, inspect the overall score, maximum combo and unused taps. Open a section for individual grades and signed timing feedback. Use **同じ譜面でもう一度** to restart or **譜面に戻る** to review or change the chart. No chart results are saved to practice history or included in a recording.

### Self-paced practice

In **自分のリズムで8回**, start while seated and press the pad eight times at a comfortable pace. Space also works. The first tap starts the measurement. The chart shows each gap from left to right, with a dashed line for the median. Scroll down for the length in milliseconds, its signed difference from the median and the grade. A missing or extra tap changes the measured gaps. The app does not infer intended taps.

[SelfRound](src/main/java/com/snkisk/ski/SelfRound.kt) uses the same [median-relative rules](../analysis/README.md#try-a-rhythm-score-on-a-reviewed-recording) as the PC. Each of the seven gaps contributes equally to the score. The counter starts at zero on retry. The view discards the result on exit and never submits it to practice history. The same recording lock and 250 ms delay checks apply here. Repeated or decreasing event times and 30 seconds without input cancel a round. After a quiet interval the app allows 250 ms to receive an event sent before the deadline.

## Data guide

Before recording, open **データの保存と削除** in the recorder. The scrollable guide explains motion and device information, optional GPS and additional sensors, the contents of the different ZIPs and how to delete a recording or a saved practice result. The last section has a selectable contact address. To copy it, touch and hold the address. No email or browser opens automatically.

[DataGuide](src/main/java/com/snkisk/ski/DataGuide.kt) is a dialog in the current activity. It requires no new permission. It remembers the first visible paragraph for a configuration change and hides while recording. Exporting a file is a separate action. The app cannot remove files at a provider or copies already shared with someone else.

## Session lifetime

A user starts a recording from the visible activity. One start owns one app-private directory. The main thread serializes requests, tags each with an opaque run ID and accepts the first matching stop. An old notification cannot stop a new run. The activity observes progress only while visible. Recording never auto-restarts after process death.

- **Screen off enabled.** An unexported exercise service runs in the foreground with a low-importance notification. The user can stop from the app or notification. Android 14+ requires a foreground service type. The [health service prerequisites](https://developer.android.com/develop/background-work/services/fgs/service-types#health) include the high sampling rate sensor declaration used here. Motion-only sessions use the health type on Android 14 and later. No body-sensor permission is requested.
- **Screen only.** The app offers this mode after notification denial. The user must start it explicitly. Leaving the activity stops recording except during configuration changes. Android does not require notification permission to launch the service, but this app requires visible notification support for screen-off mode.
- **Bounded run.** Both modes stop accepting deliveries at two hours on the [elapsed clock](https://developer.android.com/reference/android/os/SystemClock#elapsedRealtimeNanos()), including deep sleep. If Android suspends execution, the next progress report requests termination when the deadline has passed. Screen-off mode holds a partial wake lock with a 30-second cleanup margin and releases it on exit. Revoking permission can terminate the process. If the service observes a disabled channel it stops. On [Android 14 and later](https://developer.android.com/about/versions/14/behavior-changes-all#non-dismissable-notifications), dismissing the ongoing notification also requests a stop for that run through a separate deletion callback. Device power policy can interrupt collection even with a wake lock.

## Capture settings

The recording screen checks the selected motion sensors before asking for notification access. If the phone exposes no supported motion sensor, recording and the five-second trial are disabled. You can still open history and export saved recordings. If a supported sensor is available but unselected, choose it in 記録条件. When only additional sensors are available, look under 追加のセンサー. Finding a sensor does not guarantee successful registration or delivery.

If a motion sensor query fails, its status is 確認失敗 or 許可なし. A successful query that finds no sensor shows 非搭載. A usable selection can still start. The size estimate includes selected channels with an uncertain result and says when it does so. If availability is uncertain and none of the selected channels can be confirmed, tap センサーを再確認. A successful retry restores 記録を開始. Tap that button separately to record.

The recorder checks each selected sensor again at start. The standard ZIP keeps `unsupported` for an absent sensor and uses `failed` for a failed lookup or registration. A failed channel contributes no samples. If every motion channel fails, the recording cannot start on GPS or auxiliary sensors alone. Pause and resume still use only the initially active motion channels.

Before starting, choose 25 Hz (economy), 50 Hz (standard, the default) or 100 Hz (high). MotionCapture requests 40, 20 or 10 ms respectively for each selected motion sensor. The original eight channels remain selected by default, including when loading an older profile. The editor shows unavailable sensors and keeps at least one available sensor selected. A device with no available selection cannot start. Turning on optional GPS cannot replace the required motion selection. The request is a hint. The screen shows received counts and the measured mean frequency where it can be computed. Higher rates may increase battery and storage use.

The same immutable selection drives the permission request, registration, active display and metadata. Canceling an edit leaves the previous choice intact. During capture the sensor selection, placement and screen-off setting stay fixed. The next rate can be chosen while paused. There is no automatic fallback start after a permission denial. The initial selection stays the same across fresh launches.

The editor can store one optional preset. Recall changes only the draft's requested rate and motion channels. Confirm applies the draft and performs a save, replacement or removal only when checked. Cancel discards both changes. The preset holds a format version, Hz and stable channel names in a terminated record under `noBackupFilesDir`, outside session directories and exports. It never requests permissions or restores placement, GPS or screen-off choices. The selected rate and sensors still appear in recording metadata as usual.

A single background queue serializes preset I/O independently of large exports. Updates recheck the displayed value, sync a sibling temporary file and replace the saved file atomically. An invalid selection cannot be recalled. A storage failure leaves the applied recording settings available. Restoring a rotated dialog rechecks the saved value before restoring a pending change.

Sensor callbacks timestamp and copy data before handing it to a serial writer. A backlog over 4096 samples ends the session as overloaded. Stop drains accepted samples, closes streams and writes the summary before atomically publishing end.json. The activity only offers export after recording has ended.

During recording, the activity and notification distinguish silence on some or all registered motion streams, including pressure. Each stream gets two seconds for its first callback after registration or resume. A receipt up to two seconds old counts as recent. The next progress update clears a silence warning once deliveries recover. Slow or batched delivery can trigger the warning even when the sensor works.

Unselected and unsupported sensors do not count. Registration and resume failures have separate warnings, as do timing problems. [Expand the notification](https://developer.android.com/reference/android/app/Notification.BigTextStyle) to read combined warnings. Pausing suppresses the live warning. GPS, light and proximity have separate status displays. The live indicator never changes collection or the saved quality report.

### Try sensors before recording

Open センサーを確認 and tap 5秒間試す while stationary. The dialog reports notification and precise location access without requesting either. It tries only the selected motion sensors and does not use GPS. It reports unavailable sensors, registration errors and no events separately. The [minimum delay](https://developer.android.com/reference/android/hardware/Sensor#getMinDelay()) gives a nominal upper rate only when positive. The accuracy label reflects the latest [sensor event](https://developer.android.com/reference/android/hardware/SensorEvent#accuracy). Neither value demonstrates calibration or suitability for use on snow.

Each attempt has its own listener. It accepts callbacks on the main thread for up to five seconds, keeps a count and the last reported components in memory and refreshes the display about every 400 ms. The mean rate uses the first and last measurement times. Repeated, reversed or out-of-window measurements invalidate the rate. An early receipt makes it provisional. Ending the trial leaves the last values in the dialog. Closing the dialog, leaving the activity or starting a recording releases the listener. A rotation does not restart the trial.

After a full five seconds, the dialog also estimates phone movement from the selected accelerometer and gyroscope. Place the phone on a stationary surface and leave it untouched. The first second is for setting it down. Only measurements from the last four seconds contribute to this estimate.

- Acceleration spread is the root mean square (RMS) distance from the mean three-axis vector. The peak is the largest such distance. Compare the length of the mean vector with 9.80665 m/s². Angular speed uses the RMS and maximum lengths of the gyroscope vectors.
- Experimental movement indicators are acceleration spread above 0.15 m/s² or peak above 0.6 m/s², or angular speed above 0.05 rad/s RMS or 0.20 rad/s peak. If none applies but the gravity difference exceeds 0.35 m/s², the result is inconclusive.
- Both selected streams need 80–2048 samples each, gaps including the edges and delivery delays of at most 250 ms, finite values and an accuracy report of at least low. Each stream also needs consistent measurement times and no early receipts throughout the trial. A missing channel, interruption or insufficient data prevents a low-motion result.

These indicators need testing on physical devices. They cannot distinguish all motion from sensor noise or drift. They do not calibrate the phone, certify safety or block a recording. A retry starts fresh.

No session files, foreground service or wake lock are created. To check isolation, compare the history count before and after the trial. Start a normal recording and verify that each active channel's sequence begins at 1. The preview is unavailable while recording or paused.

### Additional sensors

The 追加のセンサー section lets you request four more channels. Each is off by default. When selected, their files are part of the standard ZIP. These are the values reported by Android. The [SensorEvent reference](https://developer.android.com/reference/android/hardware/SensorEvent) describes the axes and bias estimates. See the [position sensor guide](https://developer.android.com/develop/sensors-and-location/sensors/sensors_position) for the geomagnetic reference.

| Stream | Native values in order |
| --- | --- |
| `accelerometer-uncalibrated` | Acceleration xyz and estimated bias xyz in m/s² |
| `gyroscope-uncalibrated` | Angular velocity xyz and estimated drift xyz in rad/s |
| `magnetometer-uncalibrated` | Magnetic field xyz and estimated hard iron offset xyz in µT |
| `geomagnetic-rotation-vector` | Rotation vector from acceleration and magnetic field, with the reported heading accuracy when present |

The CSV keeps all reported components in order. It does not fill in missing components or subtract bias estimates. These estimates may vary by device. Nonexistent sensors and failed registrations have separate states. An additional channel can be the only selected channel if it is available.

### Estimated height change during recording

When an active pressure stream is available, the recording screen can show a signed change in meters. Check the display only while stationary in a safe place. The two times are elapsed time at the start of the reference window and at the end of the comparison window. A positive value indicates a rise. The estimate can drift with weather, wind and clothing. It provides no absolute elevation or cumulative climb.

The recorder updates the estimate from pressure rows written to its existing buffer. It uses the [same two-second medians and five-minute reference limit](../analysis/README.md#short-term-height-changes-from-pressure) as the offline tool. The UI rounds to whole meters. It waits for two complete windows after a new start, pause, delivery or measurement gap above two seconds, invalid reading or expired reference. It also suppresses stale results when the last measurement is more than two seconds old or the comparison more than six seconds old. If a window exceeds 1,024 samples, the estimate stays off for that session and raw capture continues.

This adds no permission, sensor registration or stored measurement. The standard ZIP keeps the original hPa values. To compare with the offline report, match reference and comparison times before rounding.

## Pausing and resuming

Use the visible app to pause, then resume or end the same session. The stop action in the ongoing notification stays available. Pausing flushes the streams, unregisters motion and optional GPS listeners, and releases the exercise wake lock. Device status and screen events may continue. The original elapsed clock and two-hour deadline keep running. While suspended by Android, termination can be delayed until wake. The service checks the limit and notification availability before resuming, and the writer checks elapsed time again.

While paused, the user can choose a target of 25, 50 or 100 Hz. The choice survives rotation and takes effect only when at least one motion sensor is registered again. Ending the session while paused discards a pending choice. Starting another session uses the original profile. GPS is independent of the motion rate.

Only previously active sensors are registered on resume. A new listener per recording interval prevents stale callbacks crossing the boundary. Cached measurements from before the resume instant are excluded. A failed registration records `resume_failed_<stream>` and increments that stream's `resume_failures`. Other motion streams continue. A subsequent explicit resume retries the original set. If none of those sensors can be registered, capture ends with an error. GPS resumes only if it was active at pause and is still available and permitted. A completed or failed GPS subscription stays closed.

The [offline tools](../analysis/README.md#android-pauses) and the app use the same timeline. A pause starts at the writer's `pause` event and ends immediately before `resume`, or at the end of the session. The writer supports up to 2048 pauses. A further attempt ends the recording with an error. Screen-off coverage and measurement frequency exclude the pauses. Review any early receipt that puts a device timestamp inside a pause. The app preserves original timestamps and the offline reader can reject conflicting rows.

## Optional speed and direction

GPS starts off on every run. Enabling the switch explains the purpose, use with the screen off, battery impact, local storage and export. Only after acceptance does the activity [request precise and approximate permissions together](https://developer.android.com/develop/sensors-and-location/location/permissions/runtime). Granting a permission alone never starts a recording. Denial, approximate access, missing hardware or disabled location leaves motion capture available. The user must tap start while the app is visible. An armed switch resets after use or leaving the setup screen.

Screen-off capture adds the [location service type](https://developer.android.com/develop/background-work/services/fgs/service-types#location) on Android 10+ only for an eligible selection. No background location permission is requested. The notification indicates GPS use without displaying values. The app requests a one-second GPS interval and receives updates on the input thread. It rejects measurements predating the session, ignores callbacks after cancellation and checks permission and availability throughout capture. A disabled provider ends the subscription for that run. Re-enabling the provider never silently resumes it. Loss of the permission may also cause Android to kill the process.

[TravelLog](src/main/java/com/snkisk/ski/TravelLog.kt) writes optional files to a separate `travel/` directory in the session. This keeps them out of ordinary exports, including legacy versions that copied every top-level CSV. Travel rows do not contribute to motion counts or diagnostic summaries.

- `travel.csv` holds a per-run sequence, measurement and receipt times relative to recording start in nanoseconds, timing status, speed and speed accuracy in m/s, and bearing and bearing accuracy in degrees. [Bearing](https://developer.android.com/reference/android/location/Location#getBearing()) is the direction of movement. It can differ from the direction the device faces. Missing or invalid values are blank. Zero is a valid reading. The app never writes coordinates or a provider payload.
- `travel-events.csv` tracks waiting, receipt, silence of at least five seconds, termination and availability changes with elapsed nanoseconds and the requested interval in milliseconds. The display stops showing the last speed during silence. A failed write may leave partial files. The motion recorder runs independently while storage is available.

Each export of a session with optional data requires a fresh choice. The standard archive excludes both files. Choosing GPSも追加 includes the available pair at the archive root and suggests a `-gps.zip` suffix. Canceling does not carry consent forward. Both modes leave the source intact. Even without coordinates, movement patterns and original motion timestamps can be sensitive. Keep all copies private.

### Space planning

Before recording, compare the displayed free space with the estimated size of the selected sensor CSVs for 30 minutes and two hours. Only selected sensors available on this device count. This assumes the same requested frequency throughout, without pauses. A row budgets 128 bytes for the ID, counters, clocks, UTC, accuracy, status and separators, plus the ASCII stream name and 12 bytes per component. Pressure uses one component, the relative rotation vector four, the other rotation vectors five, uncalibrated sensors six and the remaining sensors three. For light and proximity, both estimates reserve 384 bytes for each of 100,000 possible readings per selected sensor. This is a conservative allowance for an unknown number of changes. Each estimate rounds the total up to whole MiB.

This is a planning estimate. Actual frequency, number formats and available storage can change. Allow extra space for GPS, metadata and ZIPs. A warning compares each estimate plus the 64 MiB stop reserve to the last available space reading. Below 128 MiB the start warning takes precedence. Unknown capacity remains unknown. The estimate is hidden while active and never starts or stops a recording.

## Light and proximity files

Select 照度 or 近接 under 今回だけ記録する項目 in 記録条件を変更. Unsupported choices are disabled. The summary lists the enabled options. They last for one recording, including pauses and screen changes, and are excluded from saved presets. The five-second motion trial does not use them. During recording, check the registration status and the number of readings while stationary.

[AmbientChannel](src/main/java/com/snkisk/ski/AmbientChannel.kt) uses a separate subscription per sensor and per continuous period. A maximum of 32 queued callbacks per sensor keeps a burst from filling the motion writer queue. A new registration cannot consume queued samples from an older one. If a sensor stops, the other streams continue.

[AmbientLog](src/main/java/com/snkisk/ski/AmbientLog.kt) provides independent writer-side storage for two optional [on-change sensors](https://source.android.com/docs/core/interaction/sensors/sensor-types). They have no requested frequency. Silence can mean an unchanged value, and an empty stream means no reading was received. Neither counts as a motion gap.

Each selected sensor uses its own file, `ambient/light.csv` ([light in lx](https://developer.android.com/develop/sensors-and-location/sensors/sensors_environment)) or `ambient/proximity.csv` ([reported proximity in cm](https://developer.android.com/develop/sensors-and-location/sensors/sensors_position)). Some devices return just two proximity levels. Neither sensor establishes whether the phone is stowed.

- Each CSV uses elapsed nanoseconds from the start of the recording. Rows mark registration, pauses, re-registration and the terminal state. Each sample contains receipt time, a sequence starting at one, measurement time, accuracy, timing status and the space-separated values. Duplicate or reversed measurement times and early receipts are marked.
- A callback for a measurement older than the current registration leaves only a `stale` receipt. Paused and closed streams ignore callbacks. Each file stops independently after 100,000 callbacks including stale receipts. A malformed payload, registration failure, overload or write failure affects only its own sensor. A missing final row can indicate an interrupted write.
- File sizes and removal include these files. Standard, GPS-inclusive and motion-only exports exclude them. Older builds that do not recognize the directory cannot remove the recording. Use a compatible build for removal.

In 記録品質を見る, choose 照度・近接のZIPを確認して保存 if these files are present. Check the time, included sensors, reading counts and any partial or abnormal endings. Select 標準ZIPと照合できるようにする only if you intend to match a separate standard export. This option starts off on every new request. It is available for a completed recording with a known ID and motion samples. Rotate the screen without losing the current selection. Cancelling and reopening the dialog clears it.

Tap 保存先を選ぶ and select a private destination. The system picker suggests a new random name. A provider may keep the file's creation date. A cancelled, interrupted or failed write can leave an empty or partial document there. Check the destination before retrying. The phone keeps the original. The app checks the source again before opening the destination and blocks recording and removal while writing.

[AmbientZip](src/main/java/com/snkisk/ski/AmbientZip.kt) writes just these streams as a separate schema 10 ZIP. [AmbientPlan](src/main/java/com/snkisk/ski/AmbientPlan.kt) checks each file up to 48 MiB and 110,000 rows, including up to 100,000 callbacks per stream. When a row or file ending is invalid it keeps only the verified prefix and marks that stream as partial. It checks the plan again before copying and before adding the end marker. A cancelled or failed export leaves the source files in place.

Every export uses a new ID, fixed member names and a fixed ZIP timestamp. The export omits the original ID, wall clock, device details, motion, GPS, labels, annotations and notes. A caller can opt in to a [recording match](../analysis/README.md#android-light-and-proximity) when the original ID is available. The readings and their relative times may still reveal patterns of use. Keep the ZIP private.

## Sensor timing at registration

After each successful registration at the start of a recording, the writer reads five [timing and FIFO properties](https://developer.android.com/reference/android/hardware/Sensor). The per-stream `initial_sensor` object in `recording-quality.json` stores the reported `reporting_mode`, `min_delay_us`, `max_delay_us`, `fifo_reserved_events` and `fifo_max_events`. Each property is an integer or null if the query failed. A resume leaves these initial values unchanged, even if the requested frequency changes. No sensor name, vendor or hardware ID is collected here.

For the accelerometer and gyroscope, the writer also asks for the [maximum range](https://developer.android.com/reference/android/hardware/Sensor#getMaximumRange()) and [resolution](https://developer.android.com/reference/android/hardware/Sensor#getResolution()). It saves each positive, finite value as an optional number (`maximum_range`, `resolution`) in the sensor's native unit. The decimal representation follows the same conversion as the sample CSV. The recording continues if either property is unavailable.

The summary travels in standard and GPS-inclusive ZIPs. It can be absent after interruption. Older recordings may have no timing declarations. The motion-only and light/proximity exports omit them. See [how to compare requested and reported rates](../analysis/README.md#recording-intervals-and-rate-changes).

## Device diagnostics

The visible activity checks the [battery percentage](https://developer.android.com/training/monitoring-device-state/battery-monitoring), [available space at the recording directory](https://developer.android.com/reference/android/os/StatFs#getAvailableBytes()), power saver and [thermal status](https://developer.android.com/reference/android/os/PowerManager#getCurrentThermalStatus()) when opened and about every 15 seconds while visible. These checks run off the UI thread. Battery level uses the last system battery report, with the capacity property as a fallback. Free space is rounded down to whole MiB. Android 10 and later report thermal throttling levels. A value of `none` means there is no throttling report. It does not measure temperature.

The screen shows reminders at 15% battery or lower, below 512 MiB available, or at severe or higher thermal status. Each query can fail independently and unavailable values display as unknown.

The writer checks free space on the volume containing the private recordings. Below 128 MiB, it declines to start before creating a session directory or subscribing to sensors. During a recording, the writer checks every five seconds while scheduled and immediately before pausing or resuming. This includes time spent paused. Sleep can delay checks until the writer runs again. Below 64 MiB it stops collecting, drains pending samples and attempts to close the files. An unknown reading leaves recording enabled. These provisional thresholds reserve no space. Other processes can consume space before the check or during finalization. A write failure can leave an incomplete log. Existing sessions are never automatically removed.

## Files

Tap ZIPを保存 in history to check the recording time, status and duration (when available) before choosing a destination. 標準で保存 includes the available measurements, timestamps, session ID, device status, any reported placement and the full interval history, including previous and deleted intervals. Older or interrupted recordings can lack some of these fields. GPSも追加 appears only for recordings with travel files and applies to this export alone. Neither option includes local titles, notes, skiing conditions, markers, light or proximity readings. To export motion alone for an eligible recording, cancel and open 記録品質を見る.

Schema 1 remains readable with or without the additional status and quality files. Files are stored locally. The app uses the system document picker and only writes a ZIP to a writable content document. The user's chosen document provider may sync files off-device.

Export never removes the original. If saving fails, check the recording in history and the destination before retrying. The recording could have been removed while the picker was open, and the provider may leave an empty or partial file. The app does not delete provider documents.

- The optional `app_version` string and `app_build` integer in `metadata.json` identify the app at recording time. An export copies this file as recorded. Missing fields in older logs mean unknown.
- `metadata.json` stores a random session ID, monotonic start in ns, UTC anchor, initial requested frequency and screen-off mode. New sessions add `profile` (economy, standard or high) and `placement` with `source: self_reported`. Its optional choices are `position` (chest, waist, thigh, backpack), `top_edge` (up, down, left, right) and `attachment` (fixed, loose). Unspecified values are `unknown`. A placement is a user report and does not change coordinates. Older sessions may omit these additions.
- `requested_streams` in `metadata.json` stores the selected motion stream names. The registration result in `sensor-capabilities.json` marks each selected stream active, unsupported or failed. Only active streams produce sensor CSVs. An absent selection field in a legacy session leaves any missing registration unknown. Conflicting names put summary confirmation on hold.
- Sensor CSVs retain measurement and receipt offsets from the same monotonic start. Treat ns as integers, including in JavaScript. Values use SensorEvent order in the device frame. Acceleration, linear acceleration and gravity use m/s², gyroscope rad/s, magnetic field µT and pressure hPa. Rotation vectors preserve native components and any supplied heading accuracy. Game rotation uses a relative reference. No body alignment is assumed.
- `events.csv` records start, pauses, resumes, observed screen state changes and stop reason. A changed request adds a single `rate_25hz`, `rate_50hz` or `rate_100hz` event with the same timestamp as `resume`, after any registration failures. Screen state is sampled at roughly 500 ms intervals and can miss a short transition. A failed screen query records `screen_unknown` at the start of uncertainty. A new observation after recovery begins a separate interval.
- `device-status.csv` records interactive state, battery percentage and power saver at transitions, roughly once a minute and at stop. The six-column version adds `available_mib` and `thermal_status`. Thermal status is `unsupported` below Android 10, or one of `none`, `light`, `moderate`, `severe`, `critical`, `emergency` and `shutdown`. Empty fields mean unknown.
- New recordings append `power_connected` to those six columns. The same [battery report](https://developer.android.com/reference/android/os/BatteryManager#EXTRA_PLUGGED) supplies the connection reading. A recognized external source gives `true`, battery alone gives `false` and an unavailable or unrecognized value leaves an empty field. The capacity fallback cannot supply this flag. The logger stores no source type. A connection does not establish that the battery charged. Changes between observations can go unnoticed.
- Both standard exports include these snapshots, with or without GPS. Motion-only and separate light and proximity exports omit them. Re-exporting preserves the original columns. Use the current [PC reader](../analysis/README.md#android-device-snapshots) for four-, six- and seven-column files. Older readers can reject the seventh column.
- `time-anchors.csv` records a new UTC mapping when a receipt differs from the last anchor's projection by over one second. Native times stay unchanged. A shift can reflect suspension or a clock correction.
- The app and notification flag early receipts, times before the start and clock shifts. A measurement more than one second ahead of receipt also sets `sensor_clock_mismatch` in `end.json`. Finalization checks the latest measurement and receipt across all rows against the end. Warnings never change timestamps or stop collection.
- `recording-quality.json` summarizes counts, mean rate within continuous recording intervals, timing anomalies, gaps, maximum signed receipt delay and early receipts per active stream. A measurement gap over 250 ms is a diagnostic hint. The mean rate divides adjacent sample pairs by their total elapsed time within recording intervals. It is null when measurement times repeat or go backwards, no such pairs exist or the stream contains a timestamp outside this session or across a pause boundary. Across a pause, the largest active part of the interval is checked against 250 ms. A missing interval, a long gap before ending on pause or a measurement or receipt at or beyond the pause boundary sets `pause_coverage_warning`. In the last case, `gaps` and `max_interval_ns` are null. The phone cannot retrospectively separate paused time from intervals already counted. Row statuses retain the original observations. The offline checker uses all rows and the complete pause timeline to compute active intervals.
- `end.json` records the terminal reason, elapsed time, UTC end, clock shift count, sample total, integer `pause_count` and decimal-string `paused_ns`. New sessions include `rate_changes` and `final_requested_hz` as integers. Reasons include stopped, interrupted, time_limit, notifications_disabled, overloaded and error. A low-space interruption uses `interrupted` and adds `"stop_detail":"low_storage"`. It remains ineligible for editing or replay. A missing end marker means an unclean exit. Export labels it unclean. Treat the final CSV row as potentially incomplete. The writer flushes every second while scheduled. A flush does not guarantee persistence across power loss.
- For `reason=stopped`, new recordings include the first accepted `stop_source` in the same atomic write to `end.json`. The in-app button sends `app`. The notification uses distinct [PendingIntent actions](https://developer.android.com/reference/android/app/PendingIntent) for the stop button (`notification_action`) and the [deletion callback](https://developer.android.com/reference/android/app/Notification.Builder#setDeleteIntent(android.app.PendingIntent)) (`notification_delete`). The callback alone cannot identify who dismissed the notification or why. The run ID rejects stale actions, including during a pause. Failed and automatic stops omit the field. Standard exports with or without GPS keep it. Motion-only exports and separate ambient sensor exports omit it. Re-exporting older recordings leaves the source unknown.

## Session quality

Choose 記録品質を見る in history. It shows the initial request and, when changed, the change count and final request. The measured rate combines sample intervals from all active periods. Use `--segments` in the offline quality CLI to inspect each period. The details screen reads the selected session’s summaries and event log on the history queue. It checks active sensor counts against the end marker, preserves the stop reason and indicates an unconfirmed total for missing or inconsistent summaries. Use the [offline checker](../analysis/README.md) to verify the actual sensor rows.

記録中の消灯 shows how many times the device was observed in a [non-interactive state](https://developer.android.com/reference/android/os/PowerManager#isInteractive()) during recording and the longest such interval. A pause or an unknown state breaks an interval. Resuming while still non-interactive starts a new one. The screen marks incomplete observations and rounds down to whole seconds. Screen state is an estimate. The display can remain dimly lit and short transitions can go unnoticed. Sensor coverage needs a separate check.

The calculation reads at most 1 MiB from `events.csv` after a normal stop or time limit. It requires matching start and end events, ordered state changes, a known screen state before the end, and agreement with the pause and rate change summaries. A missing or invalid event history leaves the duration unconfirmed without hiding the rest of the report. The motion-only exporter uses the same pause and resume checks and continues to omit screen events.

New summaries add `reversals` and `duplicates` for consecutive measurement timestamps and `max_early_ns` for the largest amount by which receipt preceded measurement. The original signed maximum delay stays in the file. When every receipt is early, the screen shows no applicable nonnegative delay. Any early receipt puts timing assessment on hold. The measured rate is marked as a reference in that case. New recordings also set a per-stream `outside_session` flag for any measurement or receipt strictly before the start or after the end. The phone then hides the affected rate. Missing flags in older logs do not establish that the bounds were respected. A malformed flag leaves the total unconfirmed. The app never corrects the original clock values. Missing fields in older summaries stay unknown. Unsupported sensors, registration failures and active sensors without samples have distinct states.

The quality screen also shows the recording app version and build, screen-off setting and reported placement saved in the selected session. Settings that were not recorded stay unknown. An explicit unspecified placement remains distinct from unavailable information.

The byte counts cover **uncompressed files currently stored** for the standard export, optional GPS files and optional light and proximity files separately. Only the selected session is measured, using file attributes on the history queue. These counts exclude local notes, unrelated files, generated recovery markers and ZIP overhead. A missing GPS folder is normal. An unreadable or invalid member leaves its group's size unknown. A size alone does not confirm that a recording is complete or that a ZIP can be saved.

### Inspect a saved waveform

From 記録品質を見る, choose 動きの波形を見る. This option appears for a normally finished or time-limited record with consistent summary counts and at least one stored sample of acceleration or angular velocity. Select the measured accelerometer (including gravity, m/s²) or gyroscope (rad/s). The three panels show device X, Y and Z with one symmetric scale per view and a zero line. Each axis lists the minimum and maximum in the selected interval.

- The horizontal axis uses elapsed measurement time. The labels mark the start, midpoint and end. When space is tight, the midpoint moves to its own row and the axis units can appear above the value range. Gray spans are pauses. A new line starts after a pause, a sequence gap or an active measurement interval over 250 ms. A missing sequence number is distinct from a long interval. Early receipts are counted. An invalid time order, a row crossing a pause or a malformed or truncated recording prevents display of the affected stream. The original files and export remain available.
- Use 全体 for the entire recording or 10秒ずつ for a closer look. Move the slider or step to an adjacent interval. A sample exactly on a ten-second boundary belongs to the following interval, except at the end of the recording. Empty intervals stay empty. At the two-hour automatic stop, only a trailing delay of at most 250 ms with no measurement at or after the limit is included in the preceding page. The page shows that empty duration and retains the exact recording end and pauses.
- The ten-second view counts gaps and missing sequence numbers within the displayed interval. A separate warning (区間をまたぐ分) counts a long active interval or missing numbers between the previous measurement and this interval's first measurement. It appears only on the page containing the later measurement, even across empty pages. If the first measurement of the recording arrives on a later page, 最初の測定まで identifies any initial sequence gap or active gap already counted in the overview. A late first sample alone never implies missing measurements.
- A separate cancellable reader checks the selected file, keeping the first, lowest, highest and last value per display column and continuous run in time order. It retains the overview, page offsets and at most one boundary warning per page. Switching sensors starts a fresh read. The viewer limits one file to 512 MiB, two million rows, three hours, 2048 breaks and 2048 display columns. A row can contain at most 1024 bytes before its newline. No data is written or sent.

### Device rotation changes

[RotationSeries](src/main/java/com/snkisk/ski/RotationSeries.kt) implements the threshold clock of [vertical-v1](../analysis/turn_candidates.py) for the Android game rotation vector. Feed it the whole session in measurement order, including pause boundaries and the unmodified receipt clock. It does not resample or retain a list of attitudes. Its limits are three hours, five million measurements, 2,048 pauses and 50,000 entries each for transitions and unavailable spans.

[RotationDirection](src/main/java/com/snkisk/ski/RotationDirection.kt) projects each short relative rotation onto the reference vertical. It needs sustained rotation in both directions to emit a change. The event includes the estimated start, when it became observable, the receipt time through confirmation and the signed rotation used to confirm the new direction. This describes the phone. A change of grip can also produce an event.

Pauses, missing sequence numbers, gaps over 250 ms and implausible steps restart the detector. Adjacent unavailable spans are combined, including unobserved time at the edges. A malformed row invalidates the whole result. The app does not treat the lack of samples as evidence of stillness.

[RotationReader](src/main/java/com/snkisk/ski/RotationReader.kt) reads only the game rotation vector CSV from a completed, consistent local session. It checks the recording metadata, session ID, sample and receipt clocks, event history, resume failures, quaternions and final counts. A missing sequence number interrupts the estimate. A parse error or count mismatch discards the report. Neither the ZIP exporter nor any other sensor CSV is needed.

The input limits for this reader are stricter than those for the estimator. The single CSV must fit within 512 MiB and two million rows. The reader checks for cancellation and a 120-second processing limit. It holds the shared lock against removal while reading and checks the file snapshots again before returning. The report stays in memory. This is separate from exporting a ZIP, which retains its own selection and validation.

## Standard ZIP contents

Choose ZIPを保存 in history. The [standard export state](src/main/java/com/snkisk/ski/StandardExport.kt) allows one standard or GPS-inclusive export at a time across activities in this process. History shows the current step while the document picker is open and while the selected ZIP is being written. You can still start a recording. The original session stays on the phone.

Canceling the picker releases the selection. File operations use the same queue as history edits and removal. The app reports success only after closing the output. A provider failure or process exit can leave an incomplete document. Check the copy before deleting the original. To retry, select the session again and choose a new destination. The app does not resume interrupted writes automatically.

The [standard export](src/main/java/com/snkisk/ski/MotionArchive.kt) copies only the twelve supported sensor streams present in the recording and the recording files described above, including saved annotations. It omits unknown files and subdirectories, even for an interrupted session. An absent end marker produces an `unclean` marker in the ZIP only. A recognized entry that is not a regular file fails the export so it can be retried.

This archive contains precise motion, session identifiers, original clock readings, device status and any annotation history. Keep it private. Any future optional source needs a separate file and an explicit review of what can be shared.

## Motion-only export format

The [schema 4 writer](src/main/java/com/snkisk/ski/MotionOnlyZip.kt) builds a separate archive. The original recording and the two existing ZIP choices stay intact. Only a clean stop or time limit with consistent summaries and at least one nonempty eligible channel qualifies. The [plan](src/main/java/com/snkisk/ski/MotionOnlyPlan.kt) lists each channel and row count for confirmation. It checks the recording again at write time and before adding the final counts. Changed sources, inconsistent rows, cancellation and write or close failures must never report success. An incomplete file may remain at the destination.

Each export gets a new random ID and fixed member timestamps. It contains acceleration, angular velocity, gravity, linear acceleration and relative rotation when recorded. It keeps independent sample times and receipt times relative to the start, counts, accuracy, timing flags, pauses, rate changes and failed resumes for these channels. It omits the original ID, calendar and uptime readings, GPS, pressure, magnetic field, north-referenced rotation, uncalibrated readings, device information, placement, annotations and private text. Motion itself can be recognizable. File services may record the time of export.

Conversion reads bounded rows from one channel at a time. It allows up to 2 million readings and 512 MiB of input per eligible channel, 1 MiB of events and three hours per recording. Keep the standard archive for diagnostics and recovery. The [PC tools](../analysis/README.md#android-motion-only-zip) can check, replay and plot the separate archive. CI uses a synthetic Kotlin fixture under `app/build/test-recordings/`.

## Saving only motion

Before confirmation, the history queue checks the relative rotation rows, including their sequence, timestamps and quaternion lengths. A length outside the allowed range rules out the whole channel. If other channels remain, the app shows the excluded count and offers to save the rest. Only explicit confirmation opens the destination picker. Cancellation, a changed file snapshot or a malformed row during this check stops the export. If no channels remain, keep a standard ZIP instead.

In 記録品質を見る, choose 動きだけをZIPで保存 for a completed recording. Check the time, duration, included sensors and counts on the device. The time shown here identifies the local session. It is absent from the archive. Choose a trusted destination for the new random filename. The two existing full-data choices remain available in history.

The app checks the confirmed recording again before opening the selected document. Conversion runs on the history queue, with new recording and removal disabled until the write finishes. The progress count measures converted rows. Wait for the completion message after the destination closes. The job survives rotation. Losing the process discards the confirmation. Start again from history if the result is unknown. If the recording changes while the picker is open, the app stops before writing. The provider may already have created an empty file. After stopping or a write failure, check the destination for an incomplete file. The app leaves provider documents and the original recording in place.

If a recording is incomplete or its counts, times or rows disagree, keep a standard ZIP. For a transfer check, follow the [motion-only ZIP instructions](../analysis/README.md#android-motion-only-zip). The date of the file itself can reflect when or where you saved it.

## Removing a recording

Open 記録品質を見る for one saved session and tap この記録を端末から削除. Check the title, time, estimated size and affected data. Confirm only after saving the data you need elsewhere. Standard ZIPs omit GPS, light and proximity. All ZIPs omit local titles, notes and markers. Removing a recording permanently deletes its files, including any travel and label history, and its local notes and markers. Existing exported ZIPs stay in their chosen locations.

The app reserves the idle recorder during removal. It checks the session ID, header, directory and file snapshot again on the history queue. This serializes removal with edits and exports. An active waveform read finishes before removal. A changed or unrecognized source is left alone. An atomic rename to `.ski-removing-<id>` commits the request without copying the recording. Cleanup removes matching local files and recording members, then the header and directory. Reloading history retries unfinished cleanup and shows a warning if files remain. It never schedules ordinary recordings for deletion.

## Local titles and notes

Choose メモ・滑走条件 for a completed recording with samples. Every field is optional. Titles can use up to 60 UTF-16 code units and memos can use up to 1,500. Leading and trailing whitespace is trimmed. The list shows the title and 滑走条件あり when conditions are present. It omits the memo and all seven condition values.

Open 滑走条件を追加 or 滑走条件を編集 to enter a ski area, trail and skis (up to 60 UTF-16 code units each) and select a difficulty, snow surface, weather and crowd level. These fields describe the whole session. Use the memo for changes during the day. Every selector starts at 未指定. 滑走条件の入力を消す clears just those seven fields in the draft. Save to apply. Rotation retains the draft in memory. Cancel discards it. The separate deletion action clears the title, memo and conditions together after confirmation.

The [condition codes](src/main/java/com/snkisk/ski/SkiConditions.kt) are stable across label and ordering changes. Notes use schema 2 when any condition is set. Clearing all conditions and saving returns the file to schema 1 with a new revision. Do this before reverting to an app that can only read schema 1. The reader rejects unsupported versions or condition codes. The file limit is 16 KiB after JSON encoding.

The history queue stores one JSON file per session ID under `noBackupFilesDir/session-notes`, outside the recording directory. The standard, travel, light and proximity, and motion-only ZIPs omit these files. Their names never use the text. Edits check the saved revision, sync a temporary file and atomically replace the previous version. Deletion keeps only empty fields and the new revision so an old draft cannot restore deleted text. An unreadable note does not block access to the recording. No note history is kept.

### Local time markers

After stopping in a safe place, tap 目印を付ける on the active recording screen. A marker captures the elapsed time at the tap, including any prior pauses. It is separate from sensor events and manual labels. Starting, pausing, paused, resuming and ending states do not accept taps. The notification cannot add markers. Wait for the saved count. One request can be pending at a time, with at most 128 saved markers per recording.

The recording writer checks the run and active interval, then atomically replaces a bounded list under `noBackupFilesDir/session-markers`. A failed write leaves earlier markers in place. The normal motion storage and error checks still apply. A successful marker does not guarantee a complete recording.

For a completed editable session, open 区間を編集 and add or edit a label. Use a marker to fill either endpoint, then check the exact elapsed seconds before saving. The two endpoints must form a valid interval. A missing or unreadable marker list does not block manual entry. The marker file stays on this device. Saved annotations, including any times you took from markers, are still part of both ZIP formats. A marker alone is never a turn reference.

## Post-session labels

History uses the recorded start time, with a file timestamp for recovery. A session with positive duration and samples is editable after a manual stop or the two-hour limit. Incomplete and interrupted sessions remain exportable. The editor accepts overlapping half-open intervals in elapsed seconds. An empty end field preserves the exact recording end. The categories describe self-reported activity, including handling the phone. 大回り, 中回り and 小回り use `long_turns`, `medium_turns` and `short_turns`. Editor drafts now keep the kind by name. The editor also recognizes the ten positions used in earlier drafts. They do not establish individual turns, technique or performance.

A new optional `annotations.json` uses schema 1. It binds a session ID and duration in ns to an ordered `history` of revisions and the corresponding `current` entries. Each creation uses its revision number as the ID. Updates keep that ID, and deletion removes the current entry but retains its history **in the exported ZIP**. Ranges store integer nanoseconds as decimal strings. The author is `self` and the method is `manual_after_session`. Confidence can be unknown, low, medium or high. Edit times are UTC, and revision numbers determine order across clock changes.

The app queues reads, edits and exports on one executor. A save rechecks the completed session and previous revisions, serializes at most 1 MiB of annotations, syncs a temporary file and atomically replaces the document. Only then is success reported. A stale save, a failed write or an unreadable document requires reopening the saved state. The original sensor files never change. ZIP export ignores temporary files. Sessions without annotations still work.

## Verification

Run the verification command from the root README. The two editable icons live in [artwork](artwork). Follow [the generation steps](artwork/README.md) to update Android launcher layers and the iPhone catalog together. The notification continues to use the separate 24 dp recording vector.

1. In a safe stationary setting, try each rate. Set placement, rotate the screen and check that canceling changes keeps the last confirmed values. Compare the requested rate and placement in metadata with the selection. Check counts and measured rates, turn the screen off and verify a recording notification after wake. End from that notification, reopen the app and compare the displayed counts with the archived CSV files.
2. Start again. Return from Home, check that elapsed time advances and stop from the app. Confirm the notification and wake lock are gone.
3. Deny notification permission and explicitly start in screen-only mode. Verify interruption on leaving the screen. Force-stop a test run, relaunch and export the unfinished session.
4. On a physical phone repeat for 30–60 minutes offline. Compare screen transitions, per-stream coverage, time anchors and battery use, including in power-saving mode. Keep logs and device details out of public issues and CI. Emulator results cannot establish real-device continuity, thermal behavior or on-slope readiness.
5. In history, label a finished recording, rotate the screen mid-edit, change a span and delete it. Confirm a blank end matches the exact recording length. Export again and compare all original ZIP members byte for byte. Verify the current labels and complete edit history. Try an out-of-range span and check that an interrupted recording still offers export only.
6. Pause, check the motion and optional GPS row counts remain stable, lock the screen and reopen the app. Resume, then end during another pause from the notification. Check that listeners stop, the wake lock is released, and counts and rates match the exported data.
7. Open quality details for both a new and a legacy session. Compare counts, intervals and both receipt extremes to the ZIP, then rotate the display and try larger text. Check that missing reversal counts remain unknown in older logs.
