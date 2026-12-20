[English](README.md)

# Ski Motion

実際のスキーのターンでリズム練習をする、Android・iOS向けのプロジェクトです。初回は**室内検証用のAndroidモーションロガー**です。通信や位置情報を使わず、利用できるセンサーを記録し、計測ごとにZIPで取り出せます。

## 試し方

JDK 17、Android SDK 35、Build Tools 35.0.0を用意し、ANDROID_HOMEにSDKの場所を指定します。

```sh
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

Android 8以降で、安全な場所に停止した状態でSki Motionを開きます。「記録を開始」で受信件数を確認し、「記録を終了」の後に履歴の「ZIPを保存」を選びます。画面を離れると記録は中断します。書き出したファイルは非公開で保管してください。アンインストールすると端末内の履歴は消えます。

[Androidの設計と保存形式](app/README.md) · [開発計画](https://github.com/users/Special-Rapid/projects/8) · [MIT](LICENSE)

今後は画面消灯中の実機検証、iOSでの収集とターン検出を進めます。滑走中の使用と採点は未対応です。

[記録の検証・再生ツール](analysis/README.md)で、取得頻度と受信の遅れを調べ、センサーごとにログを再生できます。iOSとの比較には合成データを使っています。
