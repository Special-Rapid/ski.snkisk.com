[日本語](README-ja.md)

# Ski Motion

Ski Motion aims to turn real ski turns into rhythm practice on Android and iOS. The **indoor motion loggers** work offline and store data on the device. Both apps let you export recordings as ZIP files. Location is optional and starts off for each recording on both platforms.

After your first recording, use the [export checklist](#before-changing-phones-or-deleting-a-recording) to see what you can save and what stays on the phone.

## Try the rhythm prototype

While seated, open [室内でリズム練習](app/README.md#indoor-rhythm-practice) from the idle Android recorder. Choose a tempo and an interval. After the four-beat count, tap as each dot crosses the centre ring. Review eight timing offsets, a score and the longest combo. The exercise is silent and discards interrupted attempts.

Choose **この結果を保存** to keep a result on this device. Open **保存した練習** to review it or reuse its settings. Practice history holds up to 50 results and never removes older ones automatically.

On a computer, use [reviewed transitions](analysis/README.md#try-a-rhythm-score-on-a-reviewed-recording) to check personal timing consistency and alignment with a specified beat separately. The provisional scoring rules do not assess skiing ability.

Open **譜面を見る** to see the built-in example or select a [chart you made on a computer](analysis/README.md#make-a-solo-practice-chart). Expand a section to see when to tap, measured from the start of the chart. The app discards your selection when you close the chart screen.

Choose **この譜面で始める** for a four-beat count before each practice section. During rests you can stop tapping. Review the overall score and expand sections to see individual judgements. Chart results are temporary.

Choose **自分のリズムで8回** for eight taps at your own pace without a cue. Compare the seven intervals with their median on a bar chart. This exercise scores consistency and gives no bonus for speed. Results are temporary.

### Score the example on a computer

Try the [same chart as Android](app/src/main/res/raw/practice_chart.json) with [synthetic review data](analysis/examples/chart). You only need Python 3.9 or later. Run these commands from the project root in Bash or Zsh.

```sh
chart=app/src/main/res/raw/practice_chart.json
sample=analysis/examples/chart
python3 -B analysis/ski_chart.py preview "$chart" --text
python3 -B analysis/ski_chart.py score "$chart" "$sample/windows.csv.example" \
  "$sample/reference.csv.example" "$sample/anchors.csv.example" --text
```

Expect **76 points and a longest combo of 4**. Of the 12 targets, attempt 4 in section 1 falls in a safety stop (`SKIP`) and attempt 6 is unreviewed (`UNKNOWN`). That leaves 10 scored targets. Attempt 7 has no transition in range, so it counts for zero points (`MISS`).

In the same shell, create a plot in a new temporary directory. Open the path it prints to see the first two transitions in section 1, one 40 ms early and the other 80 ms late.

```sh
out=$(mktemp -d "${TMPDIR:-/tmp}/ski-chart.XXXXXXXX") &&
  python3 -B analysis/ski_chart.py score "$chart" "$sample/windows.csv.example" \
    "$sample/reference.csv.example" "$sample/anchors.csv.example" --svg 1 1 > "$out/section-1.svg" &&
  printf '%s\n' "$out/section-1.svg"
```

Omit `--text` from the score command for JSON. Read the totals in `scored`, `score_percent` and `max_combo`. The [example alignment](analysis/README.md#compare-independent-transitions-with-a-chart) places the first target after the break at 18.125 seconds in the synthetic recording.

## Explore example recordings on a computer

Try the same motion in Android and iPhone recording formats without either phone. Start with a plot of the Android angular velocity. Run this from the repository root in Bash or Zsh with Python 3.9 or later.

```sh
(
  set -e
  work=$(mktemp -d "${TMPDIR:-/tmp}/ski-motion.XXXXXXXX")
  sample="$work/motion"
  python3 -B analysis/example_motion.py --output "$sample"
  python3 -B analysis/waveform.py "$sample/android-example.zip" --stream gyroscope --output "$work/wave"
  printf '%s\n' "$work/wave/waveform.svg"
)
```

Open the SVG file printed on the last line. It shows a face-up phone rotating back and forth for 12 seconds. The [comparison walkthrough](analysis/README.md#try-the-synthetic-recordings) pairs 600 measurements by time and checks ten changes of direction outside a two-second safety stop. The motion is synthetic. It cannot establish device accuracy.

## Android

Use JDK 17, Android SDK 36 and Build Tools 35.0.0. Set ANDROID_HOME to your SDK directory.

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

On Android 8 or later, open Ski Motion while stationary. Use 記録条件を変更 to request 25, 50 (default) or 100 Hz and optionally describe how you carry the phone. Eight motion channels are selected by default. Under 追加のセンサー you can also request uncalibrated acceleration, gyroscope, magnetic field and the geomagnetic rotation vector. Selected channels are included in the standard ZIP. Scroll to 記録するセンサー and keep at least one available sensor checked.

To reuse one setup, check 決定時に頻度とセンサーを保存 and tap 決定. Later, tap 保存した設定を呼び出す to review the rate and sensors before applying them. You can replace or remove the saved setup when confirming. Placement, screen-off mode and GPS stay separate. Cancel leaves both the saved setup and the current selection unchanged.

Before recording, tap センサーを確認 then 5秒間試す. Keep the phone still to check each selected sensor's latest values and measured rate. This five-second test does not use GPS or save a session.

Under 今回だけ記録する項目, optionally select light (照度) or proximity (近接) for this recording. These choices reset after the recording and stay out of presets. You can [save those readings separately](app/README.md#light-and-proximity-files) from 記録品質を見る. Other ZIPs exclude them. Matching the standard recording is optional.

Check センサーの保存量の目安 for 30-minute and two-hour storage estimates. Actual usage varies. Leave extra space for GPS and ZIP files.

Choose a recording mode, tap 記録を開始 and compare the measured rates with the request. They can vary by sensor and device.

If some sensors go more than two seconds without a delivery, the screen and notification flag the interruption. Other streams keep recording. When stopped in a safe place, check the list for 受信なし (no recent data) or 再開失敗 (failed to resume). GPS, light and proximity have separate indicators.

- With 画面を消しても記録 enabled, allow notifications. End recording from the notification or app. Dismissing the notification on Android 14 or later also ends recording. The exercise service uses a partial wake lock, which increases battery use.
- With notifications off, start in screen-only mode. Leaving the screen interrupts the session.
- When stationary, tap 一時停止 to suspend sensors and any selected GPS. While paused, choose 25, 50 or 100 Hz for the next interval and tap 記録を再開 to continue. Ending while paused discards an unused choice. An active GPS subscription resumes only if still permitted and available. You can also end while paused. See 記録品質を見る for pause duration and measurement rates.
- The app will not start a recording below 128 MiB of free space. If it detects less than 64 MiB while recording, it interrupts the session. Check history to see what was saved.
- Both modes have a two-hour limit from the start, including pauses. If the phone sleeps while paused, the app checks the limit on wake. Choose 記録を終了 to stop earlier. In history, tap ZIPを保存, check the recording and its contents, then choose 標準で保存 for a ZIP without GPS. It includes recording times and any interval history, even after you edit or delete intervals. Keep exported files private. Uninstalling removes internal history.

If the phone supplies pressure, check the estimated height change only while stationary in a safe place. A plus sign indicates a rise since the displayed reference time. The reference resets at least every five minutes and after pauses or gaps. Wind and weather can affect the estimate.

To add speed and direction of travel to one recording, enable 速度と移動方向も記録, review the explanation and allow precise location. Motion recording works without it. GPS uses more battery and can continue while the screen is off. The app does not save latitude or longitude. For each export, choose 標準で保存 to omit the GPS files or GPSも追加 to include them. A saved copy may reveal movement patterns. Your document provider may sync it.

In history, tap メモ・滑走条件 on a completed recording. You can add a title, notes and [skiing conditions](app/README.md#local-titles-and-notes) such as the trail, snow and weather. The list shows the title and whether conditions are present. These details stay on the device, are excluded from every ZIP and disappear on uninstall.

While recording and stationary in a safe place, tap 目印を付ける to mark the elapsed time. Check the saved count. The marker list stays on this device.

In history, tap 区間を編集 on a completed session to label spans such as walking, standing still or making long, medium or short turns. Enter seconds from the start, leaving the end empty to include the exact recording end. You can fill either endpoint from a marker. The standard ZIP includes the edit history, including deleted labels.

For a smaller [motion-only ZIP](analysis/README.md#android-motion-only-zip), open 記録品質を見る and tap 動きだけをZIPで保存. Review the sensors and counts before choosing a trusted destination. This copy keeps elapsed times and omits the recording date, original ID, GPS, device details, annotations and notes. Movement patterns may still be recognizable. Keep the standard ZIP for screen-off and battery checks.

If a relative rotation sample cannot represent an orientation, the app asks before leaving out the entire channel. Choose 除いて進む to save the remaining measurements or 戻る to cancel. The standard ZIP keeps the original values.

To free space, first use the [export checklist](#before-changing-phones-or-deleting-a-recording) to check that you have saved the data you need. Open 記録品質を見る for one recording, then この記録を端末から削除. Confirming permanently removes that recording, its GPS data, label history, local notes, skiing conditions and markers from this device. ZIPs already saved elsewhere remain available.

## iPhone

Open [SkiMotion.xcodeproj](ios/Phone/SkiMotion.xcodeproj) with Xcode 26.3 (the CI version). Select the SkiMotion scheme and an iPhone running iOS 16 or later. A physical device needs signing and Core Motion support. The simulator can display history without sensors.

Indoors, select 25, 50 (default) or 100 Hz and optionally describe the phone's placement and orientation under 端末の収納方法. Open センサーを確認 and choose 5秒間試す to check reception without saving a recording. Keep the phone on a level surface for five seconds.

Tap 頻度とセンサーを保存・呼び出し to [save one combination](ios/README.md#saved-sensor-settings) of frequency and independent motion sensors. Confirm before reusing it. Location, altitude, screen and placement settings stay as selected for this session.

Use 保存量の目安 to compare the [estimated space](ios/README.md#space-for-recording) for 30 minutes or two hours with the free space on the phone. Rates and optional inputs change the estimate. Allow extra space for ZIPs and copies.

For speed and course, tap 位置情報の許可を確認 and allow precise location while using the app. Select 速度と進行方向 for that recording. You can skip this step and record motion alone. Location uses additional power. Latitude and longitude are never saved. Speed, course and accuracy can reveal movement patterns. Standard ZIPs omit these readings. To share them separately, open 履歴 and tap 速度と進行方向だけを共有. Check the counts, timing and disclosure before creating the ZIP. The [PC checks](analysis/README.md#iphone-speed-and-course) distinguish successful transfer from measurement warnings.

Tap 記録を開始 and keep the app visible. The optional 今回の記録中は画面をつけておく setting keeps the display awake during this recording and increases battery use. It starts off each time. Locking the screen or switching apps interrupts capture. Tap 記録を終了 to stop before the two-hour limit.

During recording, check battery level, thermal state, Low Power Mode and available space. Open 端末の状態を見る in history to see the observation window and any charging or missing readings. These figures describe the entire phone and stay out of all ZIPs.

When safely stopped, tap 目印を付ける to mark an elapsed time. You can review up to 128 markers per recording in 履歴. Markers stay on the phone and are omitted from every ZIP.

After a normal or time-limit stop, open 区間を編集 in 履歴 to label a time range using markers or elapsed seconds. Choose an activity, including long, medium or short turns, and a confidence level. You can add a memo. Deleted intervals remain in the change history until you remove the recording. The usual ZIPs omit these reports and memos.

To share all current intervals with the full motion recording, choose 動きと区間の共有内容を確認. Review the activity, start, end and confidence for each interval. 区間付きZIPを作成 prepares the ZIP and opens the system share sheet. Memos and edit history stay private. Cancel the preview to leave without creating a file.

Open 履歴 and choose 記録品質を見る to inspect the measured rate, long intervals and receipt delays. After a normal or time-limit stop, use メモ・滑走条件 to add a local title, memo and [skiing conditions](ios/README.md#local-titles-and-notes). The list shows the title and whether conditions are present. Uninstalling removes these details. ZIPを共有 exports motion and elapsed times. All ZIPs exclude the title, memo and conditions. Share only with trusted recipients.

Under 今回だけ追加する測定, choose any available [accelerometer](analysis/README.md#separate-iphone-accelerometer-export), [gyroscope or magnetic field](analysis/README.md#independent-iphone-gyroscope-or-magnetic-field) readings for this recording. They start off each time and use extra battery and storage. The five-second check covers only the four processed channels. Magnetic readings can reveal information about the surroundings.

On supported phones, choose [relative altitude and pressure](analysis/README.md#paired-iphone-altitude-and-pressure) separately. If prompted, tap モーションの許可を確認, then select 相対高度と気圧 for this recording. The first reading provides the reference. Pressure may reveal information about the surroundings.

History shows counts, measured frequency and warnings for each selected sensor. 通常の4種類を共有 exports the four processed channels. If the recording ends normally or at its time limit, each successfully saved extra stream has its own share button and confirmation. Each ZIP has a separate ID.

If a recording lacks its end marker, choose 回収できる範囲を確認 when available. Review the last observed time and frame count before choosing 回収用ZIPを共有. The [recovered portion](analysis/README.md#check-a-recovered-iphone-prefix) is incomplete. Keep the original. 共有せずに閉じる discards the temporary ZIP.

In history, open 容量と削除 to check one recording’s size before compression. Use the [export checklist](#before-changing-phones-or-deleting-a-recording) before deleting any data. Confirming permanently removes the recording, all its additional sensor data, title, notes and skiing conditions. Copies already saved elsewhere remain available.

## Indoor checks on physical phones

1. **Android screen off.** Start with the default sensors at 50 Hz, GPS off and notifications allowed. Check that events arrive, turn off the screen for at least 30 continuous minutes, then stop using 記録を終了 in the notification. Check history and save the standard ZIP. Separately, try a pause, change frequency, resume and check the intervals.
2. **iPhone foreground.** Make a short recording and export it. On another attempt, switch apps. Confirm the interruption in history. Returning to the app should leave recording stopped.
3. **Check direction.** With one phone at a time, hold still and rotate it slowly through a known 90° on a flat surface. Start and end with two seconds at rest. Use a new recording for the opposite direction. After the transfer check, [compare the measured and expected directions](analysis/README.md#check-a-known-quarter-turn).
4. **Both phones.** Secure them in the same orientation indoors. Record a short movement with one identifiable common event. Use its measured time in each recording for a [short comparison](analysis/README.md#compare-a-short-android-and-iphone-recording). This does not establish axis alignment or correct clock drift.

## Before changing phones or deleting a recording

**Check which ZIPs contain the data you need from each recording.** For example, if you enabled the extra iPhone accelerometer, export those readings separately even if the usual ZIP matches its copy. Keep exports from one session together privately. Each iPhone export gets a new ID.

| What to keep | On the phone | Check on the computer | Coverage |
| --- | --- | --- | --- |
| Android measurements and intervals | Choose ZIPを保存 in history, then 標準で保存 | Sensor names and counts in `streams` | Includes earlier and deleted interval entries. The export with `motion_only` set to `true` omits interval history and device status. |
| Android speed and direction | Choose GPSも追加 for that export | Look for `travel_files` equal to `2`, then [check the counts for speed and direction](analysis/README.md#optional-android-gps-checks) | Omitted by default. File counts alone cannot confirm that any readings were recorded. |
| Android light and proximity | In 記録品質を見る, choose [照度・近接のZIPを確認して保存](app/README.md#light-and-proximity-files) | `samples` and `state` for each entry in `streams` | Neither the standard nor the GPS-inclusive ZIP includes these sensors. |
| iPhone motion and intervals | Choose ZIPを共有 or, if you selected extras, 通常の4種類を共有. For current intervals too, choose 動きと区間の共有内容を確認, then 区間付きZIPを作成 | `frames` and, for an export with intervals, `reported_intervals` | The usual ZIP omits intervals. The export with intervals still omits their notes and edit history. |
| Additional iPhone readings | After a normal or time-limit stop, use the available buttons for accelerometer, gyroscope and magnetometer individually. Share relative altitude and pressure as a pair, and speed and course as another pair | `frames` in each ZIP, or `travel_rows` and `travel_status` for speed and course | The four-channel ZIP omits these extras even when intervals are included. |
| Incomplete or interrupted recordings | Keep the [standard Android ZIP](#if-an-android-recording-shows-未完了). On iPhone, keep the four-channel ZIP if available. If the end marker is missing, look for the [recovery ZIP](analysis/README.md#check-a-recovered-iphone-prefix) | Keep the original when `status` is `interrupted` or `recovered_prefix` | Recovery cannot tell you what came after the recovered portion. |

Find the fields above under `recording` in the [transfer report](#preserve-and-check-a-recording). For every required ZIP, copy that exact file to separate storage and check the pair. A fresh export can differ.

Recording ZIPs omit titles, notes, skiing conditions, markers and indoor practice history. iPhone device status also stays on the phone. Keep a private note of anything you need before deletion. Removing a recording leaves exported files at their destinations. The apps have no import option to restore a recording.

## Preserve and check a recording

Keep recordings outside the repository. Copy a ZIP to separate storage. From the project root, use Python 3.9 or later with the actual file paths.

```sh
python3 -B analysis/verify_backup.py /path/to/session.zip --copy /other/volume/session.zip
```

For a normal or time-limit stop, read three fields in the [transfer report](analysis/README.md#check-a-transfer-and-a-second-copy).

- `archive.status` of `crc_checked` means the reader checked each ZIP member and its CRC.
- `recording.status` of `counts_match` means the counts agree within the exported data. Check timing and gaps separately, including `quality_warnings` when present.
- `copy.status` of `identical` means the two files match byte for byte. Without `--copy`, the command can exit with code 0 and `not_requested` without checking a second file. Two files on the same drive can both be lost if it fails.

Keep the recording on the phone and the original files if any required data is missing or a check fails.

To [check up to 32 ZIP pairs](analysis/README.md#check-several-zip-pairs), repeat `--pair` with each original followed by its copy.

```sh
python3 -B analysis/verify_transfers.py \
  --pair "/path/to/session.zip" "/other/volume/session.zip" \
  --pair "/path/to/light.zip" "/other/volume/light-copy.zip"
```

Check that `requested` matches the number of pairs you intended to verify. The report counts verified pairs (`verified`), pairs needing attention (`review`) and unfinished checks (`unverified`). The `pair` numbers in `results` start at 1 and follow input order. If you reuse a file, the later pair lists the first pair number in `reused_from`. Files you leave out are outside the check.

For an Android screen-off trial, one [summary](analysis/README.md#review-an-android-screen-off-trial) checks transfer, copies, continuous screen-off time, rates and phone status. Use a standard ZIP. The text is Japanese. Add `--json` for a machine-readable report.

```sh
python3 -B analysis/screen_check.py /path/to/android.zip --copy /other/volume/android.zip --progress
```

For the notification test, look for `終了操作（参考）　通知の「記録を終了」` or `"stop_source": "notification_action"` in JSON. Stopping in the app and dismissing the notification have separate values. Older recordings lack this information. The stop method does not affect the checklist.

Add `--intervals` to see measured rates and battery saver observations for each screen-off interval. If both on and off appear, the rate covers the whole interval. The snapshots do not tell you how long battery saver was on.

Use `--delay-distribution` to see how quickly the app received 50%, 95% and 99% of acceleration and angular velocity samples in the longest screen-off interval. Check the excluded count first. Samples with a receipt time earlier than their measurement time are left out. These figures do not affect the checklist.

Before comparing battery levels, check the external power observations in the same report. Older ZIPs omit this information. A snapshot can miss a brief connection and cannot tell you how much the battery charged.

For individual recording intervals and detailed device readings, use these commands.

```sh
python3 -B analysis/session_quality.py /path/to/android.zip --segments --min-screen-off-seconds 1800
python3 -B analysis/device_report.py /path/to/android.zip
```

Check the longest screen-off interval, per-stream gaps, early receipts, actual rates and battery change. Device snapshots cover the whole phone. Unsupported thermal status is distinct from a report of no throttling. Keep reports private.

For newer Android recordings, `--segments` also compares each requested rate with the [limits reported at the start](analysis/README.md#recording-intervals-and-rate-changes). After a resume, check the measured rate separately.

If a rotation channel cannot be replayed, add `--rotation-quality` to the session check for the standard ZIP. The [rotation counts](analysis/README.md#check-android-rotation-values) show whether unusable values were observed at the start, after a resume or later. Check them even if the transfer succeeded.

### If an Android recording shows 未完了

Keep the recording on the phone. In history, choose ZIPを保存, then 標準で保存. GPS is unnecessary. Keep the standard ZIP and a private copy on separate storage. Run `verify_backup.py` above. If it reports `crc_checked`, `identical` and `recording.status=interrupted`, [inspect the copy](analysis/README.md#inspect-an-interrupted-android-recording) on your computer.

Run these commands one at a time. If the first reports readable gyroscope rows, save them to a new private ZIP, then check those rows against the original.

```sh
python3 -B analysis/recover_motion.py /other/volume/session.zip
python3 -B analysis/recover_motion.py /other/volume/session.zip --stream gyroscope --output /path/to/recovered-gyro.zip
python3 -B analysis/recover_motion.py /path/to/session.zip --stream gyroscope --check /path/to/recovered-gyro.zip
```

Exit code `1` is expected for an interrupted recording. Look for `recovery.status=saved` after saving and `recovery.status=prefix_matches` after checking. Exit code `2` confirms neither. The copy covers only the readable beginning of one stream. Keep it out of normal replay and scoring.

## Development

[Android implementation and format](app/README.md) · [iOS capture and export](ios/README.md) · [Project](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

Work continues on [Android screen-off tests on real phones](https://github.com/Special-Rapid/ski.snkisk.com/issues/2), [paired iPhone recordings](https://github.com/Special-Rapid/ski.snkisk.com/issues/3) and [turn detection](https://github.com/Special-Rapid/ski.snkisk.com/issues/4). The prototype does not assess skiing ability or support on-slope use.

[Check and replay motion logs](analysis/README.md) locally. The cross-platform checks so far use synthetic data.
