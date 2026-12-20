[English](README.md)

# Ski Motion

実際のスキーのターンでリズム練習をする、Android・iOS向けのプロジェクトです。初回は**室内検証用のAndroidモーションロガー**です。通信や位置情報を使わず、利用できるセンサーを記録し、計測ごとにZIPで取り出せます。

## 試し方

JDK 17、Android SDK 35、Build Tools 35.0.0を用意し、ANDROID_HOMEにSDKの場所を指定します。

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

Android 8以降の端末で、安全な場所に停止してからSki Motionを開きます。記録方法を選び、「記録を開始」を押して受信件数を確認してください。

- 「画面を消しても記録」を使う場合は、通知を許可してください。通知とアプリの両方から終了できます。Android 14以降では、通知を消すと記録も終了します。消灯中も処理を続けるため、電池の消費が増えます。
- 通知がオフでも、画面を表示している間は記録できます。画面を離れると記録は中断します。
- どちらの方法でも2時間で自動終了します。早く終了するには「記録を終了」を押し、履歴から「ZIPを保存」を選んでください。書き出したファイルは非公開で保管してください。アンインストールすると端末内の履歴は消えます。

[Androidの設計と保存形式](app/README.md) · [iOSの保存処理](ios/README.md) · [開発計画](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

今後は画面消灯中の実機検証、iOSでの収集とターン検出を進めます。滑走中の使用と採点は未対応です。

[記録の検証・再生ツール](analysis/README.md)で、取得頻度と受信の遅れを調べ、センサーごとにログを再生できます。iOSとの比較には合成データを使っています。
