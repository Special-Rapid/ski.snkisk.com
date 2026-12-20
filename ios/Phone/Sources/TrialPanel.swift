import SwiftUI

struct TrialSheet: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        NavigationStack {
            ScrollView {
                TrialPanel(model: model)
            }
            .background(PhonePalette(scheme).background)
            .navigationTitle("センサーの確認")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("閉じる") {
                        model.stopTrial()
                        dismiss()
                    }.accessibilityIdentifier("closeTrial")
                }
            }
        }
        .tint(PhonePalette(scheme).teal)
        .interactiveDismissDisabled(model.testing)
        .onDisappear { model.stopTrial() }
    }
}

struct TrialPanel: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 18) {
            Text("設定 \(model.rate) Hz").font(.title2.bold())
            Text("室内で端末を平らな場所に置き、5秒間動かさないでください。履歴には残りません。")
            if model.testing {
                let progress = model.trialProgress
                VStack(alignment: .leading, spacing: 8) {
                    Text("受信を確認中　あと\(progress.remaining)秒").font(.headline)
                        .accessibilityIdentifier("trialRunning")
                    HStack(spacing: 5) {
                        ForEach(0..<5) { index in
                            Capsule().fill(colors.teal.opacity(index < 5 - progress.remaining ? 1 : 0.2))
                                .frame(height: 6)
                        }
                    }.accessibilityHidden(true)
                    Text("受信 \(progress.count) 件").font(.subheadline.monospacedDigit())
                }
            }
            if let result = model.trialResult {
                TrialDetails(result: result)
            }
            Button {
                if model.testing { model.stopTrial() } else { model.startTrial() }
            } label: {
                Text(model.testing ? "確認を中止" : model.trialResult == nil ? "5秒間試す" : "もう一度試す")
                    .font(.headline).foregroundStyle(colors.onAccent)
                    .frame(maxWidth: .infinity, minHeight: 54)
                    .background(model.testing ? colors.warning : colors.teal,
                                in: RoundedRectangle(cornerRadius: 14))
            }
            .buttonStyle(.plain).accessibilityIdentifier("runTrial")
            Text("姿勢・回転速度・重力・重力を除いた加速度をまとめて受信します。")
                .font(.subheadline)
        }
        .foregroundStyle(colors.ink)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(22).background(colors.background)
    }
}

struct TrialDetails: View {
    let result: TrialResult
    @Environment(\.colorScheme) private var scheme

    private var title: String {
        switch result.outcome {
        case .failed: return "受信中にエラーが発生しました"
        case .interrupted: return "画面を離れたため中断しました"
        case .stopped: return "確認を中止しました"
        case .elapsed:
            let w = result.window
            if w.frames == 0 { return "データを受信できませんでした" }
            if w.frames == 1 { return "受信は1件だけでした" }
            if w.timingFault { return "測定時刻または受信時刻を確認してください" }
            if w.invalidValues { return "値を読み取れないデータがありました" }
            if w.lostSignal { return "途中で受信が途切れました" }
            if w.gaps > 0 { return "測定の間隔が空きました" }
            if w.motion == nil { return "参考値の計算に必要なデータが不足しています" }
            return "5秒間の確認が終わりました"
        }
    }

    var body: some View {
        let w = result.window
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            Text(title).font(.headline)
                .foregroundStyle(result.outcome == .elapsed && w.motion != nil && w.gaps == 0
                                 ? colors.teal : colors.warning)
                .accessibilityIdentifier("trialResult")
            Text("受信 \(w.frames) 件").accessibilityIdentifier("trialCount")
            if let hz = w.measuredHz {
                Text("実測 \(format(hz, 1)) Hz").accessibilityIdentifier("trialHz")
            }
            if w.gaps > 0 { Text("250 msを超える測定間隔が \(w.gaps) 回ありました。") }
            if result.outcome == .elapsed, let motion = w.motion {
                Divider()
                Text("後半4秒の参考値").font(.headline)
                Text("重力の大きさ（平均） \(format(motion.gravityG)) g")
                Text("回転速度（RMS） \(format(motion.rateRMS)) rad/s")
                Text("回転速度（最大） \(format(motion.ratePeak)) rad/s")
                Text("重力を除いた加速度（RMS） \(format(motion.accelerationRMSG)) g")
                Text("RMSは動きの大きさの目安です。センサーの校正や滑走の判断には使えません。")
                    .font(.footnote)
            }
            Divider()
        }
        .font(.subheadline.monospacedDigit())
        .fixedSize(horizontal: false, vertical: true)
    }

    private func format(_ value: Double, _ digits: Int = 3) -> String {
        String(format: "%.*f", digits, value)
    }
}
