[日本語](README-ja.md)

# Ski Motion

Ski Motion aims to turn real ski turns into rhythm practice on Android and iOS. The **indoor motion loggers** work offline and store data on the device. Both apps let you export one ZIP per session. GPS is optional on Android and stays off by default.

## Android

Use JDK 17, Android SDK 35 and Build Tools 35.0.0. Set ANDROID_HOME to your SDK directory.

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

On Android 8 or later, open Ski Motion while stationary. Use 記録条件を変更 to request 25, 50 (default) or 100 Hz and optionally describe how you carry the phone. Eight motion channels are selected by default. Under 追加のセンサー you can also request uncalibrated acceleration, gyroscope, magnetic field and the geomagnetic rotation vector. Selected channels are included in the standard ZIP. Scroll to 記録するセンサー and keep at least one available sensor checked.

Before recording, tap センサーを確認 then 5秒間試す. Keep the phone still to check each selected sensor's latest values and measured rate. This five-second test does not use GPS or save a session.

Choose a recording mode, tap 記録を開始 and compare the measured rates with the request. They can vary by sensor and device.

- With 画面を消しても記録 enabled, allow notifications. End recording from the notification or app. Dismissing the notification on Android 14 or later also ends recording. The exercise service uses a partial wake lock, which increases battery use.
- With notifications off, start in screen-only mode. Leaving the screen interrupts the session.
- When stationary, tap 一時停止 to suspend sensors and any selected GPS. While paused, choose 25, 50 or 100 Hz for the next interval and tap 記録を再開 to continue. Ending while paused discards an unused choice. An active GPS subscription resumes only if still permitted and available. You can also end while paused. See 記録品質を見る for pause duration and measurement rates.
- The app will not start a recording below 128 MiB of free space. If it detects less than 64 MiB while recording, it interrupts the session. Check history to see what was saved.
- Both modes have a two-hour limit from the start, including pauses. If the phone sleeps while paused, the app checks the limit on wake. Choose 記録を終了 to stop earlier, then ZIPを保存 in history. Keep exported files private. Uninstalling removes internal history.

To add speed and direction of travel to one recording, enable 速度と移動方向も記録, review the explanation and allow precise location. Motion recording works without it. GPS uses more battery and can continue while the screen is off. The app does not save latitude or longitude. For each export, choose 標準で保存 to omit the GPS files or GPSも追加 to include them. A saved copy may reveal movement patterns. Your document provider may sync it.

In history, tap メモを追加 on a completed recording to add a title and notes. Only the title appears in the list. Neither field is included in a ZIP. Both are stored on this device and removed on uninstall.

In history, tap 区間を編集 on a completed session to label spans such as walking or standing still. Enter seconds from the start, leaving the end empty to include the exact recording end. The ZIP includes the edit history, including deleted labels.

## iPhone

Open [SkiMotion.xcodeproj](ios/Phone/SkiMotion.xcodeproj) with Xcode 16 or later. Select the SkiMotion scheme and an iPhone running iOS 16 or later. A physical device needs signing and Core Motion support. The simulator can display history without sensors.

While stationary indoors, choose 25, 50 (default) or 100 Hz. Tap 記録を開始 and keep the screen active. Locking the screen or switching apps interrupts recording. Tap 記録を終了 to stop before the two-hour limit. Open 履歴 and choose 記録品質を見る to inspect the measured rate, long intervals and receipt delays. Choose ZIPを共有 to export. The ZIP contains motion and elapsed time. Share it only with trusted recipients.

## Development

[Android implementation and format](app/README.md) · [iOS capture and export](ios/README.md) · [Project](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

Next steps include Android screen-off tests on real phones, paired iPhone recordings and turn detection. The prototype does not score runs or support on-slope use.

[Check and replay motion logs](analysis/README.md) locally. Cross-platform comparisons use synthetic iOS data.
