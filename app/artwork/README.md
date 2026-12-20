# Mobile icon sources

[launcher.svg](launcher.svg) defines the shared twin peaks, carved track and recording dot. Its background spans 108 units. The SVG view box crops the central 72 for iPhone. The three foreground paths use absolute coordinates with flat fills. Keep the foreground inside the centered 66-unit circle so different [Android adaptive masks](https://developer.android.com/develop/ui/views/launch/icon_design_adaptive) can crop the background.

[recording.svg](recording.svg) supplies the independent, white 24 dp notification symbol. Keep its single path and even-odd fill. The recording service continues to use `drawable/ic_recording.xml`.

## Regenerate

From the repository root on macOS with Python 3.9+ and Swift with AppKit, run both commands. The second command also works on Linux without Swift.

```sh
python3 -B app/artwork/generate.py
python3 -B app/artwork/generate.py --check
```

- Android uses the generated resources in [res](../src/main/res). The launcher uses `mipmap-anydpi/ic_launcher.xml` with the background in `values/icon.xml`, the color foreground in `drawable/ic_peaks.xml` and the themed layer in `drawable/ic_peaks_mono.xml`. Android 8 is the minimum. Supporting an older OS would also need a legacy fallback.
- The [Apple asset catalog](../../ios/Phone/Assets.xcassets) uses one [1024 × 1024 icon](https://developer.apple.com/documentation/xcode/configuring-your-app-icon). The Swift renderer checks the masked area and writes an opaque sRGB PNG without rounded corners. AppKit rendering can vary between systems. Commit the reviewed source, generated resources and `launcher.sha256` together. The cross-platform check compares the SVG, renderer and PNG with this record, verifies RGB dimensions and checks the XML and catalog definitions.

Install the Android build and open it from the launcher. Check the color icon and themed layer under round and square masks at small sizes. Inspect the iPhone home screen after building the phone target. Keep the recording dot clear of the edge and the track visible. Recheck the notification during a screen-off recording.
