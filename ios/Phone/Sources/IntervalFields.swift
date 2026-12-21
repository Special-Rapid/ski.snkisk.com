import SkiMotionArchive
import SwiftUI

extension IntervalKind {
    var label: String {
        switch self {
        case .stopped: return "停止"
        case .walking: return "歩行"
        case .preparation: return "準備"
        case .skiing: return "滑走"
        case .longTurns: return "大回り"
        case .mediumTurns: return "中回り"
        case .shortTurns: return "小回り"
        case .lift: return "リフト"
        case .transit: return "移動"
        case .handling: return "端末の出し入れ"
        case .unknown: return "不明"
        }
    }
}

extension IntervalConfidence {
    var label: String {
        switch self {
        case .unknown: return "未指定"
        case .low: return "低い"
        case .medium: return "中程度"
        case .high: return "高い"
        }
    }
}

struct IntervalDraft: Equatable {
    var start, end: String
    var kind: IntervalKind
    var confidence: IntervalConfidence
    var memo: String

    init(value: ReportedInterval?, duration: Int64) {
        start = ReportedInterval.seconds(value?.startNs ?? 0)
        end = ReportedInterval.seconds(value?.endNs ?? duration)
        kind = value?.kind ?? .unknown
        confidence = value?.confidence ?? .unknown
        memo = value?.memo ?? ""
    }

    func issue(_ duration: Int64) -> String? {
        guard let a = ReportedInterval.parse(start), let b = ReportedInterval.parse(end)
        else { return "秒数を半角で入力してください。小数は9桁までです。" }
        if b > duration || a > duration { return "記録の長さを超えています。" }
        if b <= a { return "終了は開始より後にしてください。" }
        if memo.utf16.count > 256 { return "備考を256文字以内にしてください。" }
        return nil
    }

    func report(_ duration: Int64) -> ReportedInterval? {
        guard issue(duration) == nil, let a = ReportedInterval.parse(start),
              let b = ReportedInterval.parse(end) else { return nil }
        return ReportedInterval(startNs: a, endNs: b, kind: kind, confidence: confidence,
                                memo: memo.trimmingCharacters(in: .whitespacesAndNewlines))
    }
}

struct IntervalFields: View {
    @Binding var draft: IntervalDraft
    let duration: Int64
    let markers: [Int64]?
    @Environment(\.colorScheme) private var scheme

    private func endpoint(_ name: String, _ key: String, _ text: Binding<String>, boundary: Int64) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("\(name)（秒）").font(.headline)
            TextField("経過秒数", text: text)
                #if os(iOS)
                .keyboardType(.decimalPad)
                #endif
                .monospacedDigit().accessibilityLabel("\(name)の経過秒数")
                .accessibilityIdentifier(key)
                .padding(12).frame(minHeight: 48).background(Color.primary.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            if let markers, !markers.isEmpty {
                Menu {
                    Button(boundary == 0 ? "記録の先頭" : "記録の末尾") {
                        text.wrappedValue = ReportedInterval.seconds(boundary)
                    }
                    ForEach(markers.indices, id: \.self) { i in
                        Button("目印 \(i + 1)　\(markerTime(markers[i]))") {
                            text.wrappedValue = ReportedInterval.seconds(markers[i])
                        }
                    }
                } label: {
                    Label("\(name)を目印から選ぶ", systemImage: "flag")
                        .frame(minHeight: 44)
                }
                .accessibilityIdentifier(key + "Mark")
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("記録の長さ　\(ReportedInterval.seconds(duration)) 秒")
                .monospacedDigit().font(.headline)
            Text("記録開始からの秒数を指定します。終了時点は区間に含みません。")
                .font(.subheadline)
            if markers == nil {
                Text("目印を読めないため、秒数を入力してください。")
                    .foregroundStyle(PhonePalette(scheme).warning)
            }
            endpoint("開始", "intervalStart", $draft.start, boundary: 0)
            endpoint("終了", "intervalEnd", $draft.end, boundary: duration)
            Text("種類").font(.headline)
            Picker("種類", selection: $draft.kind) {
                ForEach(IntervalKind.allCases, id: \.self) { Text($0.label).tag($0) }
            }
            .pickerStyle(.menu).labelsHidden().frame(minHeight: 44).accessibilityIdentifier("intervalKind")
            Text("確信度").font(.headline)
            Picker("確信度", selection: $draft.confidence) {
                ForEach(IntervalConfidence.allCases, id: \.self) { Text($0.label).tag($0) }
            }
            .pickerStyle(.menu).labelsHidden().frame(minHeight: 44)
            Text("備考（任意）").font(.headline)
            TextField("例　途中で板を外した", text: $draft.memo, axis: .vertical)
                .accessibilityLabel("区間の備考").accessibilityIdentifier("intervalMemo")
                .lineLimit(2...8).padding(12).frame(minHeight: 68, alignment: .topLeading)
                .background(Color.primary.opacity(0.06)).clipShape(RoundedRectangle(cornerRadius: 10))
            Text("256文字まで。絵文字などは複数文字として数えます。").font(.footnote)
            if let issue = draft.issue(duration) {
                Text(issue).foregroundStyle(PhonePalette(scheme).warning).fontWeight(.medium)
            }
            Text("区間と備考はこの端末だけに保存します。区間を削除しても、記録全体を消すまで変更履歴に残ります。")
                .font(.subheadline)
        }
    }
}
