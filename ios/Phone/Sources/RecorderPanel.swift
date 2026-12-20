import SwiftUI

extension SessionEnd {
    var title: String {
        switch self {
        case .stopped: return "記録を保存しました"
        case .timeLimit: return "2時間で自動終了しました"
        case .interrupted: return "画面を離れたため中断しました"
        case .overloaded: return "保存が追いつかず中断しました"
        case .lowStorage: return "空き容量が少ないため中断しました"
        case .error: return "センサーの記録に失敗しました"
        }
    }

    var normal: Bool { self == .stopped || self == .timeLimit }
}

func clockText(_ seconds: Double) -> String {
    let total = Int(max(0, seconds))
    return String(format: "%02d:%02d:%02d", total / 3600, total / 60 % 60, total % 60)
}

struct PhonePalette {
    let dark: Bool
    init(_ scheme: ColorScheme) { dark = scheme == .dark }
    var background: Color {
        dark ? Color(red: 0.04, green: 0.10, blue: 0.13) : Color(red: 0.96, green: 0.98, blue: 0.98)
    }
    var ink: Color {
        dark ? .white : Color(red: 0.05, green: 0.16, blue: 0.21)
    }
    var teal: Color {
        dark ? Color(red: 0.44, green: 0.88, blue: 0.81) : Color(red: 0, green: 0.37, blue: 0.35)
    }
    var warning: Color {
        dark ? Color(red: 1, green: 0.66, blue: 0.49) : Color(red: 0.71, green: 0.20, blue: 0.11)
    }
    var onAccent: Color { dark ? background : .white }
}

struct RecorderPanel: View {
    @ObservedObject var model: PhoneModel
    var history: () -> Void
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var typeSize
    private var colors: PhonePalette { PhonePalette(scheme) }
    private var idle: Bool { model.phase == .idle }

    private var status: String {
        guard model.available else { return "この端末では計測できません" }
        switch model.phase {
        case .idle:
            if model.startFailure == .lowStorage { return "空き容量を増やしてから記録を開始してください" }
            if model.startFailure != nil { return "記録を開始できませんでした" }
            guard let result = model.result else { return "記録できます" }
            return result.finalized ? result.reason.title : "保存を完了できませんでした"
        case .preparing: return "準備中"
        case .recording: return (model.progress?.accepted ?? 0) == 0 ? "センサーの応答待ち" : "記録中"
        case .finishing: return "保存中"
        }
    }

    private var attention: Bool {
        if !model.available || model.startFailure != nil { return true }
        guard let result = model.result else { return false }
        return !result.finalized || !result.reason.normal || result.timingWarnings > 0
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            ViewThatFits(in: .horizontal) {
                HStack { brand.fixedSize(); Spacer(); historyButton.fixedSize() }
                VStack(alignment: .leading) { brand; historyButton }
            }
            if model.simulated {
                Text("自動テスト用の合成データ").font(.headline).foregroundStyle(colors.warning)
            }
            VStack(spacing: 10) {
                Label(status, systemImage: attention ? "exclamationmark.triangle.fill" :
                        (idle ? "checkmark.circle.fill" : "record.circle"))
                    .font(.headline)
                    .multilineTextAlignment(.center)
                    .foregroundStyle(attention || !idle ? colors.warning : colors.teal)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(status)
                    .accessibilityIdentifier("status")
                Text(clockText(model.progress?.elapsed ?? model.result?.elapsed ?? 0))
                    .font(.system(size: 59, weight: .semibold, design: .rounded))
                    .monospacedDigit().lineLimit(1).minimumScaleFactor(0.5)
                    .accessibilityLabel("経過時間")
                    .accessibilityValue(clockText(model.progress?.elapsed ?? model.result?.elapsed ?? 0))
                if let result = model.result {
                    Text(result.finalized ? "\(result.frames) フレームを保存" : "履歴で状態を確認してください")
                        .font(.subheadline.bold())
                    if result.timingWarnings > 0 {
                        Text("時刻に注意が必要なフレームが \(result.timingWarnings) 件あります。")
                            .font(.subheadline).foregroundStyle(colors.warning)
                    }
                } else {
                    HStack(spacing: 0) {
                        metric("受付済み", (model.progress?.accepted ?? 0).formatted())
                        Divider()
                        metric("保存待ち", (model.progress?.pending ?? 0).formatted())
                    }.fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            Divider()
            if idle {
                rates
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    Text("記録頻度").font(.headline)
                    HStack(spacing: 0) {
                        metric("設定", "\(model.rate) Hz")
                        Divider()
                        metric("平均受付数", average)
                    }.fixedSize(horizontal: false, vertical: true)
                    Text("開始からの1秒あたりの平均です。").font(.subheadline)
                }
            }
            VStack(alignment: .leading, spacing: 15) {
                Button {
                    if idle { model.start() } else { model.stop() }
                } label: {
                    Label(idle ? "記録を開始" : (model.phase == .finishing ? "保存中" : "記録を終了"),
                          systemImage: idle ? "record.circle" : "stop.fill")
                        .font(.title3.bold())
                        .frame(maxWidth: .infinity, minHeight: 58)
                        .foregroundStyle(colors.onAccent)
                        .background(idle ? colors.teal : colors.warning, in: RoundedRectangle(cornerRadius: 15))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("capture")
                .disabled(!model.available || model.phase == .finishing)
                Text(model.available
                     ? "室内で停止中に操作してください。画面を消すかアプリを離れると中断します。最長2時間です。"
                     : "モーションセンサーが必要です。保存済みの記録は履歴から確認できます。")
                    .font(.subheadline).lineSpacing(3)
            }
        }
        .foregroundStyle(colors.ink)
        .padding(.horizontal, 22)
        .padding(.vertical, 20)
        .background(colors.background)
    }

    private var average: String {
        guard let progress = model.progress, progress.elapsed >= 1 else { return "計測中" }
        return String(format: "%.1f", Double(progress.accepted) / progress.elapsed)
    }

    private var rates: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("記録頻度").font(.headline).accessibilityAddTraits(.isHeader)
            let layout = typeSize.isAccessibilitySize ?
                AnyLayout(VStackLayout(spacing: 6)) : AnyLayout(HStackLayout(spacing: 6))
            layout {
                ForEach([25, 50, 100], id: \.self) { rate in
                    let selected = model.rate == rate
                    Button { model.select(rate) } label: {
                        Text("\(rate) Hz")
                            .font(.body.weight(.semibold))
                            .padding(.vertical, 7)
                            .frame(maxWidth: .infinity, minHeight: 46)
                            .background(selected ? colors.teal : colors.teal.opacity(0.09),
                                        in: RoundedRectangle(cornerRadius: 10))
                            .foregroundStyle(selected ? colors.onAccent : colors.teal)
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                    .accessibilityIdentifier("rate-\(rate)")
                    .disabled(!idle || !model.available)
                }
            }
            Text("実際の頻度は端末の状態で変わります。")
                .font(.subheadline)
        }
    }

    private var brand: some View {
        Text("Ski Motion").font(.title.bold()).accessibilityAddTraits(.isHeader)
    }

    private var historyButton: some View {
        Button(action: history) {
            Label("履歴", systemImage: "clock.arrow.circlepath")
                .font(.headline).frame(minHeight: 44)
        }
        .buttonStyle(.plain).foregroundStyle(colors.teal)
        .disabled(!idle)
        .accessibilityIdentifier("history")
    }

    private func metric(_ name: String, _ value: String) -> some View {
        VStack(spacing: 3) {
            Text(name).font(.subheadline)
            Text(value).font(.title2.bold().monospacedDigit())
                .lineLimit(1).minimumScaleFactor(0.55)
        }.frame(maxWidth: .infinity).accessibilityElement(children: .combine)
    }
}
