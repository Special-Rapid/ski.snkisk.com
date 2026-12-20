[日本語](README-ja.md)

# Ski Motion

Ski Motion aims to turn real ski turns into rhythm practice on Android and iOS. The first increment is an **indoor Android motion logger**. It records available motion streams without network or location access and exports one ZIP per session.

## Try it

Use JDK 17, Android SDK 35 and Build Tools 35.0.0. Set ANDROID_HOME to your SDK directory.

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

On Android 8 or later, open Ski Motion while stationary. Use 記録条件を変更 to request 25, 50 (default) or 100 Hz and optionally describe how you carry the phone. Choose a recording mode, tap 記録を開始 and compare the measured rates with the request. They can vary by sensor and device.

- With 画面を消しても記録 enabled, allow notifications. End recording from the notification or app. Dismissing the notification on Android 14 or later also ends recording. The exercise service uses a partial wake lock, which increases battery use.
- With notifications off, start in screen-only mode. Leaving the screen interrupts the session.
- Both modes end automatically after two hours. Choose 記録を終了 to stop earlier, then ZIPを保存 in history. Keep exported files private. Uninstalling removes internal history.

In history, tap 区間を編集 on a completed session to label spans such as walking or standing still. Enter seconds from the start, leaving the end empty to include the exact recording end. The ZIP includes the edit history, including deleted labels.

[Android implementation and format](app/README.md) · [iOS Core Motion capture](ios/README.md) · [Project](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

Next steps include screen-off field validation, the iOS interface and export, and turn detection. The prototype does not score runs or support on-slope use.

[Check and replay motion logs](analysis/README.md) locally. Cross-platform comparisons use synthetic iOS data.
