# Session quality

Use the full option names shown in `--help`. Each tool rejects abbreviated options and omits the supplied arguments from parsing errors. For example, background logs should never request `--samples`, which deliberately prints individual measurements. This does not clear shell history or hide arguments from the operating system.

Run with Python 3.9+ and the standard library. Keep actual recordings outside the repository. The CLI reads ZIP members as streams without extracting them and makes no network requests.

```sh
python3 -B analysis/session_quality.py /path/to/session.zip
python3 -B analysis/session_quality.py /path/to/session.zip --json --min-screen-off-seconds 1800
python3 -B analysis/session_quality.py /path/to/session.zip --segments
python3 -B -m unittest discover -s analysis -v
```

The input is the Android [schema-1 export](../app/README.md). A report contains fixed stream names, counts and relative metrics. It omits the device's absolute timestamps, session ID, paths and native values. Only synthetic fixtures belong in CI.

- Check the distribution of [Android accuracy flags](https://developer.android.com/reference/android/hardware/SensorEvent#accuracy) alongside timing. The optional `accuracy_counts` field counts rows in each stream, recording segment and screen-off interval. Each count uses the same rows as the corresponding sample count. A row during a pause can appear in the whole stream even when it cannot be assigned to a recording segment. Use `--segments` for the text breakdown by recording segment.
- The [status codes](https://developer.android.com/reference/android/hardware/SensorManager#SENSOR_STATUS_UNRELIABLE) are −1 (`no_contact`), 0 (`unreliable`), 1 (`low`), 2 (`medium`) and 3 (`high`). An empty cell counts as `blank`, any other unrecognized value as `unknown`. Zero counts are omitted. A missing column or an empty group supplies no counts. The flags describe what the sensor reported for individual measurements. They cannot tell you how long a condition lasted or the size of a measurement error.
- The quality report also accepts the four [additional Android channels](../app/README.md#additional-sensors), separately from their calibrated counterparts. Their samples contribute to timing checks even if no default channel is selected.
- If the optional `requested_streams` list is present, the names must match the capability entries. The JSON report separates unselected sensors from failed or unsupported ones. An absent list leaves `unselected` null. An invalid or conflicting list also reports `selection_mismatch` and leaves screen coverage unknown.
- Frequency uses the total number of adjacent measurement pairs within continuous recording intervals divided by their combined duration. Without pauses this uses the first and last measurement times. A repeated or reversed measurement timestamp invalidates that rate. A measurement or receipt outside the inclusive session bounds adds `outside_session` and suppresses the stream rate. For a declared duration the CLI verifies any saved Boolean `outside_session` against all rows. A mismatch or malformed flag adds `summary_mismatch`. If a measurement timestamp repeats or reverses within a screen-off interval, that interval reports null for rate, longest gap and coverage. Other intervals retain their own metrics. The requested frequency is a target.
- Each stream's `outside_times.rows` counts rows with a measurement or receipt outside the whole recording, once per row. In `before_start` and `after_end`, read `measurement` and `receipt` separately. Each has a `count` and the largest distance beyond the boundary in `max_ns` (null for zero occurrences). Timestamps exactly at either boundary are in range. Without a declared duration, `after_end` is null and only times before start contribute to the row count.
- A measurement gap exceeds 250 ms. A delayed batch may arrive after a long wait even when measurement intervals are regular. Receipt delay is reported separately. Negative delays and shifts of more than one second in the UTC-to-monotonic mapping are warnings. A rate with early receipts is a reference only. Neither clock is rewritten.
- When present, screen transitions delimit half-open intervals in session-relative nanoseconds. A `screen_unknown` event cuts off the current interval and marks the overall evidence unknown. After recovery a new observed off interval can begin. A final open interval ends at the recorded session end only after a normal stop or time limit. Every active stream must have at least one sample in every interval, and the gaps at both edges and inside each interval must be at most 250 ms. A 5 Hz stream can meet this criterion. Check the actual Hz and each stream's availability separately.
- `within_gap_limit` describes this check only. `insufficient_coverage` indicates an empty interval or a long gap. `unknown` includes legacy archives without transitions, unclean exits, contradictory counts and clock anomalies. Interval measurements remain available when possible. The optional minimum requires one continuous off interval of the requested length, never a sum.
- Exit 0 means no blocking issues were detected by the session checks. Legacy files can return 0 with unknown screen state unless the minimum is requested. Exit 1 means review the reported anomalies or insufficient evidence. Exit 2 means unreadable or unsupported input. The optional rotation counts do not change these codes. None of these results validates the physical device, operating system or skiing performance.

Original archives stay local. An incomplete export may contain a partial final row. Only stored and DEFLATE-compressed members are supported. CSV records must fit on one physical line of at most 8192 bytes with at most 32 fields. Truncated CSVs that cannot be parsed are rejected. The report trusts the device's declaration of which sensors were active. Battery, thermal behavior and sensor accuracy need separate field checks.

## Try the synthetic recordings

Run this example from the project root in Bash or Zsh. [example_motion.py](example_motion.py) reads no recordings. It writes one 12-second motion in two formats, with a separate set of completed [review worksheets](#prepare-an-independent-review) tied to each ZIP. Use a new output directory under an existing parent. If generation stops early, ignore the partial files and start in a fresh directory.

```sh
(
  set -e
  work=$(mktemp -d "${TMPDIR:-/tmp}/ski-motion.XXXXXXXX")
  sample="$work/motion"
  python3 -B analysis/example_motion.py --output "$sample"
  a="$sample/android-example.zip"
  b="$sample/iphone-example.zip"
  python3 -B analysis/verify_backup.py "$a"
  python3 -B analysis/verify_backup.py "$b"
  python3 -B analysis/waveform.py "$a" --stream gyroscope --output "$work/wave"
  python3 -B analysis/compare_motion.py "$a" "$b" --stream gyroscope --aligned-axes \
    --android-at 6 --iphone-at 6 --before 6 --after 6 --tolerance-ms 0 --delay-distribution
  python3 -B analysis/compare_detectors.py "$a" --review "$sample/android-review" \
    --attitude game-rotation-vector --timing zero-crossing --tolerance-ms 150
  python3 -B analysis/compare_runs.py --gravity-rate-only --timing zero-crossing \
    --tolerance-ms 150 --run example "$b" "$sample/iphone-review"
  printf '%s\n' "$work/wave/waveform.svg"
)
```

The final line gives the path to the plot. The JSON reports above it cover four checks.

- **Archive contents.** Both archives should show `crc_checked` and `counts_match`. Each has four streams of 600 samples at 50 Hz. The Android example is a [motion-only ZIP](#android-motion-only-zip). No backup copy was made or checked.
- **Waveform.** In the SVG, Z changes sign every second starting at 0.5 seconds. The example sets angular velocity to 1.2 × cos(πt) rad/s, with t in seconds. The reference directions follow those sign changes, independently of the detectors.
- **Timing.** With identical axes and clocks by construction, `matched` is 600 and `max_absolute_offset_ns` is zero. The median delivery delays in `delay_distribution.upper_ms.p50` are 4 ms on Android and 2 ms on iPhone. Both are simulated.
- **Direction.** Each detector produces 12 candidates. Two fall in the safety window from 5 seconds up to 7 seconds, so only ten are scored. On Android, `reference_overlap.both` is 10 for the two detectors with a 150 ms tolerance. The iPhone example leaves attitude direction unknown and uses only gravity and angular rate. Check `score.by_activity.safety` and `score.detection` under each detector.

The estimated times and confirmation times answer different questions. In this example, both Android detectors place each matched change at the reference time. They need another 320 ms of measurements to confirm the new direction. Compare `score.transition_error` with `score.confirmation_offset` in nanoseconds. Neither includes the time to display a result.

The files represent one motion. Keep the reviews with their own ZIP and do not count the two formats as separate runs. The example does not measure phone performance or skiing ability.

## Check Android rotation values

If a [motion-only export](#android-motion-only-zip) leaves out relative rotation or a [quarter-turn comparison](#compare-android-rotation-vectors-with-an-observed-quarter-turn) rejects the recording, check the **standard Android ZIP**.

```sh
python3 -B analysis/session_quality.py /path/to/session.zip --rotation-quality
python3 -B analysis/session_quality.py /path/to/session.zip --rotation-quality --json
```

Read `rotation_quality.invalid_rows` on each active `rotation-vector`, `game-rotation-vector` and `geomagnetic-rotation-vector` stream. Check this number even after a successful transfer or exit 0. Zero rejected values does not guarantee that the timeline, sensor accuracy or orientation is suitable for comparison.

- Each rejected row contributes one entry to `reasons`. Replay requires three to five components (`component_count`), all finite (`non_finite`) and within ±10¹² (`out_of_range`). The resulting quaternion cannot have zero length (`zero_quaternion`) or differ in length from one by more than 0.001 (`non_unit`). Three zeros imply an omitted scalar of one. A fourth zero instead makes the quaternion unusable. The optional fifth component does not enter the length.
- `first_at_start` and `first_after_resume` count rejected values on the first observed row of the initial interval and each resumed interval. `later` counts all other rejected rows. The first observed row can arrive well after a start or resume.
- With no reliable interval plan, a conflicting summary, broken sequence or inconsistent timestamps, the affected stream's rejected rows are `unassigned`. No rows are skipped, repaired or substituted for replay. A bad value outside a chosen comparison window can still prevent comparison.

## Check a transfer and a second copy

Keep the phone's original and work with private files on the computer. This command reads the ZIP without extracting, modifying or deleting anything. Supply `--copy` to compare a second file. Use `--progress` for periodic counts on stderr. The JSON on stdout contains fixed labels and totals. Keep it private as well.

```sh
python3 -B analysis/verify_backup.py session.zip --copy /path/to/backup/session.zip --progress
```

Read each result independently.

- `archive` reports `crc_checked` after every member has been read to its declared length and the ZIP reader has checked its CRC. A truncated, unreadable or unsupported archive cannot pass this step.
- `recording` reports `counts_match` for a completed export with consistent motion counts. A full Android export uses the quality reader to check all active streams, sequence numbers, the end marker and per-stream summaries. Missing current metadata or extra files need review. An interrupted Android capture stays marked as interrupted, even if a byte-for-byte copy is available. Preserve that file for recovery. Optional GPS files are counted separately. Device status, anchors, annotations and GPS payloads receive file checks only.
- The [Android motion-only ZIP](#android-motion-only-zip) checks every included motion channel, its independent count, the pause timeline and the requested rates. A successful check covers the contents of this projection. Keep the full original separately.
- For the [separate accelerometer export](#separate-iphone-accelerometer-export), the iPhone path checks the single stream against its own total and timestamps.
- The iPhone path checks the seven-file schema 2 export, including the four channels' shared sequence, measured time, receipt time and flags. It does not require a verified direction for the attitude quaternion. Repeated or reversed timestamps appear as quality warnings when all four channels agree. Replay still rejects these timing errors. Counts are for the shared projection. Pre-start omissions appear separately. If the iPhone shared a partial recording after an interruption, overload or error, its projected frames are still checked. It remains marked as interrupted and ineligible for normal replay.
- For standard and interval-inclusive iPhone exports (schemas 2 and 8), `recording.frame_timing` counts each synchronized frame once. Read `measured_hz` over the first-to-last measurement span alongside `start_gap_ns` and `end_gap_ns` for missing coverage at the edges. `gaps` counts adjacent measurement intervals strictly above 250 ms. One frame has no rate or maximum interval. Duplicate or reversed measurement times make rate, edge gaps, maximum interval and gap count unavailable (`null`).
- `frame_timing.receipt_delay` uses receipt time minus measured time per frame. `maximum_ns` excludes negative values and is `null` when all receipts are early. `above_reference` counts delays strictly above 250 ms, `early` counts negative values, and `frame_timing.receipt_reversals` counts backward receipt steps. These diagnostics can reveal slow delivery at a steady measurement rate. The delay reference does not change warnings or exit codes.
- `copy` distinguishes a byte-for-byte match, a difference, a second name for the same file, no request and an unverified comparison. For two distinct files the filesystem field compares operating system device IDs. Neither this field nor a match establishes physical independence, authenticity or recovery of everything on the phone. Compare the same ZIP, since a new export can encode the same recording differently.

Exit 0 means the archive and motion counts passed and the optional copy, if requested, is a distinct matching file. Check `quality_warnings` even on exit 0. Measurements can contain gaps or timing warnings after a perfect transfer. Exit 1 means a recovered prefix, interruption, count or file inventory concern, same file or different copy. Exit 2 means verification could not finish or an input was invalid or unsupported. Ctrl+C cancels the check without a success report. Retain the originals if any check is inconclusive.

Limits are 2 GiB per recording ZIP, 4 GiB expanded, 64 stored or DEFLATE members with a 64 KiB directory, 16 million motion rows and a 900-second processing budget checked between batches. Use a single-volume mobile export without ZIP64. The existing quality and replay input limits also apply.

## Check several ZIP pairs

Run the [batch example](../README.md#preserve-and-check-a-recording) on 1 to 32 explicit pairs of private files. The paths can have different names. The command reads each pair in order and continues after individual failures. It does not search directories, restore files or confirm that you selected every export you need.

In the `verify-transfers-v1` JSON, `results` follows the order of the `--pair` arguments. Use the pair numbers to find the files in your command. Each result includes its own `code`. The process exits with the highest code in the batch.

| Code | Count | Meaning |
| --- | --- | --- |
| 0 | `verified` | The archive, recording counts and separate copy passed the single check. |
| 1 | `review` | Review a difference, a shared file, an interruption, a recovered prefix or another recording concern. |
| 2 | `unverified` | The check could not finish, the input was invalid or a file changed. |

The `archive`, `recording` and `copy` fields use the [single check](#check-a-transfer-and-a-second-copy) status labels. Where available, `quality_warnings` counts warning types. Run the single check for details. Neither a match nor `filesystem` establishes independent physical storage.

When a file occurs again in another pair, `reused_from` lists its first pair number for each reused file. The later pair cannot increase `verified`, even if the two files match. Keep all files unchanged until the command finishes. Changes detected between the initial and final file checks give `file_changed_or_unavailable`. These checks cannot guarantee a consistent snapshot of files being edited concurrently.

The per-recording limits still apply. The batch also has a 1,800-second processing budget, checked between batches of data. A check that hits a limit reports `limit_reached`. Pairs left after the batch deadline report `not_checked`. Use `--progress` for counts on stderr. Ctrl+C cancels the run without a complete report.

## Check a recovered iPhone prefix

Use `python3 -B analysis/verify_backup.py SkiMotion-Recovery-example.zip --copy /path/to/copy.zip` with a [recovery ZIP](../ios/README.md#recover-a-recording-without-an-end-marker). The transfer check validates the exact six members, their data and the common four-channel timeline. The status `recovered_prefix` always returns exit 1, even for a matching copy. Check the `copy` field separately. Exit 2 means the file could not be verified. A successful transfer cannot establish how much data was lost.

Schema 7 carries `metadata.json`, `recovery.json` and four relative CSVs. The `last_observed_ns` field is the maximum of measured and received times among the retained frames. `timing_warnings` counts retained frames with a timing flag. `excluded_before_start` counts the leading frames with a negative time. The ZIP has no end marker. Ordinary replay and turn evaluation require other formats.

| Boundary | Where projection stopped |
| --- | --- |
| `available_end` | All four files reached a row boundary together. The original duration is unknown. |
| `unequal_lengths` | At least one file ran out of rows before another. |
| `partial_row` | A file ended inside a row. |
| `inconsistent_row` | A row failed validation or the channels disagreed. |

Keep the private original and a separate copy. The motion values remain sensitive.

## Inspect an interrupted Android recording

Keep the original ZIP and a second copy. Use the [transfer check](#check-a-transfer-and-a-second-copy) first. For a standard Android export whose recording status is `interrupted`, inspect a copy on your computer.

```sh
python3 -B analysis/recover_motion.py interrupted.zip --progress
```

The default command only reads the file. It checks the archive directory, member sizes and CRCs, including optional files. It accepts a schema 1 recording with a recognized interruption reason, including the app's `unclean` marker. Every declared active sensor has an independent result. An interruption during a pause needs no fabricated resume or stop event.

- `rows` counts consecutive complete records from sequence 1. The reader checks the Android header, recording and stream IDs, native timestamp against the start and elapsed times, receipt format, accuracy, known flags and numeric components. It stops that sensor at the first bad line. A final line without a newline is excluded even if its visible fields look complete.
- `last_measured_ns` and `last_received_ns` are elapsed times on the last accepted row. They can differ across sensors. Both are null when no rows were read. `timing_warnings` counts rows with a stored warning, negative measurement time, early receipt, non-increasing measurement time, reversed receipt time or a timestamp beyond a known end. Clock anomalies remain in sequence order.
- `boundary` explains where inspection stopped. `end_of_file` means the stored CSV ended on a complete record. The device may still have lost buffered data. `unfinished_line`, `sequence_mismatch`, `invalid_row`, `missing_stream` and other reasons describe the first unavailable or inconsistent row or file.
- The summary contains no raw readings, IDs, absolute timestamps, paths, notes, GPS or device fields. Keep the aggregate results private too. The tool does not infer continuity across pauses, prove synchronization, repair the original or grant replay eligibility.

Exit 1 returns the interrupted report, including when every available line is readable. Exit 2 returns no row totals if the archive is corrupt, unsupported, changed during reading or above the transfer limits. Ctrl+C cancels with exit 130. For normal or time-limit stops, use the ordinary transfer check and replay commands.

### Save one private recovery copy

After reading the report, specify one active motion stream and a **new** destination together. Keep this file private. All twelve motion channels are eligible, including magnetic field, pressure and north-referenced rotations that can reveal information about the surroundings.

```sh
python3 -B analysis/recover_motion.py interrupted.zip --stream gyroscope --output recovered-gyro.zip
```

The recovery ZIP is for offline inspection. It contains exactly two files.

- `interrupted.csv` retains the verified prefix in row order with sequence, measurement and receipt times in elapsed nanoseconds, accuracy, recorded status and space-separated native values. Negative times and timing anomalies remain visible. There is no interpolation, unit conversion, ID, absolute time, location, device information, annotation or second sensor.
- `recovery.json` identifies the `interrupted-android-motion` format, version 1, stream, interruption reason, row count, final elapsed times, warning count and first unreadable boundary. A partial copy is ineligible for normal replay.

On success the command returns **1** with `status=interrupted` and `recovery.status=saved`. The source remains incomplete. Exit 2 indicates that no recovery was confirmed. A missing or empty stream, rejected archive, changed source or write failure cannot replace an existing file. Use a new destination on a local filesystem supporting hard links.

The tool stages the ZIP under a private `.ski-recovery-*` folder beside the destination, flushes it, reads it back and rechecks the source. Creating a hard link at the requested path commits the complete file without replacing any existing entry. Canceling before that step leaves no published copy. After a crash or forced exit, check the destination before retrying. An abandoned staging folder can contain private data. Remove only the temporary folder belonging to a stopped run.

### Check a recovery copy against the original

Keep the interrupted standard ZIP. After moving a private recovery ZIP, compare it with the same stream in the original.

```sh
python3 -B analysis/recover_motion.py interrupted.zip --stream gyroscope --check recovered-gyro.zip
```

This reads both files without creating or replacing a copy. Use one stream and one of `--check` or `--output`. The check regenerates each recoverable row up to the first unreadable boundary. It compares the exact contents of `interrupted.csv` and `recovery.json`, including the reason, final elapsed times and warning count. Recompressing the two unchanged members or changing their order is fine.

Exit **1** with `status=interrupted` and `recovery.status=prefix_matches` means the recovered portion matches. The copy omits the source ID. Matching contents cannot establish which recording produced it or how many samples were lost. Keep it out of ordinary replay and scoring.

Exit **2** means no match was confirmed. Check the selected stream and files for `recovery_mismatch`. For `cannot_check_recovery`, check for an unreadable, changing or unsupported archive. The same processing limits still apply. Canceling returns **130**.

## Review an Android screen-off trial

Record at a single requested rate with the accelerometer and gyroscope for at least 30 continuous minutes with the screen off. Stop from the notification. Keep the standard ZIP and a second copy private. This read-only check combines the transfer report, screen-off measurements and phone status without scanning the motion CSVs twice.

```sh
python3 -B analysis/screen_check.py android.zip --copy /other/volume/android.zip --progress
python3 -B analysis/screen_check.py android.zip --copy /other/volume/android.zip --json
```

The default text is Japanese. Use `--json` for the `screen-check-v1` report. `--progress` writes counters to stderr. The copy is optional. Missing or unreadable copies need review. The [transfer check](#check-a-transfer-and-a-second-copy) limits apply. Keep aggregates private, since activity patterns can be identifying.

For a notification stop test, check `stop_source` separately from the exit code. The source describes the stop request accepted by the recorder. It does not identify a person or establish why a notification disappeared. Older exports keep their original fields.

| `stop_source` | Meaning |
| --- | --- |
| `notification_action` | The notification's 記録を終了 action reached the recorder. |
| `notification_delete` | The recorder received the notification deletion callback. |
| `app` | The recorder accepted the in-app stop button. |
| `missing` | A manual stop has no recorded source. |
| `not_applicable` | The recording ended for another reason and has no source field. |
| `inconsistent` | A source conflicts with the terminal reason or detail, or a notification route lacks a confirmed screen-off setting. |
| `unrecognized` | The value is outside the three known routes. The report omits its contents. |

Add `--intervals` to see every screen-off interval in order, for example after changing the requested frequency during a pause.

```sh
python3 -B analysis/screen_check.py android.zip --intervals --json
```

Each entry in `screen_off.intervals` covers time from screen off (included) to wake or pause (excluded). Resuming with the screen off begins a new interval. `segment` is 0 at recording start, 1 after the first resume and so on. Several intervals can belong to one segment. `requested_hz` is null for an unknown setting. A broken sequence of settings can also leave the segment unknown.

For each active accelerometer and gyroscope, check the sample count and the largest gap including the two edges. The measured rate needs at least two ordered samples. Missing measurements, failed registration, unverified settings after an invalid change or inconsistent timing can leave metrics unavailable.

Check `accuracy_counts` for the first longest interval under `screen_off.streams`, including gravity when recorded. With `--intervals`, each interval also shows the acceleration and angular velocity counts. The text marks low, unreliable, no-contact, blank or unrecognized readings with 注意. Inspect these even when the timing and copy checks pass. The distribution leaves both checks and their exit codes unchanged. The separate quarter-turn check still requires valid accuracy codes 1 through 3 for Android gravity and angular velocity.

Each observed stream in an interval has its own `receipt_delay`. A measurement taken before wake counts even if it arrived later. One sample can have a known delay and an unknown rate. The summary is null for empty or unreliable intervals. If every receipt precedes measurement, check `early` and expect a null maximum. The interactive state check still covers only the first longest interval. All intervals share one measurement pass. Mixed requests still need review. The extra details leave the checklist and exit status unchanged.

To see how common long waits were, add `--delay-distribution`. It works with or without `--intervals`.

```sh
python3 -B analysis/screen_check.py android.zip --delay-distribution --json
```

Check `screen_off.streams.accelerometer.delay_distribution` and the matching `gyroscope` field. Each covers the first longest screen-off interval, assigned by measurement time. The field is absent without an interval or stream. Read the timing warnings and `excluded_early` before comparing recordings. The calculation omits receipts earlier than measurement and includes every other delay in `samples`, even above 250 ms. With zero eligible samples, `upper_ms` is empty.

`upper_ms.p50`, `p95` and `p99` give the smallest whole milliseconds covering at least 50%, 95% and 99% of those samples. Zero means an exact zero delay at that rank. A null value means the delay at that rank exceeded `limit_ms` (250 ms). For example, a p99 of 5 means at least 99% arrived within 5 ms. These figures describe delivery to the app across the entire interval, including any changes in power mode. They do not measure audio latency or change the checklist.

Add `--early-receipts` to inspect the rows excluded from that delay distribution. Use either option alone or both together.

```sh
python3 -B analysis/screen_check.py android.zip --early-receipts --delay-distribution --json
```

For each accelerometer and gyroscope, `screen_off.streams.<name>.samples` counts all measurements in the first longest active screen-off interval. Pauses split intervals. Include measurements at the start and exclude the end, even when the receipt falls outside the interval.

- `early_receipts.samples` counts rows where receipt precedes measurement. Equal timestamps count only toward the regular delay distribution. `whole_session_early_receipts` covers the full recording.
- `early_receipts.maximum_ns` is the largest positive difference (measurement minus receipt) in nanoseconds. `upper_us.p50`, `p95` and `p99` give upper bounds for those early rows, rounded up to the next multiple of 100 microseconds when necessary. For example, a p95 of 300 means at least 95% of early receipts lead by at most 0.3 ms.
- `above_limit` counts leads over 250,000 microseconds. A null percentile falls in that group. With no early rows, the maximum is null and `upper_us` is empty. Without an interval or stream, the field is absent.

Use these counts to investigate timing warnings. The tool leaves the timestamps and checklist unchanged. A lead does not establish a clock correction or a sensor's accuracy.

With `--intervals`, check `power_save` for each interval with a readable device table, including older tables. It counts observations with battery saver on (`on`), off (`off`) or blank (`unknown`). Three zeros mean no observations in the interval. The counts include the start and exclude the end. A reading during a pause or at wake stays outside the preceding interval. If both modes appear, the sample rate covers the entire interval. The snapshots cannot establish switch times, time spent in each mode or the effect of the setting.

If the device table includes external power, `device.power_connected` counts observations for the entire recording, including pauses and the final snapshot. With `--intervals`, each interval has its own `power_connected` counts. These include the start and exclude the end. An observation at wake or pause belongs outside that interval. A later reading never fills a gap. For example, `connected: 0`, `disconnected: 2`, `unknown: 1` means two observations on battery and one with no usable connection reading. Three zeros mean no snapshots in the interval. A connection alone does not change the checklist. Check for it before comparing battery changes between trials.

- **Recording and copies.** Check the CRC result, file inventory, counts and completion separately. A byte-for-byte match can be another file on the same filesystem. Even different filesystems can share the same drive. Confirm physical separation yourself.
- **Clock changes.** `clock_changes` covers the entire session, including changes first recorded at stop. The initial row sets the baseline. Each subsequent row must match the difference between the change in UTC milliseconds and the elapsed interval truncated to milliseconds, strictly over one second in magnitude. `forward` and `backward` count each direction. `largest_shift_ms` retains the sign of the first largest change by magnitude, or is null for zero changes. Compare `count` with `declared_count` (`counts_match`, `count_mismatch` or `undeclared`). A `missing`, `empty`, `invalid` or `too_large` table has no usable count. The limits are 1 MiB and 10,000 rows including the baseline. The summary neither attributes a cause nor adjusts the elapsed measurements. It leaves the checklist and exit codes unchanged.
- **Coverage.** Pauses split the screen-off period. The summary uses the first longest uninterrupted interval for each active stream's sample count, measured Hz and maximum measurement gap including edges. Check that device snapshots indicate a noninteractive phone in this interval. A conflicting observation or no supporting observation needs review. The existing 250 ms coverage check still applies to all intervals. A 5 Hz stream can satisfy the gap check. The accelerometer and gyroscope also need a measured mean of at least 80% of their requested rate in the longest interval. This is a provisional screening threshold. Compare integer measurement intervals against `sample_span_ns` (last minus first measurement time) before rounding for display. A changed request, unreliable timing or missing primary stream requires review. A pressure sensor may have a much slower cadence. Check other streams individually.
- **Delivery.** For each stream, `receipt_delay` describes samples measured in that first longest interval, including its start and excluding its end. A callback after wake still counts if its measurement was inside. `maximum_ns` is the largest nonnegative difference between receipt and measurement on the elapsed clock. It is null when no such sample exists. `above_reference` counts differences strictly greater than `reference_ns` (250 ms). `early` counts negative differences separately. A missing or null summary means the interval was unavailable. These diagnostics do not change the checklist. Regular sampling can coexist with delayed delivery.
- **Session boundaries.** Each entry in `screen_off.streams` includes `whole_session_outside_times`, the same breakdown as `outside_times` in the quality report. A measurement after the end can have a receipt inside the session. Check both counts before interpreting the warning. This breakdown includes time with the screen on and leaves the original timestamps and checklist unchanged.
- **Time and phone status.** Whole-session early receipts, timing warnings, battery change in percentage points and the highest reported thermal state cover the entire recording. They include time outside the selected interval. Missing battery data, unsupported thermal readings, reported thermal restrictions or incomplete observations need review. Battery use from other apps or charging can affect the result.
- **Exit codes.** 0 means no checklist items are flagged. 1 lists sections needing attention in `needs_review`, including a missing copy, same filesystem or incomplete session. 2 means no reliable summary could be produced. 130 indicates cancellation. Keep the original ZIP in every case.

This checklist cannot tell a simulator from a physical phone or establish field readiness. Use the detailed commands to inspect a warning, evaluate other test conditions or compare separate recording intervals.

## Android device snapshots

```sh
python3 -B analysis/device_report.py session.zip
```

This optional report reads [device status](../app/README.md#device-diagnostics), metadata, end information and pause events. It skips GPS and motion samples. The logger takes snapshots about once per minute and at extra transitions, including during pauses. Counts describe observations. They do not measure time spent in each state.

- Each field has its own valid count, first and last elapsed times and longest gap, including the start and any known end. Blank values are missing. A single instant cannot measure change. Battery changes are percentage points. Available space changes are MiB across the whole volume. Both are last minus first. Charging and other processes can affect them.
- The legacy four-column table has no space or thermal keys. `unsupported` counts reports from a system without thermal status. `none` means no throttling reported. The highest reported level is not a temperature.
- The seven-column table adds `power_connected` to the six-column layout. `true` means external power was connected, `false` means battery only and an empty field counts as `unknown` with a `missing_fields` warning. Repeated observations at the same time count separately and retain the duplicate warning. Tables with four or six columns omit this summary. Their power state is unknown. Update the PC tools before reading seven-column recordings. Older tools can reject the device table.
- A snapshot can miss a brief change. The counts do not establish how long a phone was connected, whether the battery charged or how much energy the app used.
- `paused_observations` counts snapshots from pause up to, but excluding, resume. It is null without a completed recording and consistent pause history. An unclean session can lack a duration, so its trailing gap is unknown.
- Exit 0 includes older ZIPs without this table (`not_included`). Exit 1 calls for review, for example an incomplete session, unavailable pause history, an empty table, missing fields, duplicate times, an interval of at least two minutes between snapshots or at the edges, or no snapshot at the known end. Exit 2 indicates unreadable input, backwards timestamps, invalid fields or exceeded limits. The ZIP limit is 2 GiB with at most 64 entries and a 64 KiB directory. The table limit is 8 MiB or 50,000 rows. Check at most three hours of elapsed time within 30 seconds of processing. Keep all results private.

## Android light and proximity

Use schema 10 to review just the on-change streams. Check the transfer first. Supply a standard Android ZIP only if the export was prepared for matching and you want to check the original recording ID.

```sh
python3 -B analysis/verify_backup.py ambient.zip
python3 -B analysis/ambient_quality.py ambient.zip
python3 -B analysis/ambient_quality.py ambient.zip --standard session.zip
```

- `verify_backup.py` checks the ZIP members, CRCs, row counts and states. A complete transfer can still need review. Check the `review` field and each stream. A partial stream contains only its verified prefix and keeps its partial status after transfer.
- `ambient_quality.py` reports counts, terminal states, timing warnings, stale callbacks, units and the final receipt time in elapsed nanoseconds. The CSVs use the same relative origin as the standard recording. Light is in lx. Proximity is the value reported in cm, sometimes with only two levels. A quiet interval need not be a gap. These readings cannot establish where the phone was carried.
- An optional `pair_tag` is SHA-256 over the ASCII string `ski-ambient-v1\n<export UUID>\n<original UUID>` with two LF separators. Anyone with a candidate ID can check it. With `--standard`, the tool verifies both ZIPs, requires a matching ID and checks that receipts fit the standard recording. `same_recording_id` also works after editing annotations and exporting the standard ZIP again. It proves neither authenticity nor a byte-for-byte match. Without the option the result is `not_checked`.

For `ambient_quality.py`, exit 0 means the selected checks passed. Exit 1 means review a partial stream, an unusual ending, missing readings, stale callbacks or timing warnings. Exit 2 means invalid input, an unavailable or failed match, or a processing limit. No command changes the original or tries to find another recording on disk.

## Optional Android GPS checks

Run this command only for a private Android export you want to inspect. It reads the optional [travel files](../app/README.md) and timing metadata. It does not replay individual GPS values or modify the recording. The default motion and waveform commands do not select GPS.

```sh
python3 -B analysis/travel_quality.py session-gps.zip
```

- `not_included` means neither optional file is in the ZIP. This is expected in a standard export. It does not establish whether the phone acquired GPS. `incomplete_pair` means one file is missing. `no_receipts` means both files were supplied but the travel table has no measurements. Check `terminal` for a normal stop, denied permission, approximate access, disabled or unavailable GPS, or failure.
- The requested interval is one second. A gap here is at least five seconds. The report separates measurement gaps between consecutive readings, receipt gaps including each active interval's edges, and the logger's explicit `silent_events`. Delivery delays and scheduling can make the counts differ. The longest initial wait is taken across subscriptions with a first receipt. Intentional pauses reset both clocks. A stopped subscription does not accumulate more waiting time. A gap cannot give an exact number of missing updates.
- The four field summaries count speed, movement bearing and their accuracy estimates independently. Zero is present. A missing fraction with no rows is `null`. A bearing crossing north never contributes an angle or inferred turn. The report also flags timing, sequence and status inconsistencies. It contains counts and durations, never coordinates or individual measurements. Keep it private.

Exit 0 means no issues reported, including a standard export with neither optional file. Exit 1 calls for reviewing the issues. Exit 2 indicates unreadable or unsupported input, inconsistent events or a processing limit. With both files present, use a completed Android recording of up to three hours. Each travel file is limited to 32 MiB and 100,000 rows. The command allows 60 seconds of processing, a ZIP of up to 2 GiB with at most 64 entries and a 64 KiB directory. It performs no full archive or motion quality check.

## iPhone speed and course

A schema 9 ZIP is a separate export of the optional Core Location observations. It can reveal movement patterns. Keep it private. Its ID is unique to the export. This ZIP cannot establish that another motion ZIP came from the same recording.

```sh
python3 -B analysis/verify_backup.py SkiMotion-Travel-example.zip --copy /Volumes/Backup/SkiMotion-Travel-example.zip
python3 -B analysis/travel_quality.py SkiMotion-Travel-example.zip
```

The first command checks the transfer, including the ZIP CRC, exact members, ID, sequence, elapsed times, independent validity flags and counts. The second reports counts and timing only. It returns 0 for no detected issue, 1 for review and 2 for unreadable or inconsistent input. A matching copy can still need review.

- Monotonic receipt offsets can be equal for a batch. Estimated measurement offsets must increase and be no more than five seconds before receipt. Held rows have empty estimates. The report includes the largest interval between estimates and the recording boundaries. Intervals of 30 seconds or more require review.
- Speeds use m/s and course uses degrees. Both require nonnegative horizontal accuracy in meters. Speed and course each require a valid accuracy in their own unit. Negative values are unavailable. A speed of zero and a course of zero are both valid. Simulated and accessory flags can be unknown.
- The ZIP reports `finished`, `silent`, `limitReached` or `interrupted`. Several causes of an early stop share the `interrupted` status. Inspect the original iPhone history for details. UTC is absent, so the PC cannot independently reconstruct the device's wall-clock checks or verify field accuracy.

## Replay and comparison

Use Python 3.9 or later. Only data from a normal stop or time limit is replayed. For Android, check the archive first with the quality CLI above. Replay checks the selected streams and does not establish archive completeness, valid skiing movements or real phone alignment.

```sh
python3 -B analysis/replay.py /path/to/session.zip --stream gravity --stream gyroscope
python3 -B analysis/replay.py /path/to/session.zip --order received --speed 1 --samples
python3 -B analysis/replay.py /path/to/android.zip --stream game-rotation-vector --compare /path/to/ios.zip --against attitude
```

By default the tool prints a summary at full speed. The optional `--samples` flag writes **private normalized motion data** as JSON lines to stdout, with the summary on stderr. Keep it local. A streaming consumer must discard partial output on exit 2. Never use these rows to overwrite the native recordings.

- `--order measured` is the default. Use `received` to replay batches in receipt order. Equal times across streams use stream name, then sequence. Offsets stay in integer ns relative to session start, including per-stream startup delay. Time reversals and duplicate measurement times stop replay. Missing sequences and intervals over 250 ms are flagged. There is no interpolation.
- Speed 0 runs immediately. Speeds 0.1 through 1000 schedule events from a shared monotonic origin for up to three hours of recorded offsets. Timing depends on the host and the consumer.
- Exit 0 means processing finished without timing or matching warnings. Exit 1 indicates missing sequences, measurement gaps, early receipts, unmatched times, unavailable bias estimates on a requested uncalibrated stream or incompatible attitude start times. Exit 2 indicates invalid input or an unsupported selection. Review `max_difference` independently of the exit code.
- Comparison matches **exact relative measurement times**. It reports unmatched counts and the maximum Euclidean vector distance or shortest angular distance (radians). Different initial attitude times or no overlapping measurements yield a null difference. This is intended for paired synthetic inputs. Two independently started devices require separate synchronization.

### Android pauses

An optional schema-1 `events.csv` records `pause` and `resume` on the original, monotonic session timeline. The elapsed clock keeps running. A pause includes its start and excludes the resume instant. Stopping normally while paused closes the interval at session end without resuming. A file may contain at most 2048 pauses and 1 MiB of events. If present, `pause_count` (integer) and `paused_ns` (decimal string) in `end.json` must agree. The quality report marks inconsistent timelines for review. Replay rejects inconsistent pauses, samples measured or delivered during a pause and deliveries crossing a pause. Incomplete captures cannot prove coverage.

- Screen-off coverage is checked independently in each continuous recording interval. A pause contributes no time. Even when a measurement or its delivery conflicts with a pause, gap checks use only the longest active part of the interval. The conflicting row stays out of the segment counts and invalidates the stream rate. For gaps spanning multiple pauses, the checker indexes complete recording intervals once per timeline and combines two range maxima with the partial edges. Off periods without any active recording provide no evidence. Missing measurements before a pause or after a resume are still checked. Empty recording intervals and missing data before a final open pause are flagged in the quality report.
- `--samples` adds a zero-based `segment` (number of resumes so far) and `interval_ns` (null for the first row unless it follows a resume, in which case timing starts at that resume). Across a pause the latter is the longest **active** part of the interval between two measurements. A gap is counted once per such pair when that maximum exceeds 250 ms. The reported `segment` per stream is the last one observed. Session-relative timestamps, sequences and the original attitude reference are preserved. Segment changes always break the plot, even below 250 ms.
- The chart marks `visible_pauses_ns` as gray bands clipped to the display window. Each pair is the start and end in ns. A narrow band renders at a minimum of one display pixel. The orange dotted markers indicate gaps and missing sequence numbers. A pause alone does not trigger a warning. Use the quality report to check recording boundaries outside the first and last sample.

### Recording intervals and rate changes

Use `--segments` for the text breakdown. JSON always includes `streams.<name>.segments`. Segment 0 is the interval after start. Each resume opens a new segment. An unfinished recording or missing duration supplies no interval estimates. Normally stopped older files without pause events use one interval. A pause at stop never creates another interval.

Each entry contains the segment number, start and end offsets in ns, requested Hz, sample count, measured Hz, wait from recording start or resume to first receipt, and longest measurement gap including both boundaries. Zero or one measurement supplies no measured rate. The state is `observed`, `empty`, `registration_failed` or `inconsistent`. Check the other timing warnings independently. Rows that overlap a pause remain in the overall count and are excluded from segment counts. They trigger a review warning.

If the Android summary includes [timing declarations](../app/README.md#sensor-timing-at-registration), `--segments` also shows the reporting mode, minimum and maximum periods in microseconds, and reserved and maximum FIFO event counts. These values describe the sensor at the start of the recording. FIFO capacity cannot tell you the actual batch size or delivery delay. JSON keeps the five fields in `streams.<name>.initial_sensor`. Unavailable values and nonpositive periods appear as null. Older summaries omit the comparison.

Each observed segment compares its requested Hz with those initial limits, including after a resume. For a continuous sensor, `target_vs_initial_sensor` is `above_max_hz` when the requested period is shorter than the minimum and `below_min_hz` when it is longer than the maximum. A single bound can rule out a target. `within_range` requires both bounds and includes equality. All other cases, including contradictory periods, a failed registration or a noncontinuous sensor, give `unknown`.

For example, a minimum period of 25,000 µs implies a reported maximum of 40 Hz. A 50 Hz request exceeds that limit even if the archive contains 50 samples per second. The comparison does not change the measured result, quality warnings or exit code. A later registration might use a different sensor.

For `accelerometer` and `gyroscope`, look for `maximum_range` and `resolution` in the same object. Each is optional. The [native units](https://developer.android.com/reference/android/hardware/SensorEvent) are m/s² and rad/s respectively. With a reported maximum, `--segments` also shows the absolute peaks for X, Y and Z (`max_abs_by_axis`) and the number of rows where at least one absolute component equals or exceeds that maximum (`at_or_above_range`). Two axes reaching the limit in one sample count once. A vector with components (8, 8, 0) contributes zero at a limit of 10.

The comparison covers only segment 0. It requires an observed initial segment with three finite values per measurement and no pause conflicts. A missing comparison means the result is unknown. The count describes values stored in the file. It cannot prove or rule out clipping, establish measurement accuracy or distinguish a physical event from a sensor error. The command leaves the samples and quality checks unchanged.

The top-level `requested_hz` is the initial target. Immediately after a `resume`, the writer can record the following events at the same session-relative ns.

- `rate_25hz`, `rate_50hz` or `rate_100hz` changes the request for that and subsequent intervals. An unchanged target needs no event. The reader checks `rate_changes` and `final_requested_hz` in `end.json` when present.
- `resume_failed_<stream>` marks one originally active stream unavailable for that interval. A later resume retries it. The reader checks `resume_failures` in the per-stream summary if present.

Invalid or repeated settings, or a change count mismatch, prevent the reader from assigning a recording plan. A failed registration for a channel that still has measurements marks its interval inconsistent. Review the original ZIP locally if any warnings appear.

### Android motion-only ZIP

Schema 4 carries relative Android measurements. Keep the full schema 1 export separately for device diagnostics, timestamps, labels and recovery. Movement patterns can still be recognizable. Use a trusted destination. The reader cannot establish who created a ZIP or prove that its ID was regenerated.

Android checks the relative rotation samples before offering a destination. If a quaternion fails the length check, the user can confirm an export without the entire `game-rotation-vector` channel when other motion channels remain. Neither the reason for omission nor the excluded count travels in the ZIP. Use the standard backup to investigate missing channels.

```sh
python3 -B analysis/verify_backup.py motion.zip
python3 -B analysis/replay.py motion.zip --order received
python3 -B analysis/waveform.py motion.zip --stream gyroscope --output local-gyro
```

- The reader accepts a nonempty subset of `accelerometer`, `gyroscope`, `gravity`, `linear-acceleration` and `game-rotation-vector`. Each has its own times and sample count. All included channels are selected by default. For large recordings use `--stream` to stay within the waveform limits. A selected replay or plot reads only the requested channels. Run the transfer check for all channels. The short [Android and iPhone comparison](#compare-a-short-android-and-iphone-recording) accepts matching channels.
- `metadata.json` has schema 4, source `Android SensorEvent`, clock `sessionElapsed`, start_ns `"0"`, a new lowercase UUIDv4 `session_id` for this export and the initial `requested_hz` (25, 50 or 100). `sensor-capabilities.json` maps only the included names to `active`. Each CSV has the eight columns `session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,accuracy,status,values_native`. Sequences start at one. Timestamps are integer nanoseconds from the common start. Android units stay unchanged. Game rotation accepts three to five native components. Repeated or reversed measurements and decreasing receipt times are rejected. Early receipts remain visible.
- `events.csv` has the two columns `session_elapsed_ns,event` and only pause, resume, rate changes and failed re-registration of included channels. The reader rejects samples crossing a pause or in a segment where that channel failed. All included channels can be unavailable in one segment if another sensor outside this projection kept recording. `end.json` records a clean `reason`, `elapsed_ns`, `samples`, `stream_counts`, `pause_count`, `paused_ns`, `rate_changes` and `final_requested_hz`. A pause may end with the recording. The limit is three hours and 16 million samples.
- No additional files, comments, extra ZIP fields or device timestamps belong in this format. Both the local header of each member and the central directory must use a fixed 2000-01-01 12:00:00 with no extra fields. The Android writer uses a single-volume, contiguous ZIP32 archive. Sizes and CRCs must match the central directory in each local header or, for a streaming writer, be zero in that header and match in the immediately following signed data descriptor. Uncompressed entries must use equal sizes. Each compressed entry read must contain one complete DEFLATE stream of the stated size. The reader checks the layout emitted by Android and by the Python test writer. Repacking can make the file unreadable. The format omits GPS, pressure, magnetic field, north-referenced rotation, uncalibrated channels, device state, placement, labels and local notes and markers. Absolute clock and screen-off checks require the full ZIP.

### Relative iOS exports

The [Swift exporter](../ios/README.md#export-on-explicit-request) uses schema 2, a `sessionElapsed` clock and `start_ns` set to `"0"`. Measurements and receipts are relative integer ns. Native uptime and UTC columns are absent. A new session ID joins rows in this ZIP only. The end marker declares the emitted frames and samples, the number excluded before capture, and timing warnings in the source.

Replay requires exactly the four motion CSVs, metadata, sensor capabilities and end marker. It checks the selected channels for matching frame counts, sequence and time. Unselected rows are not independently verified. For uncalibrated device data, run the following command.

```sh
python3 -B analysis/replay.py recording.zip --stream gravity --stream linear-acceleration --stream rotation-rate
```

### iPhone motion with self-reported intervals

Schema 8 packages the four synchronized motion channels with `reported-intervals.json` using one fresh recording ID. Check the ZIP with `verify_backup.py` before using the [review tools](#prepare-an-independent-review). A matching report includes `reported_intervals` in the recording summary. The verifier checks identity, duration, count, exact bounds and order. It cannot confirm whether an activity really happened. A file from another share of the same duration is not interchangeable.

Only the current labels and confidence levels are included, sorted by start and end times, kind and confidence. The limits are 512 labels and three hours of elapsed time. Overlaps are allowed. Measurement times and units follow the normal iPhone four-channel export. All existing attitude checks still apply.

### Separate iPhone accelerometer export

The [separate accelerometer ZIP](../ios/README.md#separate-iphone-accelerometer-export) uses schema 3 and the same seven relative CSV columns as schema 2. It contains a single `accelerometer.csv` with its own sequence and timing plus metadata, sensor capabilities and the end marker. The values are in g **including gravity**. The reader requires a clean main stop, `stream_status` of `finished`, and at most two million samples including exclusions. This file alone cannot verify the main recording. Export IDs are independent. Keep each related pair together privately.

```sh
python3 -B analysis/verify_backup.py acceleration.zip
python3 -B analysis/replay.py acceleration.zip --stream accelerometer
python3 -B analysis/waveform.py acceleration.zip --output local-acceleration
```

The waveform defaults to this one stream for schema 3. Replay applies the coordinate convention below. You can also use `--stream accelerometer` with the [short comparison tool](#compare-a-short-android-and-iphone-recording) to compare against Android's accelerometer. Confirm the mounting and sign convention with a controlled physical motion before interpreting any differences.

### Independent iPhone gyroscope or magnetic field

The [Swift library](../ios/README.md#independent-gyroscope-and-magnetometer-exports) writes schema 5 for one independent channel. The reader and writer have been tested with synthetic data. Like schema 3, the ZIP has a fresh lowercase UUIDv4, a relative start of `"0"`, a requested rate of 25, 50 or 100 Hz, three JSON files and one CSV containing the seven relative columns. The stream, file name, capability and native unit must agree. ZIP members use the fixed date 2000-01-01 12:00 and carry no comments or extra fields. A new identifier cannot prove where a file came from or that its sender removed every identifier. Treat the entire file as private.

- `gyroscope` uses the [gyroscope's angular velocity](https://developer.apple.com/documentation/coremotion/getting-raw-gyroscope-events) in rad/s. Keep it separate from the processed `rotation-rate` in schema 2.
- `magnetometer` uses the [raw magnetic field](https://developer.apple.com/documentation/coremotion/cmmagnetometerdata/magneticfield) in [microteslas](https://developer.apple.com/documentation/coremotion/cmmagneticfield), encoded as `uT`. It can reflect nearby objects and the device itself. Keep these files and derived plots on trusted storage.

The end marker must have a clean reason, a finished channel, a duration within three hours, and matching positive frame and row totals. Up to two million source samples include those excluded before the start. Timing warnings count each flagged source row once, including each exclusion. A flag may refer to an excluded predecessor. Replay and waveforms report retained rows with native flags as `native_warning_rows` when present. A flagged row inside the comparison window raises `iphone_timing`, even if its exported neighbors look regular. The CSV must fit within 512 MiB before expansion. Verify the transfer before replay. Both replay and plotting select this single channel by default.

```sh
python3 -B analysis/verify_backup.py gyroscope.zip
python3 -B analysis/replay.py gyroscope.zip
python3 -B analysis/waveform.py magnetic.zip --output private-magnetic-plot
```

### Paired iPhone altitude and pressure

The [Swift exporter](../ios/README.md#relative-altitude-and-pressure-export) uses schema 6 for one `altimeter.csv` and the three JSON files. Each row holds **one** measurement and receipt time with two values in order. Both values stay together when ordering by receipt. The reference belongs to the first event, even when the visible window starts later.

```sh
python3 -B analysis/verify_backup.py altimeter.zip
python3 -B analysis/replay.py altimeter.zip --order received --samples
python3 -B analysis/waveform.py altimeter.zip --output private-height-plot
```

- In the ZIP, `units` is `["m", "kPa"]`. Replay converts kPa to hPa by multiplying by 10 and returns `unit` as `["m", "hPa"]`. The graph shows `relative-altitude` and `pressure` on separate scales and reports the reference elapsed time in ns. The two panels count the same events. There is no combined distance metric for comparing these units.
- Metadata uses `reference` set to `first_event`, `reference_elapsed_ns` equal to the first measurement time as a decimal string, and no `requested_hz`. Relative altitude can start at a nonzero value. Weather, airflow and motion can affect readings. Use this as a relative observation only. Keep the ZIP and plots private because pressure may reveal the surrounding environment.
- As in schema 5, verify the four files, fresh ID format, clean end, finished input, sequences, counts, timing flags and duration. Schema 6 allows no exclusions and requires positive pressure. The provisional gap threshold is **over ten seconds**. A gap breaks both traces. A transfer check can report timing warnings even when replay rejects a reversed or duplicated time. Actual timing and floor changes still require a phone test.

### Coordinate contract

Schema 1 uses the original CSV columns. Relative iPhone exports omit device uptime and absolute times. Native values stay in the source ZIP. Axes follow the physical device, with positive Z out of the screen. No body alignment, slope transformation or compass alignment is assumed.

| Channel | Android SensorEvent | iOS Core Motion fixture | Common value |
| --- | --- | --- | --- |
| accelerometer, gravity, linear-acceleration | m/s² | g | m/s² with positive Z for face-up stationary gravity. Multiply fixture values by −9.80665 |
| gyroscope | rad/s | rad/s | Raw gyro in rad/s |
| magnetometer | µT | µT | Magnetic field in µT, sensor calibration may differ |
| rotation-rate | unavailable | rad/s | Processed rate, kept separate |
| rotation-vector, game-rotation-vector, attitude | Native rotation vector, optional scalar and heading accuracy | Explicitly directed xyzw attitude | Relative xyzw rotation from the first sample of this stream |

The iOS device capture layer sets `attitude_direction` to `unknown` pending physical validation. Asking for attitude in this case stops replay. To inspect the three other processed channels, pass `--stream gravity --stream rotation-rate --stream linear-acceleration`. An explicitly directed synthetic fixture can replay all four.

For relative attitude, express each normalized rotation as device to reference and compute `inverse(q_initial) × q_current`. Pick the equivalent sign nearest to the previous result. Keep Android magnetic and relative streams separate. Android replay skips pressure and magnetic field streams by default.

The **synthetic iOS contract** uses source `iOS Core Motion`, clock `systemUptime` and native timestamps converted to integer ns. Attitude requires `attitude_frame=xArbitraryZVertical` and `attitude_direction=device_to_reference` or `reference_to_device`. Synthetic checks cover the declared conversion conventions. Confirm direction, acceleration signs and timing on actual devices before relying on cross-platform results.

The conversion fixtures use the [Android motion sensor conventions](https://developer.android.com/develop/sensors-and-location/sensors/sensors_motion), [Apple acceleration example](https://developer.apple.com/tutorials/sample-apps/bubblelevel) and [Apple attitude reference frames](https://developer.apple.com/documentation/coremotion/cmattitudereferenceframe).

### Inspect a stationary interval

Use a recording made with the phone resting on a stable surface in a known orientation. Pick the interval yourself, leaving out handling at either end. Run once per ZIP. For example, to measure from two through seven elapsed seconds, run

```sh
python3 -B analysis/check_stationary.py android.zip --window 2 7
python3 -B analysis/check_stationary.py iphone.zip --window 2 7
```

- Use a completed Android standard or motion-only ZIP (schema 1 or 4) or iPhone standard or interval ZIP (schema 2 or 8). Each needs gravity and angular velocity. The two channels are measured independently. The tool uses the same file checks, closed windows up to 30 seconds and input limits as the [quarter-turn check](#check-a-known-quarter-turn). It checks the selected streams through the end and includes only measurements in the window.
- `summary` gives the mean gravity vector in device axes and the magnitude of that mean in m/s². Expect positive Z for a phone resting face up. Gravity deviation is the root mean square distance from the mean vector. Angular speed is the length of each three-axis rate vector in rad/s. The report gives its RMS and maximum. Each sample counts once, regardless of time spacing. There is no interpolation or calibration.
- `coverage` shows sample counts, edge gaps and the longest interval in ns per stream. Fewer than two measurements, an edge gap or interval over 100 ms, missing sequence numbers between included samples, an early receipt or a delay over 250 ms suppress the summary. A pause, sensor accuracy warning or row status warning in the selected window also suppresses it. Recording-wide iPhone timing notices appear separately in `recording_issues` and can coexist with a usable summary.
- Exit 0 means a summary is available without detected timing or quality issues. It does **not** establish that the phone was stationary. A steady rotation about the vertical can leave gravity unchanged. Check the angular speed and use a known turn to investigate signs and axes. Exit 1 means the summary is missing or the recording has a timing notice. Exit 2 means invalid input, file changes or a processing limit. Keep the aggregate output private.

### Check a known quarter turn

Run this short indoor test before comparing two devices. Place the phone securely on a flat surface with the screen facing up. Mark two perpendicular directions. Start recording, wait two seconds, then slowly turn the phone through 90° in one direction in about two seconds. Keep the same tilt. Hold still for another two seconds and stop. Repeat in the opposite direction in a separate recording. Describe direction **as seen from above**.

Use a completed Android standard ZIP or motion-only ZIP with gravity and gyroscope. On iPhone use the normal four-channel ZIP. Run the transfer check first. The command reads only the selected measurements, timing and related metadata.

```sh
python3 -B analysis/check_quarter_turn.py first.zip --direction clockwise
python3 -B analysis/check_quarter_turn.py second.zip --direction counterclockwise
```

- `vertical-quarter-v1` projects the [Android gyroscope](https://developer.android.com/reference/android/hardware/SensorEvent) or [iPhone processed rotation rate](https://developer.apple.com/documentation/coremotion/cmdevicemotion/rotationrate) onto the up vector from the [coordinate contract](#coordinate-contract). Android uses the latest gravity measurement at or before each rate, at most 50 ms old. iPhone uses the same frame. A leading unpaired stationary rate can be skipped. The calculation uses measured time and trapezoidal integration. Counterclockwise is positive. The iPhone attitude convention is not needed.
- Exit 0 (`consistent`) means the recording fits this one test. Check the signed angle, absolute error, motion opposite the requested direction, integrated magnitude perpendicular to the vertical, maximum change in tilt from the first gravity vector and peak rotation speed in the first and last half second. The provisional limits are 15° of error, 8° of reverse motion, 15° of off-axis motion, 10° of tilt change and 0.12 rad/s at the ends. At least 60° must come from motion in the requested direction between those two half seconds. Both ends of each counted interval must exceed 0.12 rad/s along that axis. This rules out slow drift and isolated spikes. Limits use unrounded values.
- Exit 1 means repeat the test. `review` gives the reasons and measurements. `insufficient` withholds angles for incomplete coverage, pauses, timing or accuracy warnings, unreliable gravity, excessive rates or missing pairs. Use at least three seconds of paired readings with no more than half a second uncovered at either end. Intervals over 100 ms, delivery delays above 250 ms and early delivery need attention.
- Exit 2 means no result could be verified. Use a new, uninterrupted recording. Without a window, the limits are 30 seconds of recording, 24,000 selected samples, 32 MiB compressed, 64 MiB expanded and 30 seconds of processing. The command leaves the ZIP unchanged and prints only aggregates. Keep them private.

The result tests consistency with the direction you supplied. It cannot calibrate the device, verify the physical action, identify the skier's orientation or establish turn-detection accuracy.

For a shared indoor motion, you can request a candidate time in each recording.

```sh
python3 -B analysis/check_quarter_turn.py android.zip --direction clockwise --suggest-anchor
python3 -B analysis/check_quarter_turn.py iphone.zip --direction clockwise --suggest-anchor
```

Only a `consistent` result with one consecutive run of qualifying intervals includes `anchor_candidate`. Its `elapsed_s` is the estimated time in seconds when half the active angle has accumulated. The estimate assumes the vertical rate varies linearly between measurements. `left_ns` and `right_ns` bracket it in elapsed nanoseconds. `interval_ns` is the sample spacing. The decimal places allow lossless input to the comparison command. Actual timing accuracy depends on sampling, threshold crossings and sensor filtering. No candidate is available for a split rotation. The angle check and exit code are unchanged.

Inspect both waveforms and confirm the same physical rotation before passing those seconds as `--android-at` and `--iphone-at`. Choose a window that fits both files. Compare the rate differences as well as the number of matched samples. For example, two ideal 50 Hz recordings starting 300 ms apart can match every timestamp even with the wrong anchors. Their rate changes then appear 15 samples apart. A single anchor cannot measure drift. In a longer trial, repeat an identifiable motion near the end and inspect the timing difference independently without resetting the first offset.

#### Check one part of a longer recording

Use `--window START_S END_S` to isolate one known turn with still time at both ends. Specify closed bounds in elapsed seconds, up to nine decimal places. Choose a window of at most 30 seconds. The candidate, if requested, stays on the original session clock. Do not add the start time again.

```sh
python3 -B analysis/check_quarter_turn.py session.zip --window 0 4 --direction clockwise --suggest-anchor
python3 -B analysis/check_quarter_turn.py session.zip --window 3596 3600 --direction counterclockwise --suggest-anchor
```

Both selected channels are checked through their last row, including their counts and timeline. The calculation does not borrow gravity, rates or stillness from outside the chosen interval. A pause touching the interval blocks a candidate. Reported session-wide timing warnings on iPhone still need review. The result describes only that window. Always check the full ZIP separately. With `--window`, the limits are 3 hours of recording, 2 GiB compressed, 4 GiB expanded, 4 million rows across the two channels, 24,000 rows inside the window and 240 seconds of processing.

#### Compare Android rotation vectors with an observed quarter turn

For this optional test, record gravity, gyroscope, rotation vector and game rotation vector together. Use the standard Android ZIP (schema 1). Observe one quarter turn from above and repeat in the other direction. Select each turn separately, including still time at both ends.

```sh
python3 -B analysis/check_quarter_turn.py android.zip --window 0 6 --direction clockwise --compare-rotations
```

The [rotation vector](https://developer.android.com/reference/android/hardware/SensorEvent) uses a magnetic reference. The [game rotation vector](https://developer.android.com/develop/sensors-and-location/sensors/sensors_position) can start at another heading and drift. The command uses each sensor's own measurement times. It sums the shortest rotations between consecutive poses in fixed reference axes. The vertical component is positive counterclockwise even when the phone starts tilted. Neither the absolute headings nor the individual poses appear in the output.

First check the usual gravity and gyroscope result. The option leaves that result and any anchor candidate unchanged. Under `android_rotations.streams`, check each sensor's sample count and status.

- `compared` means the signed angle is within 15° of the observed target, cumulative off-axis motion is at most 15° and reverse motion is at most 8°. At least 60° in the requested direction must also occur during the active intervals of the gravity and gyroscope test. The limits use unrounded values.
- `review` shows which limits the sensor exceeded, together with the angles.
- `insufficient` withholds angles for that sensor if coverage, timing or reported accuracy fails the usual checks, a step exceeds 1.2 radians or 8 rad/s, or the sensor moves faster than 0.12 rad/s within either half-second of stillness. A failed gravity and gyroscope check withholds both comparisons.

`during_turn_deg` is the signed vertical rotation during those active intervals. A slow change can add up to 90° across the whole window but fall short during the actual turn (`weak_overlap`). For a step that crosses an interval boundary, the estimate uses the fraction of the step's duration inside the intervals, assuming constant angular speed within that step.

Exit 0 requires both comparisons to pass. Exit 1 means repeat the observation. Exit 2 covers missing streams, invalid input or processing limits. All four streams count toward the row limits and are checked through their last row. This is an aggregate angle check. It cannot establish alignment between samples, identify the cause of a difference or select a sensor for skiing.

#### Compare iPhone attitude with an observed quarter turn

Mark two directions 90° apart on a table. From above, watch the phone move from one mark to the other and record the direction independently. Keep it still before and after the turn. Repeat in the other direction. Use a separate window for each turn in a standard iPhone ZIP (schema 2 or 8).

```sh
python3 -B analysis/check_quarter_turn.py iphone.zip --window 0 4 --direction clockwise --compare-attitude
python3 -B analysis/check_quarter_turn.py iphone.zip --window 6 10 --direction counterclockwise --compare-attitude
```

The optional `attitude` result requires a consistent gravity and rate check. It interprets the [quaternion](https://developer.apple.com/documentation/coremotion/cmquaternion) both ways. Each interpretation expresses the shortest step `q_current × inverse(q_previous)` in fixed reference axes. The sum about +Z is positive for counterclockwise motion. A change of quaternion sign leaves the result unchanged. Compare the signed angle, error from the observed quarter turn, cumulative off-axis motion and reverse motion under both interpretations.

- `compared` means only one angle is within 15° of the target and that interpretation has at most 15° off-axis and 8° reverse motion. The limits use unrounded values.
- `review` means both angles fit (`ambiguous`, possible with the phone upside down) or no interpretation passes (`no_match`).
- `insufficient` withholds the comparison if the reference check fails, a step exceeds 1.2 radians or 8 rad/s, or attitude changes faster than 0.12 rad/s within either half-second of stillness.

With this option, exit 0 requires `compared`. Exit 1 calls for another observation. Exit 2 means input or processing checks failed. All four streams must agree on sequence, times and status through the last row. The 24,000 selected rows and 4 million source rows with a window now count all four channels. The command never chooses a convention or enables replay. Compare several trials with the separate multi-axis check below before drawing conclusions.

### Compare a short Android and iPhone recording

Secure both phones in the same orientation on a rigid support indoors. Identify one common physical event independently in both recordings and read each measurement time in seconds from that session's start. Do not use wall time, delivery time or two unrelated button taps as a common event.

```sh
python3 -B analysis/compare_motion.py android.zip iphone.zip \
  --stream gyroscope --aligned-axes --android-at 4.502 --iphone-at 3.905 \
  --before 2 --after 3 --tolerance-ms 5
```

The anchors set a constant offset. Times accept up to nine decimal places. Pick a nonempty window of at most 60 seconds including both endpoints and an integer tolerance from 0 to 20 ms. Both sessions must have a verified end time for the window, a normal stop or time limit and a complete selected channel. The Android window must avoid pauses. Check the Android ZIP and the [relative iPhone export](#relative-ios-exports) first. This tool validates the selected files through their last row. It does not check unselected streams.

- Use `gyroscope` to compare Android's gyro with the iPhone's processed rotation rate in rad/s. To compare independent gyroscopes, use `--stream gyroscope --iphone-stream gyroscope` with a schema 5 ZIP. For `--stream magnetometer`, use a full Android recording containing that stream and an iPhone magnetic ZIP. Both measurements use µT. The calibration and local magnetic fields at the two devices can differ. Use `gravity` or `linear-acceleration` for the respective channels in m/s² under the [coordinate contract](#coordinate-contract). It never reads attitude. Device filters, placement and distance to the rotation axis can affect the results.
- It matches measured times within tolerance in order, without reuse. First it maximizes the count, then minimizes total absolute time difference. There is no interpolation, automatic alignment, axis adjustment or clock drift correction. The absolute time differences are for matched pairs after subtracting the anchors. The 95th percentile uses the nearest rank.
- Per axis, the mean is signed Android minus iPhone and RMSE is the root mean square of the same differences. Both are null as a group with fewer than two pairs. Check unmatched fractions, time offsets and timing warnings first. Different rates can leave many unmatched measurements. Missing sequence counts refer to the number skipped immediately before each included row. The longest interval includes both window edges. Small differences do not establish measurement accuracy.
- Exit 0 means at least two matches, no unmatched rows and no timing warnings. Exit 1 asks for review, including intervals over 250 ms, skipped sequences, early receipts or insufficient matches. Exit 2 means invalid or unsupported input, a paused window or an exceeded limit. Each ZIP may contain up to 64 entries with a 64 KiB directory in 2 GiB. Scan up to 2 million rows and 512 MiB for each selected stream, keeping up to 20,000 per window with 250,000 candidate pairs, three hours of recording and 120 seconds of processing. Keep these aggregate results private.

#### Compare delivery delays over the same motion

The phones can agree on measurement times even if one app received the data much later. Add `--delay-distribution` to inspect each phone separately. It leaves the anchors, matches, timing checks and exit code unchanged.

```sh
python3 -B analysis/compare_motion.py android.zip iphone.zip \
  --stream gyroscope --aligned-axes --android-at 4.502 --iphone-at 3.905 \
  --before 2 --after 3 --tolerance-ms 5 --delay-distribution
```

Check `android.delay_distribution` and `iphone.delay_distribution`. Each covers every measurement of the selected stream in the short window, including unmatched rows and both endpoints. A receipt after the window still counts if the measurement was in it. With `--check-at`, each side also has an independent `event_span.delay_distribution` between the two events. That span excludes outside rows used to check coverage. The two ranges can overlap, so do not add their counts.

Delay is receipt time minus measurement time on the **same phone**. `excluded_early` counts negative delays. `samples` counts the rest, including `above_reference` delays strictly over 250 ms. `maximum_ns` is the largest eligible delay in nanoseconds. `upper_ms.p50`, `p95` and `p99` are the smallest whole milliseconds covering at least 50%, 95% and 99% of eligible samples. A null bound means that rank exceeds `limit_ms` (250 ms). Without eligible samples, `maximum_ns` is null and `upper_ms` is empty. These values cannot establish the time from a physical movement to a response or sound.

#### Check elapsed time at a second event

If both phones captured the same **later** physical action, add its Android and iPhone times in that order. Keep the first anchors and comparison window unchanged.

```sh
python3 -B analysis/compare_motion.py android.zip iphone.zip \
  --stream gyroscope --aligned-axes --android-at 4.502 --iphone-at 3.905 \
  --before 2 --after 3 --tolerance-ms 5 --check-at 904.502 903.917
```

Each side's `event_span` contains its elapsed duration and observation counts between the events. The example covers 900 s on Android and 900.012 s on iPhone. Its `iphone_minus_android_elapsed_ns` is +12,000,000. This difference does not change the sample matches, offset or timing tolerance. It can include event selection error or movement between the phones. Two events cannot reveal every shift in between. No difference, including zero, establishes clock accuracy or passes a timing threshold.

Use two distinct actions in the same uninterrupted segment. Each endpoint needs a measurement at that instant or adjacent measurements bracketing it with no missing sequence or gap over 250 ms. At least two measurements must fall in the closed span. Unsupported endpoints, reversed order and crossing a pause stop the comparison. Longer gaps, sequence skips, early receipts and native warnings in the span can still produce a report with exit 1. Check the list of issues. The longest interval includes the full intervals bracketing the endpoints. Receipt and native warnings count only measurements inside the closed span. An Android row from a segment where its channel failed to register invalidates the input. The second event can lie outside the short comparison window. Only the short window is matched sample by sample.

### Compare iPhone attitude conventions

```sh
python3 -B analysis/check_attitude.py /path/to/iphone.zip
```

Use a short, foreground, indoor recording. Start with the phone tilted. Turn slowly about one device axis and then a different axis. Pause briefly between motions and repeat in reverse. Keep an independent record of the starting pose, physical axes and directions. Export the schema-2 ZIP and compare it locally. The tool only prints aggregate JSON. It never selects a convention or changes the ZIP. Normal attitude replay still requires a verified direction.

The two entries in `comparisons` interpret the native quaternion as either device to reference or its inverse. Compare the median, 95th percentile and root mean square of two errors. Smaller values mean closer agreement with that channel. A missing statistic is null.

- `gravity_error_deg` measures the angle between reference +Z and the rotated unit vector opposite [gravity](https://developer.apple.com/documentation/coremotion/cmdevicemotion/gravity) in the [vertical-Z frame](https://developer.apple.com/documentation/coremotion/cmattitudereferenceframe/xarbitraryzvertical).
- `moving_rate_error_rad_s` compares the shortest rotation vector of `inverse(q_previous) × q_current` divided by elapsed seconds with the mean of the two endpoint [rotation rates](https://developer.apple.com/documentation/coremotion/cmdevicemotion/rotationrate). This approximation is intended for short, slow steps. Changing the sign of all four quaternion components leaves the result unchanged.

The following filters are experimental. Gravity must be 0.8–1.2 g and speed at most 8 rad/s. Reject steps above 1.2 rad or 8 rad/s. Do not bridge gaps over 250 ms, flagged intervals or early receipts. Count movement at a mean speed of at least 0.25 rad/s. Look for at least 0.6 s of movement, 0.8 rad of accumulated motion, 10° of tilt from either vertical and an axis spread of 0.15. Spread is one minus the squared Frobenius norm of the angle-weighted mean of the unit axis outer products. Turning back and forth on one axis gives zero.

- Exit 0 means the input passed the sampling and motion checks. Inspect both sets of errors. The channels share a Core Motion estimate, so agreement alone cannot establish direction or accuracy.
- Exit 1 flags timing, rejected samples, limited motion, insufficient axis variation or tilt, or numerically indistinguishable RMS errors. Check the recording and repeat the controlled movements.
- Exit 2 indicates unsupported or inconsistent input or a processing limit. All four channels must have matching sequence, timestamps and status. Limits include 512 MiB compressed, 1.5 GiB expanded, five million channel rows, three hours of recorded time and a 180 s processing budget.

### Extra Android streams

Select these channels explicitly with `--stream`. Default replay retains its original selections. An archive containing only extra channels needs at least one explicit selection. Android stores the [native sensor values](../app/README.md#additional-sensors) in the original CSV.

| Stream | `values` | Additional data in `--samples` |
| --- | --- | --- |
| `accelerometer-uncalibrated` | xyz in m/s² | `bias` in m/s² |
| `gyroscope-uncalibrated` | xyz in rad/s | `bias` in rad/s |
| `magnetometer-uncalibrated` | xyz in µT | `bias` in µT |
| `magnetometer` | xyz in µT | None |
| `geomagnetic-rotation-vector` | Relative xyzw rotation from the first sample | `heading_accuracy_rad` when supplied and nonnegative |

For an uncalibrated sample, the first three components are measurements. If all six components are present, the last three are device estimates. With only three components the estimate is null. Other component counts are rejected. Replay never subtracts an estimate. Magnetic field units use `uT` in JSON. A missing heading accuracy is null. The fifth rotation component does not affect the orientation calculation.

`bias_samples` and `heading_accuracy_samples` count available estimates. Comparison of two streams of the same uncalibrated type keeps `max_difference` for measurements and reports `bias_matched_times` and `max_bias_difference` separately. Only times with estimates on both sides contribute to that second distance. With no pairs the distance is null.

```sh
python3 -B analysis/replay.py /path/to/android.zip --stream gyroscope-uncalibrated --samples
python3 -B analysis/waveform.py /path/to/android.zip --stream gyroscope-uncalibrated --stream geomagnetic-rotation-vector --output /path/to/new-gyro-view
```

The chart gives estimates their own three axes and a separate scale. A missing estimate breaks only those lines. Each uncalibrated stream in the waveform report nests its estimate counts and visible extrema under `bias`. The measured axes retain their original counts. Choose a subset of streams for large sessions and observe the archive and processing limits below.

### Android pressure

```sh
python3 -B analysis/replay.py session.zip --stream pressure
python3 -B analysis/waveform.py session.zip --stream pressure --output pressure-view
```

The [Android recording](../app/README.md) stores pressure in hPa. Select `pressure` explicitly. Each sample has one positive finite value. The time and sequence checks are the same as for motion. Compare two pressure streams at matching measurement times for absolute differences in hPa. A pressure-only recording requires an explicit selection.

The plot fits its vertical scale to the visible range in hPa, with a minimum span of 0.01 hPa. Read its upper, middle and lower labels when comparing views. The middle line can move between windows. The extrema in `streams.pressure.window.axes.pressure` are measured values, without the plot padding. The plot shows the measured pressure without inferring altitude or vertical speed.

### Short-term height changes from pressure

```sh
python3 -B analysis/pressure_change.py session.zip
```

Use a completed Android standard ZIP after the transfer check. This optional report reads pressure, timing and recording metadata. No GPS or other motion measurements are needed. Keep the result private. A pattern of changes can reveal details of the surroundings.

- `pressure-change-v1` uses the first complete window in each continuous interval as its reference. Each nonoverlapping window needs at least three samples spanning at least two seconds. Discard a pending window at a break or the end. Restart the reference after five minutes. A long recording can have many independent references.
- Using [Android pressure units](https://developer.android.com/develop/sensors-and-location/sensors/sensors_environment) and the [Android height difference formula](https://developer.android.com/reference/android/hardware/SensorManager#getAltitude(float,%20float)), compute `44330 * ((reference / 1013.25) ** (1 / 5.255) - (current / 1013.25) ** (1 / 5.255))` from the median hPa of the two windows. Positive values indicate a rise. Each interval reports the number of comparisons, the minimum, maximum and last change in meters, and elapsed nanoseconds for the reference and last windows.
- Restart after a pause, a measurement or receipt gap over two seconds, invalid timing, delivery over two seconds late, an accuracy code outside 1–3, or a value outside the experimental 300–1100 hPa range. The logger's 250 ms gap flag alone permits slower pressure sensors. Original samples and quality flags stay unchanged. A missing sequence, invalid pause history or mismatch with the pressure count invalidates this report.
- Exit 0 means at least one comparison. Exit 1 means no active pressure channel or too little continuous data. Exit 2 means no result could be verified. Limits include two million pressure rows, 1,024 samples per window, 4,096 reported intervals and 180 seconds. Run `verify_backup.py` separately for the other members.

The thresholds are provisional. The two decimal places support comparison across implementations. Wind, weather, clothing and the phone itself influence pressure. Check drift on a stationary device and compare a known change of floor before interpreting these estimates. They do not measure absolute elevation or cumulative climb.

## Offline waveforms

Run [waveform.py](waveform.py) with a completed Android or iPhone recording and a new output directory on a private local volume. Use the Python version and test command at the top of this file.

```sh
python3 -B analysis/waveform.py /path/to/session.zip --output /path/to/new-view
python3 -B analysis/waveform.py /path/to/session.zip --output /path/to/first-turn --start 2.5 --seconds 8 --stream gravity --columns 1200
```

Open `waveform.svg` locally. Device axes use an independent symmetric scale on each row. The dashed horizontal line is zero. [Pressure](#android-pressure) and [relative altitude](#paired-iphone-altitude-and-pressure) use fitted scales with solid grid lines. Gaps over 250 ms (ten seconds for the iPhone altimeter) and missing sequences begin new segments marked by vertical dotted lines. Single measurements appear as dots. The horizontal axis is elapsed measurement time. The graph does not interpolate across gaps. Each continuous piece in a display column keeps its first, lowest, highest and last measurement per axis in time order. Use the source samples for signal analysis.

Each panel shows the visible sample count (表示区間) beside its title. The line below (記録全体) covers the full selected stream. The gap count (測定間隔) uses measurement times. Samples measured every 20 ms can still arrive half a second late with zero gaps. For delivery timing, check `min_delay_ns` and `max_delay_ns` in the stream's `summary.json` entry.

The default channels are active gravity, linear acceleration, Android gyroscope and iPhone processed rotation rate. Repeat `--stream` to explicitly select channels supported by [replay](#replay-and-comparison). To display relative orientation, select an Android rotation stream or explicitly directed iOS attitude. Native iPhone attitude stays unavailable until verified. A window includes both endpoints and is clipped at the declared recording end. For a legacy archive without a duration, pass `--seconds`. The full selected streams are read and checked even outside the window.

`summary.json` and stdout carry the same machine-readable report. The `streams` entries include total counts, sequence and timing warnings, largest measurement interval and signed receipt delay bounds in ns. Each `window` reports visible counts, first and last measurement times, breaks and per-axis extrema in the channel unit. A negative delay means an early receipt. The outputs exclude identifiers, device uptime, absolute timestamps, file paths and GPS data. They still contain movement patterns. Keep the entire directory private.

Exit 0 means rendering completed without a detected timing warning. Exit 1 produces both outputs and marks a timing warning, missing bias estimates or a channel empty in the window. Exit 2 indicates invalid input, unavailable streams, no visible measurements, a processing limit or an output error. Existing directories are left untouched. This checks the selected motion channels only. Check Android archive completeness separately with the quality CLI.

The tool accepts ordinary single-volume mobile ZIPs up to 512 MiB, 64 entries and 1.5 GiB of declared expanded data. Before each ZIP open, it checks the [end of central directory record](https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT) in a bounded suffix and limits the directory to 64 KiB. ZIP64 and split archives are unsupported. It processes at most 5 million selected rows with a 180-second processing budget checked periodically, including after rendering. The visible interval lies within the first three hours. The chart keeps 1 to 2048 columns (default 1000) and up to 2048 in-window breaks per stream. It does not extract the ZIP or buffer the entire stream.

#### Inspect a long Android recording

For a standard Android ZIP (schema 1) with a duration, events and per-channel recording counts, opt in to the larger file limits. For example, to inspect the last ten seconds of a two-hour recording, run

```sh
python3 -B analysis/waveform.py /path/to/session.zip --long-android --start 7190 --seconds 10 --stream gyroscope --output /path/to/new-tail
```

This mode allows up to 2 GiB compressed, 4 GiB of declared expanded data and 16 million declared sensor rows, with the usual 1 MiB limit on `events.csv`. The other limits still apply. The five-million-row budget covers **all rows across the selected channels**, including measurements outside the view. Omit `--stream` for the usual three channels or run separate commands for smaller groups. The tool checks the counts against the reported total, reads the selected channels through their last rows and checks for changes to the input file during the scan. It does not verify the contents of unselected channels. Use the [backup check](verify_backup.py) separately. The option is for standard Android recordings only.

## Evaluate turn transitions

### Prepare an independent review

Use one completed Android standard ZIP (schema 1 with a duration), [Android motion-only ZIP](#android-motion-only-zip) (schema 4) or iPhone ZIP (schema 2 or 8) throughout. Work locally in new, private directories. Do this **before** viewing detector predictions. Run the separate recording quality checks first. This step reads the timeline and annotation metadata. It does not inspect individual motion samples for gaps or determine whether they depict a turn.

The default limits are 512 MiB compressed and 1.5 GiB expanded. For a larger standard Android ZIP, see [long Android reviews](#long-android-reviews). You can also start a new review with a motion-only export that fits the default limits and includes `game-rotation-vector`, `gravity` and `gyroscope`. It preserves pauses and rate changes but has no activity hints. Each `source.txt` belongs to one exact file. Never count both exports as separate recordings.

```sh
python3 -B analysis/prepare_review.py session.zip --output review
```

Read `review/timeline.csv` for the elapsed duration and actual recording pauses. Other time starts as `unknown`. The self-reports in `hints.csv` are context only. Android and iPhone use `long_turns`, `medium_turns` and `short_turns` for the reported turn size. Use the current tools for recordings with `medium_turns`. Older tools may reject an unfamiliar activity, even in Android edit history. For standard Android exports, the tool checks the revision history against current labels, omits deletions and flags edits, overlaps and intersections with pauses using 1 for yes. For iPhone schema 8 it checks the current labels and flags overlaps. The `edited` column is blank because the revision history stays on the phone. Schemas 2 and 4 have no hints. A label such as `stopped` describes a reported activity. It cannot establish a recording pause or a confirmed negative. Neither labels nor predictions fill the two worksheets.

Enter only independently reviewed spans in `review/intervals.csv`. Use elapsed seconds from the start, including pauses, with a decimal point and up to nine fractional digits. Keep each reviewed span separate, in chronological order. The start is included and the end is excluded. For `turns`, enter the exact number of independently observed transitions, including a literal 0 if none occurred. Leave the count blank for `stationary`, `walking`, `lift`, `handling` and `safety`. Omit unreviewed time and actual pauses.

```csv
start_s,end_s,kind,turn_count
0,3.5,turns,2
3.5,4,safety,
4,9,walking,
```

In `review/marks.csv`, enter every observed transition within the reviewed `turns` spans. Keep times strictly increasing. Use `unknown` for an observed transition of uncertain direction. If the transition itself is uncertain, leave the affected time unreviewed.

```csv
time_s,direction
1.025,left
2.073,right
```

```sh
python3 -B analysis/prepare_review.py session.zip --review review --output verified
```

Keep `source.txt` with the worksheets. Its randomly salted checksum detects accidental mixing of different ZIPs, even for recordings of the same duration. The tool checks the counts, prevents intervals crossing a pause, fills gaps as `unknown`, and writes integer nanoseconds to `verified/windows.csv` and `verified/reference.csv`. Use those two files with the evaluator below. Exit 0 means the requested files are ready. Exit 1 calls for checking the review, including an empty review. Exit 2 indicates an unsupported recording, inconsistent history, processing limit or file error. Choose a new output directory after an edit. Keep both the worksheets and results private.

#### Long Android reviews

To keep the original activity hints, use the same standard Android ZIP throughout. After the [backup check](#check-a-transfer-and-a-second-copy), opt in on each command. Create the worksheets first.

```sh
python3 -B analysis/prepare_review.py session.zip --long-android --output review
```

Fill in the intervals and marks independently as described above. Then run the commands you need.

```sh
python3 -B analysis/prepare_review.py session.zip --long-android --review review --output verified
python3 -B analysis/turn_candidates.py session.zip --long-android --stream game-rotation-vector --output candidates
python3 -B analysis/compare_detectors.py session.zip --long-android --review review --attitude game-rotation-vector --tolerance-ms 150
```

All three commands use the [long waveform](#inspect-a-long-android-recording) archive limits. The recording must have a duration of up to three hours, an event table and matching counts for all active sensors in the recording summary. Worksheet preparation checks the timeline, activity hints and identity of the entire ZIP. Each detector checks every row of its inputs against the declared counts. The five-million-row limit applies to the attitude stream for one detector and to the combined gravity and gyroscope streams for the other. The usual 180-second budget applies separately to preparation and each detector. A matching worksheet does not establish the quality of any sensor.

### Review rhythm after a recording

Use only the two files from the same independent review. The tool cannot establish who confirmed a mark or whether the files belong together. Keep its JSON private. The following commands compare the natural spacing alone, then a fixed tempo with independently marked beat origins.

```sh
python3 -B analysis/review_rhythm.py verified/windows.csv verified/reference.csv
python3 -B analysis/review_rhythm.py verified/windows.csv verified/reference.csv \
  --bpm 120 --beats 2 --anchors origins.csv
```

Add `--text` to either command for a short Japanese summary of each reviewed window in order. It shows the median spacing and the median and maximum distances from that median. With a target, it separates absolute interval errors from absolute beat offsets. Only windows with a supplied origin can show beat offsets. A single mark can have a beat offset even when there is no interval to measure.

The summary rounds milliseconds to one decimal place. A positive difference smaller than 0.1 ms appears as `0.1 ms未満`. It omits event times and individual errors. Omit `--text` for the full JSON report with signed errors in nanoseconds.

Each `turns` window stands alone, including adjacent windows. Transitions of uncertain direction still count. All other durations appear in `excluded_ns`. Never include a mark in them. No reviewed turns window gives an empty list. A reviewed span with zero marks still appears. A window with fewer than three intervals reports `insufficient_intervals`. Its measured intervals, if any, still contribute descriptive timing.

- Natural timing reports the median interval. With at least three intervals it also reports the median absolute deviation from that median (MAD), the ratio MAD/median and the greatest absolute deviation. The maximum can expose an isolated long interval even when the MAD is zero.
- Supply both BPM (1–400, up to three decimal places) and beats per transition (integer 1–64) to compare each interval to `60 × beats / BPM` seconds. Positive means longer. The example sets a target of one second. You can omit `--anchors` to compare just the intervals.
- To compare phase, provide a CSV containing the elapsed start of each anchored window and an independently known target beat in that same window. Use seconds with up to nine decimal places. Choose a beat intended for a transition, including the correct beat of a multi-beat group. Do not derive it from the first observed transition. For the example above, save the following as `origins.csv`.

```csv
window_start_s,beat_s
0,1
```

The grid extends both ways by the target interval within that window only. Phase is elapsed time minus the nearest grid time. Positive means late. A tie uses the later of two eligible targets. At either edge the closest target inside the window can be more than half a period away. The calculation keeps fractional periods exact until JSON output. Signed errors are in chronological order, one per interval for spacing and one per mark for phase. An unavailable measure is `null`. Without an independent origin, phase stays unknown even at a specified tempo.

For example, switching every two seconds on a one-second grid can give zero phase error and a one-second interval error. A constant 125 ms delay can give zero interval error and a 125 ms phase error. Neither describes skiing ability, speed or live synchronization. Exit 0 returns a report. Exit 2 indicates invalid inputs or a file error.

### Try a rhythm score on a reviewed recording

Use `judge_rhythm.py` after reviewing **all** transitions in each `turns` window. Use the same files as above. Do not pass raw detector predictions as confirmed events. Mark missing or uncertain data as `unknown`, and mark deliberate breaks and safety interruptions. The tool cannot infer these boundaries, verify who supplied the labels or establish whether the two files belong together.

```sh
python3 -B analysis/judge_rhythm.py verified/windows.csv verified/reference.csv --text
python3 -B analysis/judge_rhythm.py verified/windows.csv verified/reference.csv --chart chart.csv --text
```

Without a chart, each window needs at least three intervals. The reference period is their median, calculated independently in each window. Compare each interval with that median. Keeping a steady double period can produce a perfect self score even while missing half the target beats.

For a beat score, supply a CSV like this one for a recording with reviewed turn windows beginning at 0 and 30 seconds. The example requires each window to include its listed beat. Choose each origin independently of the observed transitions.

```csv
window_start_s,beat_s,bpm,beats
0,1,120,2
30,30.5,90,3
```

Each row identifies a distinct window by its exact start. Use elapsed seconds with up to nine decimals, BPM from 1 to 400 with up to three decimals, and 1 to 64 beats per transition. The first row requests a transition every second, the second every two seconds. The grid extends in both directions from the specified beat, inside that window only. The next window starts with a fresh grid and combo. A missing row leaves the window unscored.

- The prototype uses exact rational periods. A target needs its entire ±20% tolerance inside the half-open window. At the edge, the target is `UNKNOWN` even if there is a mark. Match a target to at most one transition and vice versa. Prefer the smallest absolute error, then the earlier transition. Unmatched transitions are counted separately, including marks near incomplete targets. They earn no points or penalties.
- The provisional `rhythm-v1` rules award 100, 80 and 50 points for errors up to 5%, 10% and 20% of the period respectively (`PERFECT`, `GREAT`, `GOOD`). A larger self-interval error or a fully reviewed target with no match is a `MISS` worth zero. Each hit extends a combo. A miss or an unscored target ends the current streak. Neither speed, number of turns nor streak length adds a bonus.
- The score is the mean over scored judgements, truncated to two decimal places. With none it is `null`. A window marked `safety`, `pause`, `stationary`, `walking`, `handling` or `lift` is `SKIP`. Unreviewed windows, insufficient intervals, missing grids and grids with no complete targets are `UNKNOWN`. Neither status costs points. Check `excluded_ns` for whole-window exclusions and `counts.UNKNOWN` for individual incomplete targets. Compare scores only with similar coverage and settings.
- Omit `--text` for private JSON with settings, window summaries and per-judgement times. A positive error means the interval was longer or the transition later. Time estimates in the report can be fractional nanoseconds. Exit 0 includes valid but unscored results. Invalid inputs return 2 with no partial report.

These bands have not been validated on snow. They only measure timing against a reference. Use the results after recording, away from active skiing.

### Make a solo practice chart

To try scoring and plot one section without a recording, use the [walkthrough](../README.md#score-the-example-on-a-computer) with the [synthetic CSV files](examples/chart). The files have the suffix `.csv.example` and work directly with `score`.

Use [ski_chart.py](ski_chart.py) for a finite sequence of targets, tempo changes and rests. It works offline and uses only the Python standard library. The JSON source contains relative timing rules. It has no recording ID, location, date, author or audio fields. Keep the chart, review inputs and scores private. Even a pattern of intervals can reveal details of a session.

Use new file names when redirecting output. Shell redirection can truncate an existing file before the command starts. These commands print a new chart or report. They do not edit a source file in place.

```sh
python3 -B analysis/ski_chart.py example > practice.json
python3 -B analysis/ski_chart.py preview practice.json --text
python3 -B analysis/ski_chart.py edit practice.json replace 2 '{"rest_ms":5000}' > longer.json
python3 -B analysis/ski_chart.py edit longer.json duplicate 3 > repeat.json
python3 -B analysis/ski_chart.py preview repeat.json
```

The top-level object has exactly `format` (the string `ski-chart-v1`) and `sections` (an array). Numbers are JSON integers. Each section is one of the following.

- Practice requires `bpm` from 40 to 240, `beats` from 1 to 8 per target and `targets` from 1 to 120. Optional `turn` is `any`, `long`, `middle` or `short`. Optional `first` is `any`, `left` or `right`. Left and right alternate from that side. Both hints default to `any` and do not affect scoring.
- Rest has only `rest_ms` from 1 to 600000. It schedules no targets.

Use 1 to 64 sections with 1 to 1024 total targets, at most one hour including rests and counts, and up to 65536 UTF-8 bytes. Unknown fields and duplicate keys are invalid. Each practice section starts with four beats of count-in. Target one lands at the end of the count. One full target interval after the last target the next section begins. The preview keeps exact fractions across sections, rounding to nanoseconds for JSON or milliseconds for text.

`edit` takes the chart, an operation and a one-based section number including rests. Use `duplicate` to copy immediately after the selected section, `remove` to delete it or `move` with its new final position. For `insert` and `replace`, also pass a single section in JSON. Insert places it before the given section, or at the end for the section count plus one. The result must be a valid chart. You can also edit a copy in a text editor and check it with `preview`.

#### Compare independent transitions with a chart

For the example above, suppose the first target in section 1 occurs at two seconds of recorded time. A longer break moves the first target in section 3 to 18.125 seconds. Put these **independently established** origins in a separate `anchors.csv` file.

```csv
section,first_target_s
1,2
3,18.125
```

```sh
python3 -B analysis/ski_chart.py score practice.json verified/windows.csv verified/reference.csv anchors.csv --text
```

Use the [same independently reviewed windows and transitions](#try-a-rhythm-score-on-a-reviewed-recording). All times are relative to the same recording. Each anchor must fall inside it, with at most nine decimal places in seconds. Omit a section without a known origin. Its targets become `UNKNOWN`. Do not anchor a rest. Recheck the section numbers after editing. The tool cannot establish whether the chart, origins and recording belong together. It never fits the grid to observed marks or shifts subsequent sections by the planned rest.

Only the specified targets count. The inclusive 20% bands of different sections must be disjoint and ordered. The provisional `rhythm-v1` rules select the nearest mark per complete band, breaking ties toward the earlier mark. A target in a pause, safety stop or other excluded activity is `SKIP`. An unreviewed target, a target past the recording, or a band crossing the edge of a confirmed turn window is `UNKNOWN`. Both interrupt a combo without earning or losing points. Combos also reset on a new section or review window. The denominator excludes skipped and unknown targets.

Omit `--text` for JSON with individual **recorded times** and signed timing errors in nanoseconds. Negative means early. `unmatched_transitions` counts unused marks between a section's first and last band edges, including the edges. `outside_sections` counts all other marks outside these spans. Neither count adds points. Exit 0 indicates success. Invalid inputs and file errors exit with 2. This preview and comparison do not control a phone or provide instructions while skiing.

#### Plot a scored section

Add `--svg SECTION PAGE` to `score` to print a single SVG to standard output. Both numbers start at 1. Each page shows up to 12 targets. A rest has one page. To save the first page in a new private file, run this in a shell that supports `noclobber`.

```sh
(umask 077 && set -C && python3 -B analysis/ski_chart.py score practice.json verified/windows.csv verified/reference.csv anchors.csv --svg 1 1 > section-1.svg)
```

Check the exit code before opening the file. The shell can leave an empty file if scoring fails. Choose a new name for the next export.

Each row represents one target in order. A dot to the left means early and a dot to the right means late. Distance from the center is the share of **this section's target interval**, with boundaries at 5%, 10% and 20%. The last column shows the time difference in milliseconds or explains why there is no dot. A rounded label can appear on a boundary. The grade uses the original timing. The totals and longest combo cover the entire section across all pages. This view omits source filenames and recording times but still reveals timing and scores. Keep it private.

#### Start from your own intervals

Use [suggest_chart.py](suggest_chart.py) on independently reviewed transitions. Check the candidates before choosing. Their numbers refer **only** to the ordered turn windows in this report. They include windows with too few transitions. Do not reuse numbers from a different review.

```sh
python3 -B analysis/suggest_chart.py verified/windows.csv verified/reference.csv --text
python3 -B analysis/suggest_chart.py verified/windows.csv verified/reference.csv --select 2 1 --targets 4 --rest-ms 3500 > selected.json
python3 -B analysis/ski_chart.py preview selected.json --text
```

The second command assumes candidates 2 and 1 are both usable and that the destination is new. It schedules four targets at each suggested interval, with a fresh 3.5-second rest. The default is eight targets per section and 2500 ms of rest between sections. Use zero for no rest.

Use each of `--select`, `--targets` and `--rest-ms` at most once. Put all candidate numbers after the same `--select`. Repeating a number repeats that practice section. The whole output must fit the chart limits. Review and edit it locally before use. Never redirect to an input or to an existing file you want to keep.

Each turn window needs at least three intervals, with a median from 250 ms to 12 s inclusive. Pauses, safety stops and other windows never contribute a gap. The report includes the median and maximum absolute deviations from the median. Check these even if the suggested interval matches well. A regular grid can misrepresent an irregular pattern.

For each candidate the tool finds the integer tempo (40–240 BPM) and target interval (1–8 beats) with the least absolute period error. Ties prefer the tempo closest to 120 BPM, then fewer beats, then the lower tempo. In the default JSON report, positive `difference_ns` means the proposed interval is longer. Treat this as a mathematical approximation only.

Only `--select` emits a chart. It retains the selected order and tempo settings, with new target counts and rest lengths. It omits input times, direction, review numbers and original counts. No file is sent or shared. A derived rhythm can still be identifying. A comparison to its own source is a self-check and cannot establish independent accuracy. Invalid selection or input returns 2 with no chart.

#### Check the beats indoors

[chart_metronome.py](chart_metronome.py) converts the same chart into a schedule of short clicks. Use it seated indoors. It never starts playback. Check the length and required storage before creating a file. Only `--wav` writes audio.

```sh
python3 -B analysis/chart_metronome.py practice.json --text
python3 -B analysis/chart_metronome.py practice.json
python3 -B analysis/chart_metronome.py practice.json --wav rehearsal.wav --text
```

Each practice section begins with four count-in clicks. A louder click marks each target and quieter clicks mark the beats between targets, including the remaining beats of the last period. Rest sections are silent. The timing follows the chart from frame zero. Device latency, playback start time and drift are unknown. Keep using independent anchors to score a recording.

Without `--text` the command prints `ski-metronome-v1` JSON. `frames` and `wav_bytes` give the total length. Each one-based section spans `[start_frame, end_frame)` and lists zero-based signal frames with a kind of `count_in`, `target` or `between`. Empty signal lists mark rests. Each position rounds once to the nearest sample frame, ties to even.

Files use 48 kHz mono 16-bit PCM. The maximum hour needs 345,600,044 bytes. The writer streams to a private temporary file in the destination directory, syncs it, then creates the requested name with a hard link. Choose a new `.wav` name on a local filesystem that supports hard links. Existing files are never replaced. A sudden process stop can leave a hidden `.ski-click-` temporary file. The output carries timing patterns even without titles, recording IDs or dates. Keep both the WAV and the schedule private.

### Compare two detectors on the same recording

Use one unchanged ZIP and its completed [independent review](#prepare-an-independent-review). Keep the original `source.txt`, `intervals.csv` and `marks.csv` together. Choose the same tolerance before running either detector. This Android example uses a tolerance of 150 ms.

```sh
python3 -B analysis/compare_detectors.py session.zip --review review \
  --attitude game-rotation-vector --tolerance-ms 150 --timing zero-crossing
```

- Select an available attitude channel. Android pairs it with gravity and gyroscope. On iPhone use `--attitude attitude` with gravity and processed rotation rate. An unknown attitude direction stops the comparison. Current live iPhone exports use `unknown`. You can [evaluate gravity and rotation rate alone](#compare-detectors-across-separate-runs) or [inspect their candidates](#vertical-rotation-from-angular-rate-and-gravity).
- The program verifies the review against the ZIP and compiles labels once in a private temporary directory. It runs both existing detectors with the same timing option (default `threshold`) and uses the same evaluation windows and transition marks for both. It deletes the working files on exit. Each stage keeps the limits of its standalone command.
- Read `attitude` and `gravity_rate` side by side. Each includes the detector version and parameters in `detector`, and the full evaluation in `score`. A gap in one stream can reduce recall. Check how many manual marks fall inside the detector's withheld time, along with timing errors and false positives per minute of walking, stationary time, lift use and handling. A missing denominator produces `null`. A safety stop does not count as a missed turn.
- Use `reference_overlap` to see which manual marks the two detectors found. The counts `both`, `attitude_only`, `gravity_rate_only` and `neither` sum to the number of reference marks. If each detector finds six of ten marks and four are shared, these counts are 4, 2, 2 and 2. This uses each detector's original matches regardless of predicted direction. Extra predictions stay in each detector's false positive count.
- `attitude_misses_in_abstention` and `gravity_rate_misses_in_abstention` count the subset of each detector's misses where the reference time falls inside that detector's abstention. A nearby prediction outside the abstention may still match within the same review window. Such a match remains a hit.
- Compare `transition_error` with `confirmation_offset`. Each matched prediction keeps its original manual mark, even if the direction differs. The offset is the measurement time that confirmed the reversal minus the manual time, in nanoseconds. A positive value means later. For example, a perfect estimate can still require 278 ms of subsequent measurements. This excludes delivery to the app, processing and audio output.
- The timing tolerance applies to the estimate only. The offset statistics include every match confirmed within the same review window. A confirmation at or after its end increments `outside_window` and leaves the original score unchanged. If no matches qualify, `count` is zero and the means and maximum are `null`. Standalone evaluation of two-column predictions has no confirmation measurements.
- Check `count` alongside every offset. A different timing option can bring more predictions inside the tolerance and change the matched mean even if all confirmation measurements stayed the same.
- `receipt_offset` measures the time from the same manual mark to the latest recorded app receipt among inputs processed through confirmation. `receipt_delay` starts at the confirmation measurement instead. Both are in nanoseconds. For example, a reversal confirmed 273 ms after the mark with all inputs delivered 4 ms later has a 277 ms receipt offset and a 4 ms receipt delay.
- Replay follows measurement order. The attitude detector uses its selected channel alone. The rate detector includes gravity, even on a timestamp tie, and ignores future rows. The latest receipt covers the recording up to that point, so an earlier delayed input can still affect it after a gap. These values exclude computation and audio output. A live detector might process arrivals differently.
- For both receipt metrics, `receipt_offset.outside_window` counts matches where confirmation or delivery reached or passed the end of that turns window. Of the remaining matches, `before_confirmation` counts those whose latest receipt precedes confirmation. Both groups stay in the detection score and are excluded from the receipt averages. Check the detector's `early_receipts` warning for individual clock anomalies even if another channel arrived later. A valid receipt offset can be negative when the manual mark is later.
- For unmatched predictions, `score.false_positive_timing` breaks down `detection.fp` by reviewed activity. Each `count` includes all false positives in that activity. Two disjoint subsets show which decisions crossed the end of the prediction's window. `confirmation_at_or_after_end` counts confirmations at or after that boundary. `receipt_only_at_or_after_end` counts confirmations inside the window whose latest input arrived at or after its end.
- For example, if an estimate falls 5 ms before a safety stop and the measurement confirming it comes 250 ms into the stop, an unmatched prediction still counts against the earlier reviewed window. The same rule applies between adjacent windows of the same activity. These counts cannot identify the cause. Predictions inside safety stops, pauses or unknown time stay excluded. Batch comparisons sum the counts across recordings. Standalone two-column predictions lack these timings.
- Exit 0 returns both aggregate scores. Exit 1 returns both with a detector quality warning. Neither status establishes an accuracy target. Exit 2 returns no comparison, for example if either method cannot run or the files change. Keep the JSON private. The command cannot verify the human observations or prove that a single recording represents other conditions.

### Check linear acceleration at a decision

Use `candidate_motion.py` to find out whether linear acceleration was available when one detector confirmed a candidate. The tool reuses the original matches from the [independent review](#prepare-an-independent-review). Run it once per detector with the same ZIP, worksheets, timing and tolerance.

```sh
python3 -B analysis/candidate_motion.py android.zip --review review-android --stream game-rotation-vector --timing zero-crossing --tolerance-ms 150
python3 -B analysis/candidate_motion.py android.zip --review review-android --stream gyroscope --timing zero-crossing --tolerance-ms 150
python3 -B analysis/candidate_motion.py iphone.zip --review review-iphone --stream rotation-rate --timing zero-crossing --tolerance-ms 150
```

On iPhone, `rotation-rate` uses gravity and works even when the attitude convention is unknown. The attitude detector still needs a verified direction. Use a standard or motion-only Android ZIP, or an iPhone motion ZIP with or without self-reported intervals. The existing `--long-android` option checks the declared counts of the selected streams in a larger standard Android ZIP.

- `score` keeps every match, extra prediction and missed mark. Read `acceleration.by_activity` for the breakdown by reviewed activity. The `turns` group has `tp`, `fp` and `fn`. Other reviewed activities have only `fp`. Unreviewed time, pauses and safety stops contribute no probes.
- For matched and extra predictions the tool checks the 250 ms ending at the confirming measurement, including both endpoints. Only measurements delivered by the time the detector's required inputs arrived can contribute. For missed marks, both cutoffs are the independent mark time. These have no detector confirmation.
- Each event contributes to exactly one state. A window extending into another interval or a decision completed at or beyond the interval end is `boundary`. `not_recorded` means the channel was absent. `clock` flags early receipt. `gap` covers missing samples, skipped sequence numbers within the window and intervals over 100 ms including either edge. `late` means a missing prefix or tail coincided with delivery after the cutoff. No interpolation is applied.
- An all-zero vector throughout an adequately covered window gives `zero`, any other fixed vector gives `constant`, and changes in any component give `varying`. For varying windows only, `mean_event_rms_m_s2` averages the per-event root mean square of the acceleration magnitude in m/s². Each event has equal weight and overlapping windows can share measurements.

The report gives aggregate diagnostics. It cannot establish whether a change is useful for identifying turns. Test that separately on held-out recordings. Exit 0 means every reviewed decision or miss has varying input with no detector warning. Exit 1 also returns the report when no events can be checked, any state needs attention or the detector warns. Exit 2 emits no report for invalid inputs or processing limits. The tool enforces the existing 180-second deadline and a maximum of five million sample-to-window comparisons.

### Compare detectors across separate runs

Keep tuning recordings out of the evaluation set. For each independent descent, choose one short local key (1–32 lowercase ASCII letters, digits, underscores or hyphens, starting with a letter or digit). Use the **same key** for captures or excerpts of that descent, even on different phones. Use one platform per command. Choose either a paired comparison with one attitude stream or the gravity and rate detector alone. Use the same timing rule and tolerance for every evaluation.

```sh
python3 -B analysis/compare_runs.py --attitude game-rotation-vector \
  --tolerance-ms 150 --timing zero-crossing \
  --tuning practice practice.zip \
  --run run1 first.zip review-first --run run2 second.zip review-second
```

For current iPhone recordings, use `--gravity-rate-only` to evaluate gravity and processed rotation rate. This mode also accepts Android gravity and gyroscope data. For example, to evaluate two separate iPhone recordings, run

```sh
python3 -B analysis/compare_runs.py --gravity-rate-only \
  --tolerance-ms 150 --timing zero-crossing \
  --run run1 iphone.zip review-first --run run2 other.zip review-second
```

Choose exactly one mode. With `--attitude`, format 1 still includes both results and requires a known attitude direction. With `--gravity-rate-only`, format 2 reports `mode: gravity_rate_only` and only the `gravity_rate` result. An unknown attitude direction never triggers a switch. This option cannot validate the attitude convention.

Use original or interval-labeled iPhone exports (schemas 2 and 8) or standard or motion-only Android ZIPs (schemas 1 and 4). For iPhone, both selected channels must agree on sequence, measurement and receipt times. The command checks the selected sensor data. [Verify the backup](#check-a-transfer-and-a-second-copy) separately for the complete archive.

- Add `--run KEY ZIP REVIEW` once per evaluated recording. Use the original completed [worksheets](#prepare-an-independent-review) for that exact ZIP. The optional, repeatable `--tuning KEY ZIP` checks for overlap but does not score those recordings. Declare all relevant tuning inputs for this check. A single evaluation is useful for verifying the totals but says nothing about performance on other runs.
- Paired runs add the six [reference overlap counts](#compare-two-detectors-on-the-same-recording) after matching each recording separately. The single-detector mode omits `reference_overlap`.
- The command rejects a repeated key, recording ID or identical set of replayed measurement times and values across the selected streams (three for paired comparisons, two for gravity and rate alone). It ignores receipt times, annotations, equivalent quaternion signs and the name of the archive when checking the readings. A fresh export ID does not make a recording independent. Different cuts, reprocessed values or phones can escape this check. Independent recordings with exactly the same readings can be rejected. Pick distinct runs and review the grouping yourself.
- Each run uses the chosen mode and its own verified windows. The report adds event counts, durations, direction matrices, timing exclusions and integer sums of errors, offsets and receipt delays before calculating rates and means. A long run can contribute more events. Each activity uses its own exposure time. Intervals never cross windows or recordings. Unknown direction, held-back measurements, safety stops and zero denominators keep the [single-recording rules](#compare-against-a-detector).
- JSON includes only aggregate results, algorithm versions, fixed settings and warning counts. The command omits keys, fingerprints, file names and individual times. Keep the results private. Exit 0 returns totals, 1 returns totals with detector warnings, 2 stops the entire batch and 130 means cancellation. An unknown iPhone attitude direction prevents a paired comparison.
- The batch accepts up to 24 recordings including tuning, 2 GiB of ZIPs, 4 GiB expanded, and 16 million selected rows at the overlap check. Each comparison runs in a private temporary directory. Overlap checks, worksheet verification and both detectors share a 900-second batch budget. Each stage also checks its own time limit.
- For [long Android reviews](#long-android-reviews), add `--long-android` to either command. Every input must then be a standard Android ZIP, including tuning recordings. The batch keeps its total limits. The overlap check reads every selected stream to the end and verifies their row counts, with a separate five-million-row limit for each detector's inputs. A mismatch in any recording stops the entire comparison. Use [backup verification](#check-a-transfer-and-a-second-copy) to check the complete archive.

#### Compare conditions without mixing the recordings

Group the same local run keys by a condition you chose before scoring, for example two ways of carrying the phone. Repeat `--group` with one or more evaluation keys. Each key must appear exactly once. Tuning keys cannot take part.

```sh
python3 -B analysis/compare_runs.py --gravity-rate-only --tolerance-ms 150 \
  --run a first.zip review-first --run b second.zip review-second \
  --run c third.zip review-third --group a c --group b
```

The optional `groups` array is numbered in command order. In this example group 1 pools the first and third recordings and group 2 contains the second. Keep your own local mapping. Group reports contain no run keys or condition labels. Small groups can still reveal a particular recording's results.

All checks for duplicates, tuning overlap and total work apply across groups. The detectors run once per scored input. Each group combines its own counts, durations, timing error sums and review flags under the same settings as the entire batch. No period spans two recordings. Compare the amount of reviewed time, held time and unknown time before interpreting differences. The tool cannot infer a cause from differing scores. Without `--group` the report omits this array.

### Compare against a detector

Use a single private recording per run. A transition is the instant an independent observer marks a switch into the next turn, with the direction **after** that switch. Fix the reference windows, times and tolerance before comparing detectors. Use the same elapsed-time origin for all files. Check the recording and alignment manually. This tool cannot tell if the files came from different sessions. A run's activity tag or device rotation sign alone does not establish turn direction.

```sh
python3 -B analysis/evaluate_turns.py windows.csv reference.csv predictions.csv \
  --algorithm baseline-v1 --tolerance-ms 150 --abstentions unavailable.csv
```

The tolerance above is an example. Supply an integer from 0 through 5000 ms and a versioned algorithm label with 1–63 ASCII letters, digits, dots, underscores or hyphens, starting with a letter or digit. That label appears in the output. Keep personal information out of it.

- `windows.csv` begins with `start_ns,end_ns,kind`. Cover the timeline from zero without gaps or overlaps. Use positive, half-open intervals. Each row is a separate review window, even if consecutive kinds match. Use `turns` only where the observer reviewed **all** transitions. Use `stationary`, `walking`, `lift` and `handling` where no ski turns occurred. Mark missing or uncertain evidence as `unknown`, deliberate pauses as `pause`, and safety interruptions as `safety`. Only the first five activities are scored.
- `reference.csv` and `predictions.csv` begin with `time_ns,direction`. Each file lists strictly increasing, session-relative integer nanoseconds and `left`, `right` or `unknown`. A header alone means zero events. A reference outside a `turns` window or any event beyond the timeline is an error. Predictions in excluded windows are counted separately.
- The optional file passed to `--abstentions` begins with `start_ns,end_ns`. List positive, ordered, nonoverlapping half-open intervals when the detector withheld a decision. A prediction inside one is an error. The report intersects them with reviewed time and counts affected references. A header alone declares no abstentions. Omit the file if that information is unavailable. The resulting field is null. Withholding a decision never removes any time or reference from scoring.

For example, the three CSVs below produce two timing matches and one extra prediction while walking at 150 ms tolerance. The second match has the wrong direction.

```csv
start_ns,end_ns,kind
0,3000000000,turns
3000000000,4000000000,safety
4000000000,9000000000,walking
```

```csv
time_ns,direction
1000000000,left
2000000000,right
```

```csv
time_ns,direction
1050000000,left
1900000000,left
4100000000,right
```

Evaluation version 1 pairs events in time order within each window. It maximizes the number of one-to-one matches inside the inclusive tolerance, then minimizes the sum of absolute timing errors. Remaining ties prefer the earlier final prediction, then the earlier final reference, repeating backwards. Direction never affects matching.

- `detection` counts false positives in all reviewed activities. `turn_windows_only` isolates the reviewed turn windows. Each negative activity has its own false positives per minute of reviewed time.
- `direction` uses matched pairs only. It includes a confusion matrix, accuracy on known pairs and a second accuracy counting unknown predictions on known references as incorrect.
- `transition_error` uses prediction time minus reference time. `interval_error` compares consecutive transition spacings only when both lists have adjacent matches in the same window. Both report signed mean, mean absolute error and maximum absolute error in ns.
- `unreviewed_fraction` measures unknown time divided by reviewed plus unknown time. Pauses and safety interruptions are separate. A zero denominator produces null.

Exit 0 emits a JSON report with aggregates and no source paths or individual event times. Exit 2 means invalid or unsupported input. Files use UTF-8, at most 512 bytes per physical line including its ending, one row per line and at most 50,000 data rows each. The timeline can cover up to three hours. At most 250,000 candidate pairs may fall within tolerance across all windows. Keep the source files and results private. Evaluate different recording days and device placements on held-out sessions before making accuracy claims.

#### Read detector coverage by activity

Check `by_activity.<kind>.detector_coverage` alongside false positives and misses. For each scored activity, `duration_ns` is the full reviewed exposure. The coverage object gives `abstained_ns`, `non_abstained_ns` and `fraction_abstained`. Only the overlap with that activity counts. A reported gap can cross several review windows without including unknown time, pauses or safety stops. The remaining duration says nothing about correctness.

For example, a detector that abstains for nine of ten reviewed minutes of walking can still report zero false positives per minute. Read the abstention fraction of 0.9 alongside that rate. All ten minutes stay in the original denominator.

Without an abstention file the coverage object is null. A header-only file declares zero abstentions. With no reviewed time for an activity, its fraction is null even with a file. Excluded activities have no coverage field. When comparing several recordings, each detector sums nanoseconds within each activity before computing the fraction.

## Estimate rotation changes from attitude alone

This offline experiment identifies changes in the phone's rotation about the vertical. It assumes a fixed device. Torso motion, handling, sensor drift and heading corrections can look like turns. No speed, terrain or acceleration checks are used. A candidate says nothing about skiing technique or safety.

```sh
python3 -B analysis/turn_candidates.py /path/to/recording.zip --stream game-rotation-vector --output /path/to/new-result
python3 -B analysis/evaluate_turns.py windows.csv reference.csv /path/to/new-result/predictions.csv \
  --abstentions /path/to/new-result/unavailable.csv --algorithm vertical-v1 --tolerance-ms 150
```

Use independent [review windows and reference marks](#evaluate-turn-transitions). Run the quality check before using an Android ZIP. Select exactly one active Android `game-rotation-vector`, `rotation-vector` or `geomagnetic-rotation-vector`. An iOS `attitude` stream requires a verified transform convention. The current phone app marks it unknown. Tests with a declared convention use synthetic data.

The internal reader retains the device-to-reference quaternion so the reference up axis survives any initial mounting angle. Normal replay still uses the starting pose. For successive measurements it multiplies the current orientation by the inverse of the previous orientation. It projects the shortest rotation vector onto up, in radians. Positive rotation about up means left in this experimental convention. See the [Android rotation vector axes](https://developer.android.com/reference/android/hardware/SensorEvent) and [game rotation vector drift](https://source.android.com/docs/core/interaction/sensors/sensor-types).

Version `vertical-v1` smooths this signed angular rate with a 55 ms exponential time constant, using measured elapsed time. A direction needs at least 0.15 rad/s continuously for 200 ms and at least 0.12 rad of accumulated filtered rotation. The first confirmed direction sets a baseline. Each subsequent confirmed reversal marks the start of the new sustained motion. Half a second below threshold clears the direction. Any pause, missing sequence, measurement interval over 250 ms, total rotation step over 1.2 rad or total rotation rate over 8 rad/s resets the detector. All thresholds are provisional.

- `predictions.csv` carries session-relative ns and the new direction. `details.csv` adds the measurement time at confirmation and the signed filtered displacement up to confirmation. Confirmation time excludes delivery and processing latency.
- `unavailable.csv` covers the edges outside sampled time and intervals skipped between measurements at a reset. The first valid direction after a break is a new baseline. Unavailability does not change manual review windows.
- `summary.json` and stdout carry the same aggregate report with algorithm, stream, thresholds, counts and timing warnings. Keep all files private. Collect no evaluation labels from these predictions.

Only completed recordings with a declared duration are supported. The tool uses the [waveform](#offline-waveforms) archive and processing limits, accepts up to 50,000 candidates and 50,000 unavailable intervals and creates a new output directory. Exit 0 completes processing. Exit 1 writes the results but flags a timing warning, a rejected step or fewer than two samples. Exit 2 indicates an unusable input, unsupported selection, processing limit or output failure. A successful run does not validate the sensor or the direction convention on your phone.

For a standard Android ZIP with `recording-quality.json`, both rotation detectors check that each active stream has a count and the counts sum to `end.json`'s `samples`. They also count the rows they read, including both gravity and gyroscope for the rate detector. A mismatch stops the analysis with exit 2 before it creates the result directory.

Use `session_quality.py` to investigate inconsistent counts. The ordinary [waveform view](#offline-waveforms) can still show readable samples. A matching count does not rule out gaps in the sequence numbers or problems in a stream the detector did not read. Older recordings without a summary remain usable in ordinary mode. [Long Android reviews](#long-android-reviews) require the summary.

### Vertical rotation from angular rate and gravity

Use this alternative when recording both streams, including iPhone logs with unknown attitude direction. Name the rate stream. The tool also reads `gravity`. Keep the same independent reference, windows and tolerance when comparing algorithms.

```sh
python3 -B analysis/turn_candidates.py /path/to/android.zip --stream gyroscope --output /path/to/new-android
python3 -B analysis/turn_candidates.py /path/to/iphone.zip --stream rotation-rate --output /path/to/new-iphone
python3 -B analysis/evaluate_turns.py windows.csv reference.csv /path/to/new-android/predictions.csv \
  --abstentions /path/to/new-android/unavailable.csv --algorithm gravity-rate-v1 --tolerance-ms 150
```

`gravity-rate-v1` projects angular velocity onto the device-frame up direction. Replay already normalizes gravity to a positive Z reading for a stationary phone lying face up. See the [Android motion sensors](https://developer.android.com/develop/sensors-and-location/sensors/sensors_motion) and Core Motion [rotation rate](https://developer.apple.com/documentation/coremotion/cmdevicemotion/rotationrate) and [gravity](https://developer.apple.com/documentation/coremotion/cmdevicemotion/gravity).

- In measurement order, use the latest gravity at or before the rate sample. Android allows up to 50 ms of age. On iOS the times must match. A delayed delivery can still participate in offline analysis. This does not measure real-time response.
- Normalize gravity only within 0.8–1.2 standard gravities. An invalid vector, missing sequence, pause, more than 250 ms between consecutive samples of a stream or a rate with no usable gravity breaks integration. Angular speeds above 8 rad/s and intervals whose mean endpoint speed implies more than 1.2 rad of rotation also break it.
- Average the two projected rates and multiply by the measured interval. Feed the signed displacement to the same detector as `vertical-v1`. Timing stays at the start of sustained above-threshold motion, which can lag the physical sign change. A delayed gravity estimate during tilt can also create apparent vertical rotation. All limits and the sign convention need device testing.
- `samples` counts rate readings. Both streams count toward the row limit and timing diagnostics. The report includes gravity readings, invalid vectors, rates without a valid pair, and the age in ns of the oldest matched gravity. A rejected interval goes into `unavailable.csv`. Review warnings include invalid or stale gravity and unmatched rates, even at startup.

In a single recording, `unpaired_rate_reasons` counts each unpaired angular rate once. The four counts sum to `unpaired_rates`. Read them in order. Pairing uses measurement times, with gravity first on ties.

1. `awaiting_initial_gravity` counts rates before the first gravity measurement in the initial recording segment.
2. `awaiting_resumed_gravity` counts rates before the first gravity measurement after each resume. A reading from a previous segment cannot carry over.
3. `invalid_magnitude` means the latest gravity in this segment has an out-of-range magnitude, even if it is also too old. Several rates can share one invalid gravity reading. The separate `invalid_gravity` count measures gravity readings.
4. `age_out_of_range` means the gravity magnitude is usable but the time difference exceeds the pairing limit. Android accepts up to and including 50 ms. iPhone requires the same frame.

These counts can distinguish startup from a loss of fresh gravity later in the recording. They cannot identify why a sensor was late or missing.

### Estimate the reversal time separately

The default `--timing threshold` keeps the start of sustained motion. To estimate when the measured rotation changed sign, repeat the same command with `--timing zero-crossing`. Use the algorithm name from the new summary for evaluation. Compare against the same independent windows, reference marks and tolerance.

```sh
python3 -B analysis/turn_candidates.py /path/to/android.zip --stream gyroscope --timing zero-crossing --output /path/to/crossing
python3 -B analysis/evaluate_turns.py windows.csv reference.csv /path/to/crossing/predictions.csv \
  --abstentions /path/to/crossing/unavailable.csv --algorithm gravity-rate-crossing-v1 --tolerance-ms 150
```

Both `vertical-crossing-v1` and `gravity-rate-crossing-v1` keep the detector, direction and confirmation time unchanged. The estimator assigns each unfiltered signed rate to the middle of its measurement interval. At the start of the sustained motion it looks for one recent crossing in the new direction. It interpolates linearly between the two nonzero rates, treating magnitudes up to 1e-9 rad/s as zero. Confirmation still requires the original motion thresholds. The projected displacement still describes motion accumulated from the threshold, even when the estimate is earlier.

The extra columns in `details.csv` retain the original `threshold_ns` and a `timing_method`. Only `interpolated` uses the new estimate. The other values keep the threshold time.

- `no_bracket` means there was no sign change in the right direction since the last reset or confirmation.
- `wide_bracket` means the supporting points were more than 120 ms apart, including a possible flat stretch.
- `expired` means the crossing was more than 500 ms old at the threshold check.
- `multiple_crossings` means more than one sign change occurred in the last 500 ms.

The summary counts methods under `timing_counts`. Fallbacks retain their original events. Gaps, pauses and other rejected intervals still clear detection state. An estimated earlier time gives no earlier live notification.

Run `python3 -B analysis/check_turn_timing.py` for a synthetic comparison. The script generates twelve independent 120-second trials with three sample rates, four combinations of amplitude and period, timing jitter, drift and noise. It uses the programmed sign changes of the ideal waveform as references. It checks event counts, directions, original timestamps and confirmation times, then reports the matches within 150 ms and the mean absolute error over **all** 900 events for each method. The generated archives and outputs live in temporary directories. These results describe a synthetic signal, with no evidence of field accuracy.
