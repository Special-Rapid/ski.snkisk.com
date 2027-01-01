# Ski Motion for iPhone

The Swift layer connects [Core Motion device updates](https://developer.apple.com/documentation/coremotion/cmmotionmanager/startdevicemotionupdates%28using%3Ato%3Awithhandler%3A%29) to a Foundation writer. The export package writes a separate elapsed-time ZIP. The [SwiftUI app](Phone/SkiMotion.xcodeproj) supplies the [motion usage description](https://developer.apple.com/documentation/bundleresources/information-property-list/nsmotionusagedescription) and bundles the privacy manifest and ZIPFoundation notice.

Open the project with Xcode 26.3, choose the shared SkiMotion scheme and run on an iPhone with iOS 16 or later. Configure a suitable signing team locally for a real device. The simulator normally has no motion source. The app disables recording in that case and still shows history. Only a Debug simulator build can use the isolated, visibly labelled synthetic input for UI tests.

- The app stays in the foreground. Leaving the active scene interrupts a recording, including during preparation. A new recording always requires an explicit start. The app leaves system auto-lock settings unchanged. For a hands-free indoor test with the progress display visible, optionally check 今回の記録中は画面をつけておく before starting. This uses the [app idle timer](https://developer.apple.com/documentation/uikit/uiapplication/isidletimerdisabled) only for the active recording. The choice defaults to off and resets on leaving the app, failure or stop. Keeping the screen lit uses more power. Manual lock and leaving the app still interrupt recording.
- The phone model prepares a backup-excluded Application Support/SkiMotion folder, creates the writer off the main actor and defers sensor start until the same request is still active. While recording, the displayed average counts admitted frames per elapsed second, including startup. Pending frames can still be waiting for disk.
- Optionally open 端末の収納方法 before starting. Choose where you carry the phone, which way its top edge points, and how firmly it is held. Each choice starts unspecified, persists between sessions in the open app and locks when you request a recording. This self-report does not calibrate the sensors. History distinguishes unspecified choices from missing details on older logs. It shows the recorded app version and build independently when available.
- If another operation still holds exclusive access to the recordings, the phone reports that recording did not start. Let the operation finish, select any optional inputs and screen setting again, then tap 記録を開始. The rate and placement stay selected. The phone never starts automatically when access becomes available.
- History reads the small metadata and end files. Missing or invalid markers are unconfirmed. A finalized partial session retains its interruption or error reason. Only sessions with frames and a valid end summary can request a ZIP. Channel validation occurs during export.
- Confirm export to open the system share sheet. Dismissing the sheet removes the temporary copy. Leaving while preparation is pending cancels it. The source stays in the app. Removing the app deletes local history.

The phone target uses the [AppIcon catalog](Phone/Assets.xcassets/AppIcon.appiconset) in both build configurations. Follow the [shared mobile icon instructions](../app/artwork/README.md) to regenerate it. Simulator CI checks the compiled catalog and primary icon name in the built application.

The initial development target has no previous release in this repository. The [version number](https://developer.apple.com/help/glossary/version-number/) is 0.1.0 for the first experimental recording contract. The separate [build number](https://developer.apple.com/documentation/BundleResources/Information-Property-List/CFBundleVersion) is 1. CI checks both in the built simulator app. The identifier, signing, store records and any previously uploaded build numbers must be confirmed before distribution.

## Foreground capture

On an explicit start, create one `MotionCapture` off the main thread. Use a single `CoreMotionSource` for mutually exclusive sensor checks and recordings. Retain it through completion. Use `progress` to distinguish accepted and pending frames. The caller must call `stop()` on a manual stop and `interrupt()` on loss of foreground activity. Wait for completion before starting the next session. Dispatch UI updates to the main actor.

- The input requires processed device motion and the arbitrary, vertical-Z frame. Choose 25, 50 or 100 Hz. A serial operation queue stamps receipt before copying the frame. At most 512 frames can await or undergo a write. A separate control queue stops sensor delivery even when disk writes are blocked. An overflow stops new admissions, drains the accepted prefix and records `overloaded`.
- Each stream starts its own two-second delivery timeout immediately before requesting samples. Preparing files and waiting for the main actor do not use that allowance. Session elapsed time and the two-hour limit still include preparation from the common clock origin.
- Two seconds without delivery, an explicit sensor error or a normal stop with no frames yields an error. The timer and incoming receipts check the two-hour limit. The first terminal request closes admission. The completion reports `finalized` only if all four channels and their end marker were written. Inspect the reason separately. The absence of a marker is never success.
- Sensor [timestamps](https://developer.apple.com/documentation/coremotion/cmlogitem/timestamp) and uptime serve local interval calculations. Under the [system boot time usage declaration](https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype), raw uptime values stay on the device. Export must use elapsed times relative to the session. Only synthetic fixtures can be zipped directly for tests.
- Live attitude direction remains `unknown`. [Compare both conventions locally](../analysis/README.md#compare-iphone-attitude-conventions) with a controlled recording from a tilted initial pose about two different axes. Check the physical motion independently before enabling attitude conversion. Replaying the other three channels requires explicit stream selection.

### Optional accelerometer in the recording engine

The engine can request [accelerometer measurements](https://developer.apple.com/documentation/coremotion/cmacceleration) in g, including gravity. Select 加速度（重力を含む） before starting. It is off for each new session. The five-second check covers the processed channels only. During capture and in history, the extra stream shows its own status. Share it separately with 追加の加速度だけを共有 after a clean stop and a confirmed auxiliary finish. The same Core Motion manager requests the selected rate. The accelerometer has a separate serial delivery queue and a separate writer. It shares the session start, with independent measurement and receipt times, sequence numbers and timing statistics. There is no resampling or pairing with processed motion.

- Ending before the accelerometer request records `notStarted` locally. An empty stream after a request reports `silent`. Neither can be exported as a completed acceleration recording.
- Only an opted-in session sets `record_acceleration` in its private metadata. The first valid sample creates `accelerometer.csv`. An independent `acceleration.json` records the terminal state and timing. A missing summary or a write failure leaves the auxiliary count unverified. A finished accelerometer does not imply a successful main recording.
- Unsupported hardware, a sensor error, two seconds without a receipt, 256 outstanding writes when another sample arrives, a known capacity below 96 MiB or a write failure stop only the extra stream. All files still share the same device and free space. The main capture keeps its own lower limit.
- Stopping closes both inputs. The callback waits for accepted writes and finalization on both queues. Check the optional status independently of the four processed streams. The seven-file export excludes the accelerometer, its summary and the opt-in flag.

### Saved sensor settings

Open 頻度とセンサーを保存・呼び出し while idle to keep one [preset](Phone/Sources/MotionPreset.swift) on this phone. Save or replace the requested frequency (25, 50 or 100 Hz) and the selected independent accelerometer, gyroscope and magnetometer. To recall them, compare the two selections and confirm 保存した設定を使う. The confirmation lists the frequency and supported inputs that will be used. Unavailable inputs are named before confirmation and left out. Erasing a preset leaves the current selection intact.

The app never recalls a preset automatically. It never saves or restores placement, display, location, altitude or permission choices from it. The active frequency and selected channels are still reflected in the recording as usual. The estimate updates with the selection. The preset lives in `motion-preset.json` under the backup-excluded records root, outside every session and ZIP.

A separate actor checks the displayed revision before replacing a saved preset or erasing it. Local writes use atomic replacement. A changed file blocks recall until it is reloaded. A malformed small file can be cleared or replaced after confirmation. A file over 1 KiB or an I/O failure disables the preset operation. Manual recording remains available. Leaving the foreground, starting a trial, recording or changing a sensor selection invalidates a pending recall.

### Independent sensor capture

Under 今回だけ追加する測定, select any combination of supported inputs. These settings reset on stop, start failure or leaving the active scene. Additional channels use more storage and power. Nearby objects can affect magnetic measurements and the readings may reveal details about the surroundings. The [phone tests](Tests/Phone/SensorOptionsChecks.swift) cover concurrent selection and partial failure.

During recording, the stop button appears above the individual reception states. History shows counts, measured rates and warnings beside the selected channels. A share request holds one recording and either the processed set or exactly one additional sensor. The phone checks each stored choice separately. An unreadable summary disables sharing for the affected channel. A failed export leaves the private recording intact.

The [simultaneous capture tests](Tests/SensorChecks.swift) exercise the engine. The three optional motion sensors share one Core Motion manager with the processed channels. For each requested sensor, only its own serial callback queue stamps receipt and only its own writer touches the CSV. Each writer admits at most 256 outstanding readings, up to 768 across all three. Delivery starts and stops on a common control queue.

| Input | Native values | Private metadata flag | Local files |
| --- | --- | --- | --- |
| Acceleration including gravity | g | `record_acceleration` | `accelerometer.csv`, `acceleration.json` |
| [Gyroscope](https://developer.apple.com/documentation/coremotion/getting-raw-gyroscope-events) | rad/s | `record_gyroscope` | `gyroscope.csv`, `gyroscope.json` |
| [Raw magnetic field](https://developer.apple.com/documentation/coremotion/cmmagnetometerdata/magneticfield) | [µT](https://developer.apple.com/documentation/coremotion/cmmagneticfield) | `record_magnetometer` | `magnetometer.csv`, `magnetometer.json` |

Gyroscope and magnetometer summaries carry their stream name and unit. Acceleration retains its existing untagged summary. The gyroscope and processed rotation rate have independent timing and filtering. Magnetic readings can carry information about the local surroundings. Keep the original files private.

Each input can fail or time out independently. Known capacity below 96 MiB stops all optional inputs. A session stop closes admission under the main lock and then each optional lock in declaration order. One final clock reading covers the accepted inputs. Completion waits asynchronously for all selected writers, including failed ones. The main result still describes the four processed channels. Inspect each extra status separately. Confirm sustained rates, gaps, power use and heating on devices before relying on simultaneous collection.

### Relative altitude and pressure input

The [capture layer](SkiMotion/Recording/AltitudeCapture.swift) accepts an optional, independently authorized [CMAltimeter](https://developer.apple.com/documentation/coremotion/cmaltimeter) input. It defaults to off for every recording. Tap モーションの許可を確認 before selecting 相対高度と気圧 if the motion authorization is undecided. The permission check uses [relative updates](https://developer.apple.com/documentation/coremotion/cmaltimeter/startrelativealtitudeupdates(to:withhandler:)) without a writer. It discards all values and prevents a trial or recording from starting until it stops. The first callback, a settled [authorization status](https://developer.apple.com/documentation/coremotion/cmaltimeter/authorizationstatus()) on return to the foreground, cancellation, backgrounding or a 15-second timeout ends the check. Authorization alone never selects the option. An unavailable or unauthorized input records its own outcome without starting updates. The app does not request GPS or absolute altitude.

Each enabled session sets `record_altimeter` in private metadata. Each row of `altimeter.csv` stores one timestamped event. In `values_native`, [relative altitude in meters](https://developer.apple.com/documentation/coremotion/cmaltitudedata/relativealtitude) comes first and [pressure in kPa](https://developer.apple.com/documentation/coremotion/cmaltitudedata/pressure) second. The CSV keeps the native measurement time, receipt time and flags. The first event is the reference. Each recording starts a new reference and never restarts altitude updates mid-session. Check `altimeter.json` for the reference time relative to the session, the initial value, units, counts, maximum intervals, timing warnings and terminal status. Atmospheric conditions can affect the readings.

The input uses its own delivery queue and admits up to 64 outstanding events. Disk writes run on a separate serial queue. There is no requested altitude rate. A measurement interval above ten seconds is flagged. Fifteen seconds without a callback ends this input, including the wait for the first event. Both thresholds are provisional. A failed input or less than 96 MiB available stops this channel independently. A main recording stop waits for accepted writes before publishing its result. The four existing ZIP options exclude both files. Deleting the private recording includes them even when only one file remains.

[Capture tests](Tests/AltitudeChecks.swift) use synthetic events. Verify initial authorization, timing, a known floor change, power and concurrent motion capture on a physical iPhone.

### Optional speed and course input

Tap 位置情報の許可を確認 before a session to request [When In Use authorization](https://developer.apple.com/documentation/corelocation/requesting-authorization-to-use-location-services). A separate manager handles just the permission prompt. Permission does not select this option. Choose 速度と進行方向 for one session with precise location enabled. Changing apps clears the choice and interrupts any active recording. There is no background location mode. The five-second check never starts this input.

The [location source](Phone/Sources/LocationInput.swift) uses a new Core Location manager on the main run loop for each selected recording. Check authorization and foreground state again before starting and on each batch. Process [updates in delivery order](https://developer.apple.com/documentation/corelocation/cllocationmanagerdelegate/locationmanager(_:didupdatelocations:)) with a shared receipt stamp. A temporary [locationUnknown error](https://developer.apple.com/documentation/corelocation/cllocationmanagerdelegate/locationmanager(_:didfailwitherror:)) leaves the service active. Withdrawal or reduced accuracy stops this input. The service uses the fitness activity type, best accuracy and no distance filter. It can increase power use. A fresh fix, its source and accuracy still depend on the device and conditions.

The [travel input](SkiMotion/Recording/TravelCapture.swift) marks `record_travel` in the private session metadata. The source passes only the needed values to the writer. Coordinates and place names have no fields. Stored speed and course can still reveal movement patterns. History shows the counts in the local summary, including separate totals of usable speed and course values.

Each `travel.jsonl` row keeps the measurement and receipt dates in UTC seconds, the monotonic receipt offset in nanoseconds and a sequence number. Speed and speed accuracy are in m/s. Course and its accuracy are in degrees. Horizontal accuracy is in meters. Simulation and accessory flags are optional. The writer retains finite raw values. It marks speed and course independently. A negative [speed accuracy](https://developer.apple.com/documentation/corelocation/cllocation/speedaccuracy) or [course accuracy](https://developer.apple.com/documentation/corelocation/cllocation/courseaccuracy) invalidates the corresponding value. Both require nonnegative horizontal accuracy. Zero is valid for speed and for a course of north.

Observations from before session start increment a counter only. For ages from zero to five seconds, subtract the age at receipt from the monotonic offset. This gives an estimate. Future, stale, repeated and out-of-order observations have no usable measurement offset. A discrepancy over 250 ms between clock durations ends only this input. Missing values never become stationary samples.

The writer buffers up to 64 pending observations and saves at most 100,000 rows. A 30-second silence is recoverable. Denial, reduced accuracy, low space, overload or write failure can stop this input independently. Completion awaits the queue and the `travel.json` summary. Deleting the recording lists and removes both files. The standard, additional sensor, interval and recovery ZIPs exclude them.

### Space for recording

Before starting, 保存量の目安 shows a planning estimate for 30 minutes and two hours. The app budgets 256 bytes per row at the selected rate for each of the four motion streams and each selected independent sensor. The paired altitude row uses 256 bytes and speed and course use 768 bytes per event, both assuming 10 events per second. Actual event rates and row lengths vary. Add 10 MiB for metadata and other small files, then round up to whole MiB. ZIP creation and copies need extra space.

The phone reads free space off the main thread when the recorder appears or returns to the foreground, including after closing history. Only the latest request can update the idle display. Warnings account for the 64 MiB recording reserve or 96 MiB when optional inputs are selected. Estimates never block a start. Unknown space stays unknown.

The app checks [available capacity for important usage](https://developer.apple.com/documentation/foundation/checking-volume-storage-capacity) on the volume holding the private records. A reading below 128 MiB prevents a start before a session is created. During capture, a reading below 64 MiB stops admission and drains accepted frames. These are initial reserves, not a prediction of how long a session will fit. Unknown capacity does not block recording. A sudden drop can still prevent the last write or the end marker.

A separate worker checks about every five seconds with at most one request pending. It never holds the admission lock while querying. Recording can stop even when the query is slow. Whichever stop closes admission first wins. A failed write still takes precedence over a storage interruption.

The [disk space declaration](https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype) uses E174.1 for write checks and 85F4.1 to display available space on the device. The local end marker retains `reason=interrupted` and adds `stop_detail=low_storage` so the recorder and history can explain the stop. The ZIP has the same contents as an ordinary interruption apart from its new export ID. Space for export is a separate requirement.

### Phone conditions during a recording

The [phone monitor](Phone/Sources/DevicePanel.swift) enables battery monitoring only for a foreground recording. It keeps any previous setting, polls at most once a second during capture and requests a final reading on a manual stop or interruption. The [summary](SkiMotion/Recording/DeviceStatus.swift) retains the first reading, changes and a reading after about a minute without change. It aggregates the readings in constant space, using the same monotonic origin as motion. Capacity uses the existing volume checks. A change between polls can be missed. Automatic stops use the latest available observation and never wait for the phone UI.

Open 端末の状態を見る in history to inspect the observation window, the largest gap including both ends, first, last and minimum battery percentage, power connection, Low Power Mode, peak thermal state and lowest available MiB. A gap above 65 seconds or more than five seconds after the last observation adds a notice. These are visibility thresholds. The figures describe the entire device. Charging, missing readings and intervals without observations limit comparisons.

The optional `device` object in the private `end.json` stays on the phone. No ZIP contains it. Older records and invalid summaries retain their existing motion and sharing behavior. Removing a recording removes its summary with it.

## Five-second sensor check

Before recording, choose a rate and open センサーを確認. Place the phone on a level surface indoors and tap 5秒間試す. The test uses the same [Core Motion manager](https://developer.apple.com/documentation/coremotion/cmmotionmanager) as the recorder. It has no file writer, location access or display hold. It ends on an independent five-second deadline, cancellation, loss of foreground or sensor error. No callbacks carry over into another test or a recording.

The four processed channels arrive in one frame. The panel counts those frames and derives one [measured rate](https://developer.apple.com/documentation/coremotion/cmmotionmanager/devicemotionupdateinterval) from their measurement timestamps. It distinguishes no frames, one frame, long gaps, timing problems and a last receipt more than 250 ms before the deadline.

The first second is for placing the phone. The remaining four seconds require at least 80 samples, no interval over 250 ms including the edges, valid values and consistent timing with delivery delays from 0 to 250 ms. The panel then shows mean gravity magnitude in g, root mean square and peak angular speed in rad/s and root mean square user acceleration in g. These describe processed readings. They cannot certify stillness, calibration or suitability for skiing.

## Recording contract

Create one `SessionWriter` in an existing private directory on a serial write queue. Pass the capture start, measured time and receipt time as seconds in the same uptime domain. Pass the receipt's UTC clock reading separately. The caller supplies the attitude direction or marks it unknown and uses the arbitrary horizontal reference with vertical Z. The writer never reads a system sensor or requests permissions.

- A frame produces four schema-1 CSV rows with a common sequence and timestamp. They store attitude in xyzw order, rotation rate in rad/s, gravity in g and user acceleration in g. No sign or unit conversion is applied here. Each channel's original measurement time in seconds is kept in `native_time_s`. Uptime values are rounded individually to integer ns before subtraction. The requested Hz in metadata is a target.
- Backward or repeated measurement times, a reversal in receipt time, gaps over 250 ms and early receipts are flagged in the CSV. The writer preserves those observations. A change of more than one second in the UTC mapping produces another row in `time-anchors.csv`.
- The writer flushes pending data after a second of incoming events or 128 frames. On finish, it synchronizes and closes every channel before publishing `end.json` via atomic replacement. Unexpected termination may lose the most recent buffered frames. Never interpret a missing marker as a complete recording.
- A bad sample or write failure leaves the recorded prefix for recovery and closes this writer. An invalid end time or an empty normal session cannot produce a success marker. A second close or late write fails. The caller must manage capture lifetime and bound any upstream queue.

The [replay tool](../analysis/README.md#replay-and-comparison) handles unit and attitude conversions. Genuine paired device measurements are still needed to verify direction, signs and uptime behavior. This test does not establish background collection on iOS.

## Timing in history

Open 記録品質を見る in history after recording. All four channels share a Core Motion timestamp and receipt time. The writer updates one summary per frame and embeds it in the private `end.json` as `timing`. The phone checks time and count bounds and verifies a versioned CRC-32 over the session ID, counts and durations without reopening the CSV files. This detects accidental changes to the saved summary. It cannot detect incorrect measurements or establish that the CSV contents match the summary. If an older session lacks the summary or details fail validation, history still shows the available session data. The relative-time ZIP retains its existing seven members and excludes this local summary.

- Measured Hz is the number of intervals divided by the seconds between the first and last measurement. It is unavailable with fewer than two frames, a measurement before recording started, a duplicate or a reversal. The live acceptance average on the recording screen measures callbacks per elapsed second.
- A gap is a positive measurement interval over 250 ms. The gap count cannot determine the number of missing frames. The maximum interval uses positive intervals only.
- Maximum delay uses receipts at or after measurement. Early receipts have a separate count and maximum lead. A missing maximum is unavailable. Multiple anomalies in one frame still count as one timing warning. Device clock shifts are tracked separately.

## Elapsed-time markers

When safely stopped, tap 目印を付ける once to remember a boundary. The button is available only during a foreground recording after the first accepted frame. History displays the elapsed times down to milliseconds, rounded down. Each marker is a manual reference. It does not identify the instant of a turn.

The app samples the same monotonic clock as the recording at the tap. The control ignores taps within 300 ms of a saved marker to prevent accidental double taps. This leaves the times in existing recordings untouched. A separate serial writer accepts one pending save at a time and atomically replaces `markers.json` inside the recording directory. Schema 1 stores the recording ID and up to 128 strictly increasing, decimal nanosecond strings in `elapsed_ns`. No new marker is admitted after two seconds of silence or at the two-hour limit. The completion callback waits for an accepted marker. A missing file is normal for older recordings. An unreadable list prevents new saves and does not invalidate the motion data.

Markers stay on the phone. All exports, including recovery, omit them. Removing the recording also removes the marker list.

## Self-reported intervals

In 履歴 choose 区間を編集 after a normal or time-limit stop. Enter elapsed seconds with up to nine fractional digits, or pick a marker for either endpoint. The default range is the whole recording. Bounds are exact integer nanoseconds from the start, inclusive at the start and exclusive at the end. Overlaps are allowed. Labels use the same activity and confidence options as Android, including 大回り (`long_turns`), 中回り (`medium_turns`) and 小回り (`short_turns`). Each entry is a self-report about a time range. It cannot establish the timing or direction of a turn.

The private [interval log](SkiMotion/Export/IntervalLog.swift) in `intervals.json` holds the recording ID, duration, method and ordered revisions. Each revision contains the change time, operation and original creation number. Additions and edits include the full interval and optional memo of up to 256 UTF-16 code units. Deleting an interval keeps its past content in 変更履歴. Removing the recording deletes the log as well. The app limits the log to 512 revisions and 1 MiB. At the revision limit it becomes read-only.

The same actor serializes edits and removal. It checks the saved recording, marker list, log identity and complete revision chain before each atomic replacement and verifies the result by rereading it. A stale editor must be reopened. The log is independent of title, notes and motion files. Normal, extra-sensor and recovery ZIPs all omit the interval log.

## Local titles and notes

After a normal or time-limit stop, open メモ・滑走条件 in history. You can enter a single-line title (up to 60 UTF-16 code units), a memo (up to 1,500) and the conditions for the session. Every field is optional. History shows the title and whether conditions are present. Saving trims surrounding whitespace. Closing with edits offers to discard them. A failed save leaves the editor open.

Use 滑走条件を追加 or 滑走条件を編集 to enter a ski area, trail and skis (up to 60 UTF-16 code units each). Difficulty, snow surface, weather and crowd level start at 未指定. Their [stored codes](Phone/Sources/SkiConditions.swift) match the Android choices. Use the memo for changes during the day. 滑走条件の入力を消す clears only the seven condition fields in the draft. Save to apply. Clearing the whole note asks for confirmation and leaves the recording intact.

The app uses schema 2 only when conditions are present. Removing all conditions and saving returns the note to schema 1 with a new revision. Do this before rolling back to a build that can only read schema 1. The reader rejects unsupported formats or choices. Each file is limited to 16 KiB after JSON encoding.

The app stores notes under `notes/<session UUID>.json` in the backup-excluded private records directory, outside each recording. All shared ZIPs and their filenames omit the title, memo and conditions. A single actor checks the session and previous revision, replaces the file atomically and reads it back. Clearing retains an empty entry with a newer revision. A missing entry starts blank. An unreadable entry blocks editing for that session only. Deleting the app removes these notes.

## Removing one recording

Open 容量と削除 in history. Check the title, date, size before compression and the data listed. Save any needed copies first. The standard ZIP omits notes and optional sensors. Choosing この記録を削除する permanently removes the private recording, all these sensor files and the corresponding note. Exported copies remain at their destinations. Canceling keeps the source unchanged.

The history actor serializes edits and removal. Recording and finalization, note editing, ZIP creation and a presented share sheet hold the store in use. An old confirmation cannot remove a different or changed session. A recording with a valid header can be removed even if its end marker is missing. Removal lists each optional sensor with a CSV or summary on disk, including partial streams. Unknown members prevent removal.

After rechecking the source, the app renames the directory within the same parent to `.ski-removing-<session UUID>` without replacing another directory. This commits the decision without copying the recording. Cleanup removes only the matching note and recording files, keeping the header until last. Opening history retries committed cleanup and reports unresolved failures. Ordinary sessions are never selected for automatic removal.

## Export on explicit request

Call `SessionArchive.write(session:in:)` away from the UI thread, with the closed recording directory and a separate, app-private temporary parent. The caller must share only the returned file on user confirmation and remove it after sharing. The package uses [ZIPFoundation 0.9.21](https://github.com/weichsel/ZIPFoundation/tree/0.9.21) for DEFLATE and ZIP bookkeeping. SwiftPM locks the revision in `Package.resolved`.

- The original files remain private and unchanged. The projection rebuilds seven entries from an allowlist. It omits device uptime, actual dates, the original session ID, time anchors, absolute and native timestamps, self-reported placement, app version, build and extra fields. ZIP member dates are fixed. Each export has a fresh random ID. Motion and elapsed time can still be sensitive.
- The exporter requires final metadata, consistent counts and four channels with the same sequence and timing. It skips an entire frame if its measurement or receipt predates the start and reports that count. A malformed row or mismatched stream aborts the export. A non-successful terminal reason stays visible and prevents normal replay.
- The work directory holds the projected CSVs and ZIP, so allow enough free space for both. The operation checks cancellation between batches and during compression. Errors or cancellation before the final move discard the scratch directory. The caller can retry using the original recording. A process kill can leave temporary files for the OS or caller to clean up.

### Four channels with selected activity reports

In 履歴, 動きと区間の共有内容を確認 opens a preview for a recording with a saved interval log. It shows the original frame count for each channel and the current intervals in export order. No ZIP exists at this point. Cancelling, closing the screen or leaving the foreground discards the preview. Only 区間付きZIPを作成 starts conversion. The app holds exclusive access from the initial read through creation and presentation of the share sheet. Closing the sheet removes the temporary directory and leaves the original recording and copies already saved elsewhere intact.

The archive library provides a separate `SessionArchive.writeReported(session:in:confirmed:cancelled:)` export. Only a completed normal or time-limit recording is eligible. The caller holds the recording exclusively and passes the reviewed log. The exporter checks the current file against that snapshot before conversion and after compression. A stale or empty selection stops the export.

This produces a `SkiMotion-Reported-` ZIP with schema 8. It shares one new ID across the four elapsed-time motion files and `reported-intervals.json`. Only the active self-reports' start, end, activity and confidence are included. It omits edit times and identifiers, private memos, deleted intervals, the marker list, independent streams and device conditions. An activity or time range can still be recognizable. The ordinary export remains schema 2 without self-reports.

### Separate iPhone accelerometer export

Use `SessionArchive.writeAcceleration(session:in:)` only when the user chooses this separate export. A normal stop or time limit, the private opt-in and a finished auxiliary summary with the same session ID and rate are required. Each sample retains the three Core Motion values in g including gravity. The conversion checks the independent sequence, timestamps, total count and warning count. Measurements or receipts before the start are omitted, counted and the remaining sequence is renumbered. The other four CSVs are not read or matched by index.

The [schema 3 ZIP](../analysis/README.md#separate-iphone-accelerometer-export) contains only `accelerometer.csv`, `metadata.json`, `sensor-capabilities.json` and `end.json`. It receives a new ID each time. The only shared time base is elapsed time. Keep track of matching files locally. Standalone exports cannot establish that two files belong to one recording. Failed auxiliary writes and unavailable sensors leave the normal export path unchanged.

### Independent gyroscope and magnetometer exports

Call `SessionArchive.writeSensor` with exactly one of `.gyroscope` or `.magnetometer` to build a [schema 5 ZIP](../analysis/README.md#independent-iphone-gyroscope-or-magnetic-field). History uses this entry point after the user confirms the selected channel. It checks that the session opted into the chosen channel, the main recording ended normally or at its time limit, and the named summary and CSV agree. The export uses a fresh ID, fixed ZIP timestamps, relative nanoseconds and the original three-axis values in rad/s or µT. A selection or failure in another channel does not add its rows to the chosen export.

The four ZIP entries include one CSV, metadata, the active capability and a terminal count. Pre-start samples are excluded from the CSV and counted in the end marker. The writer checks timing flags against the original measurements before projecting. The standard ZIP still contains the four processed channels. The accelerometer uses its existing schema 3. Keep magnetic readings and derived files on trusted storage.

### Relative altitude and pressure export

`SessionArchive.writeSensor(.altimeter, session:in:)` requires an explicit `record_altimeter` selection, a clean session end and a finished altimeter summary for the same session. It exports one native pair per event. The private summary, first row, units and timing counts must agree. Negative measurement or receipt times stop export so that the first event cannot be discarded. There is no sampling-rate field.

The new schema 6 ZIP contains only `altimeter.csv`, `metadata.json`, `end.json` and `sensor-capabilities.json`. It uses a fresh ID and relative times. The other four share options continue to exclude this channel. Keep the original and the ZIP private. See the [offline transfer, replay and waveform checks](../analysis/README.md#paired-iphone-altitude-and-pressure). Choose 相対高度と気圧だけを共有 in history and confirm the contents before choosing a destination. This option is separate from the four processed channels and the other optional sensors. [Phone checks](Tests/Phone/AltitudeOptionChecks.swift) simulate authorization, denial, timeout, interruptions, invalid summaries, cancellation and removal. Verify the real permission prompt, readings and share sheet on a device.

### Separate speed and course export

Choose 速度と進行方向だけを共有 on a completed recording. The alert names the total, valid and held counts and any early stop. It explains the inclusion of unavailable raw values and the potential to infer movement. Cancel to leave the original untouched without preparing any file. On confirmation the app takes exclusive access, rechecks session identity and the displayed summary, then prepares only the travel ZIP. Closing the system share sheet discards the temporary ZIP. Copies that were already saved elsewhere remain.

The library exposes `SessionArchive.writeTravel(session:in:confirmed:cancelled:)`. Require a normal or time-limit stop, a travel selection and a confirmed, nonempty travel summary. The same writer validates the sequence, original session ID, monotonic receipt offsets, UTC correspondence, estimated times, independent validity flags and counts before committing the ZIP. A failed write, summary disagreement or incomplete final line prevents export.

The share prompt and ZIP distinguish `finished`, `silent`, `limitReached` and `interrupted`. An interruption can leave usable observations. The specific cause, including a low storage condition or permission change, stays in the phone's history.

The schema 9 ZIP contains exactly `metadata.json`, `end.json` and `travel.csv`. Each export gets a fresh session ID. Rows preserve raw fields, validity, optional source flags, receipt times and estimated measurement offsets. Held observations have an empty estimate and keep their timing reason. No private datetimes, coordinates, motion channels, notes, interval history or device state are included. Never join independent ZIPs by filename, duration or matching row numbers. Run the [PC checks](../analysis/README.md#iphone-speed-and-course) on the separate output.

### Recover a recording without an end marker

For a recording with no end marker, history offers 回収できる範囲を確認. It prepares a temporary ZIP on this phone. The preview shows the number of aligned frames, the last observed offset, why recovery stopped and any excluded or flagged frames. Review the limitations before choosing 回収用ZIPを共有 to open the system share sheet. 共有せずに閉じる discards the temporary projection. Keep the original because the missing interval cannot be measured.

The history model requests exclusive use of the recording store before inspecting the source. This excludes new recordings, removal, note editing and other exports until cancellation, failure or share dismissal. A cancelled job cannot present a stale result. Leaving the foreground cancels preparation and clears the preview. A share already handed to the system keeps its file until dismissal.

Call `SessionArchive.recover(session:in:)` off the main thread only while the source is closed and exclusively held. This opt-in library operation is independent of normal sharing. An existing end marker, including an invalid one, prevents recovery. Four matching headers, valid private metadata and active channels are required.

The projection checks each four-channel frame before writing any of its rows. It compares IDs, sequence, timestamps, timing flags, numeric values and quaternion norm. It discards leading measurements or receipts before the session. At the first broken or unequal frame, it stops without sorting, interpolating or reading past that break. A file read or write error, cancellation, an empty result or exceeding the two-million-frame input limit leaves no recovery ZIP. Only the first three hours of elapsed time are eligible.

The [schema 7 transfer check](../analysis/README.md#check-a-recovered-iphone-prefix) always treats this data as incomplete. Every ZIP has a fresh ID and contains only the four processed motion channels, relative timing, recording rate, attitude conventions and recovery information. UTC, original ID, notes, placement, phone conditions and additional sensors stay on the phone. A missing end marker never becomes a guessed stop time. No recovery can restore data that was never flushed.

## Verify

CI selects Xcode 26.3 on the macOS runner and checks both SDK versions against the [iOS 26 submission requirement](https://developer.apple.com/support/upcoming-requirements/requirement-20260428a/). The deployment target stays at iOS 16.0. It builds an unsigned Release app for a generic iPhone and runs UI tests on an available iOS 26 simulator. [Bundle checks](Tests/Phone/check_app.sh) verify the platform, SDK, app identifier, minimum OS, version, build number, motion purpose string, icon, notices and privacy declarations. The device check also verifies that the simulator fixture flags for motion, large text and recovery are absent. No signing credentials or store upload are involved.

With a Swift 6 compiler and Python 3.9 or later, run from the repository root.

```sh
swift build --package-path ios --scratch-path ios/build/swift -c release --product ArchiveChecks
python3 -B ios/Tests/check_archive.py --exporter ios/build/swift/release/ArchiveChecks
```

For the paired check used in CI, first run `./gradlew :app:testDebugUnitTest` at the repository root. Append `--android-pair app/build/test-recordings/android-pair.zip` to the Python command above. Use only this synthetic test file. [The Android test](../app/src/test/java/com/snkisk/ski/MotionOnlyZipTest.kt) and [the Swift test](Tests/RecordingTests.swift) write the same three measurements with different start times and delivery delays. The check compares gravity, linear acceleration and angular velocity at the exact measurement times. It checks the file formats and unit conversion. Physical alignment and clock accuracy still require a test with two phones.

The test compiles the core and a synthetic recording harness into a temporary directory. It checks timing, clock changes, invalid frames, completion failures and periodic writes. Python creates a test ZIP and validates all four streams with both replay orders. A second harness simulates delayed writes, an absent source, sensor failures, interruption, stop races, queue saturation, late callbacks and the two-hour boundary. The export checks compare results across clock changes, exercise cancellation, process multiple buffers and match the relative ZIP to Python replay. Only generated test values enter CI. The macOS job checks the manifest and compiles the recording layer against the iOS Simulator SDK without signing. It also runs the following checks.

- The Mac host check starts with a new temporary build directory every time. It uses only the modules and objects built there and removes the directory on exit. It handles both per-file objects with a shared `Modules` directory and single objects next to their modules. Missing products fail the check before linking.
- On a Mac, run `bash ios/Tests/Phone/check_host.sh` to exercise start and stop races, foreground changes, stale delivery, history, ZIP cancellation, cleanup and retry. Pass an existing output directory to render the shared SwiftUI panels on macOS.
- Run the SkiMotion scheme tests in Xcode for iPhone Simulator UI automation. On an ephemeral CI runner, `ios/Tests/Phone/check_simulator.sh` waits for the selected iPhone simulator to boot, runs the tests on that device and checks the app bundle. The sensor check waits for each of its two buttons to become enabled and hittable before tapping it once. Only generated fixture data is used for recording tests. Verify live sensors and system sharing separately on a device.
