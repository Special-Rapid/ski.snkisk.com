[日本語](README-ja.md)

# Ski Motion

Ski Motion aims to turn real ski turns into rhythm practice on Android and iOS. The first increment is an **indoor Android motion logger**. It records available motion streams without network or location access and exports one ZIP per session.

## Try it

Use JDK 17, Android SDK 35 and Build Tools 35.0.0. Set ANDROID_HOME to your SDK directory.

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

On Android 8 or later, open Ski Motion while stationary. Tap 記録を開始, check sample counts, tap 記録を終了 and choose ZIPを保存 in history. Leaving the foreground interrupts recording. Keep exported files private. Uninstalling removes internal history.

[Android implementation and format](app/README.md) · [Project](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

Next steps include screen-off field validation, iOS collection and turn detection. The prototype does not score runs or support on-slope use.

[Check and replay motion logs](analysis/README.md) locally. Cross-platform comparisons use synthetic iOS data.
