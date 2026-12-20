# iOS recording core

The Swift layer connects [Core Motion device updates](https://developer.apple.com/documentation/coremotion/cmmotionmanager/startdevicemotionupdates%28using%3Ato%3Awithhandler%3A%29) to a Foundation writer. The export package writes a separate elapsed-time ZIP. There is no phone UI yet. A host app must supply the [motion usage description](https://developer.apple.com/documentation/bundleresources/information-property-list/nsmotionusagedescription), include the privacy manifest and keep the recording directory private and excluded from backup.

## Foreground capture

On an explicit start, create one `MotionCapture` with a fresh `CoreMotionSource` off the main thread. Retain it through completion. Use `progress` to distinguish accepted and pending frames. The caller must call `stop()` on a manual stop and `interrupt()` on loss of foreground activity. Wait for the completion on the writer queue before starting the next session. Dispatch UI updates to the main actor.

- The input requires processed device motion and the arbitrary, vertical-Z frame. Choose 25, 50 or 100 Hz. A serial operation queue stamps receipt before copying the frame. At most 512 frames can await or undergo a write. A separate control queue stops sensor delivery even when disk writes are blocked. An overflow stops new admissions, drains the accepted prefix and records `overloaded`.
- Two seconds without delivery, an explicit sensor error or a normal stop with no frames yields an error. The timer and incoming receipts check the two-hour limit. The first terminal request closes admission. The completion reports `finalized` only if all four channels and their end marker were written. Inspect the reason separately. The absence of a marker is never success.
- Sensor [timestamps](https://developer.apple.com/documentation/coremotion/cmlogitem/timestamp) and uptime serve local interval calculations. Under the [system boot time usage declaration](https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype), raw uptime values stay on the device. Export must use elapsed times relative to the session. Only synthetic fixtures can be zipped directly for tests.
- Live attitude direction remains `unknown`. Verify it against controlled motion from a tilted initial pose about two different axes before enabling attitude conversion. Replaying the other three channels requires explicit stream selection.

## Recording contract

Create one `SessionWriter` in an existing private directory on a serial write queue. Pass the capture start, measured time and receipt time as seconds in the same uptime domain. Pass the receipt's UTC clock reading separately. The caller supplies the attitude direction or marks it unknown and uses the arbitrary horizontal reference with vertical Z. The writer never reads a system sensor or requests permissions.

- A frame produces four schema-1 CSV rows with a common sequence and timestamp. They store attitude in xyzw order, rotation rate in rad/s, gravity in g and user acceleration in g. No sign or unit conversion is applied here. Each channel's original measurement time in seconds is kept in `native_time_s`. Uptime values are rounded individually to integer ns before subtraction. The requested Hz in metadata is a target.
- Backward or repeated measurement times, a reversal in receipt time, gaps over 250 ms and early receipts are flagged in the CSV. The writer preserves those observations. A change of more than one second in the UTC mapping produces another row in `time-anchors.csv`.
- The writer flushes pending data after a second of incoming events or 128 frames. On finish, it synchronizes and closes every channel before publishing `end.json` via atomic replacement. Unexpected termination may lose the most recent buffered frames. Never interpret a missing marker as a complete recording.
- A bad sample or write failure leaves the recorded prefix for recovery and closes this writer. An invalid end time or an empty normal session cannot produce a success marker. A second close or late write fails. The caller must manage capture lifetime and bound any upstream queue.

The [replay tool](../analysis/README.md#replay-and-comparison) handles unit and attitude conversions. Genuine paired device measurements are still needed to verify direction, signs and uptime behavior. This test does not establish background collection on iOS.

## Export on explicit request

Call `SessionArchive.write(session:in:)` away from the UI thread, with the closed recording directory and a separate, app-private temporary parent. The caller must share only the returned file on user confirmation and remove it after sharing. The package uses [ZIPFoundation 0.9.21](https://github.com/weichsel/ZIPFoundation/tree/0.9.21) for DEFLATE and ZIP bookkeeping. SwiftPM locks the revision in `Package.resolved`.

- The original files remain private and unchanged. The projection rebuilds seven entries from an allowlist. It omits device uptime, actual dates, the original session ID, time anchors, absolute and native timestamps and extra fields. ZIP member dates are fixed. Each export has a fresh random ID. Motion and elapsed time can still be sensitive.
- The exporter requires final metadata, consistent counts and four channels with the same sequence and timing. It skips an entire frame if its measurement or receipt predates the start and reports that count. A malformed row or mismatched stream aborts the export. A non-successful terminal reason stays visible and prevents normal replay.
- The work directory holds the projected CSVs and ZIP, so allow enough free space for both. The operation checks cancellation between batches and during compression. Errors or cancellation before the final move discard the scratch directory. The caller can retry using the original recording. A process kill can leave temporary files for the OS or caller to clean up.

## Verify

With a Swift 6 compiler and Python 3.9 or later, run from the repository root.

```sh
swift build --package-path ios --scratch-path ios/build/swift -c release --product ArchiveChecks
python3 -B ios/Tests/check_archive.py --exporter ios/build/swift/release/ArchiveChecks
```

The test compiles the core and a synthetic recording harness into a temporary directory. It checks timing, clock changes, invalid frames, completion failures and periodic writes. Python creates a test ZIP and validates all four streams with both replay orders. A second harness simulates delayed writes, an absent source, sensor failures, interruption, stop races, queue saturation, late callbacks and the two-hour boundary. The export checks compare results across clock changes, exercise cancellation, process multiple buffers and match the relative ZIP to Python replay. Only generated test values enter CI. A separate macOS job checks the manifest and compiles the recording layer against the iOS Simulator SDK without signing. The SDK check does not establish sensor behavior, background support or hardware acceptance.
