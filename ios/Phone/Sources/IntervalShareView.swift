import SkiMotionArchive
import SwiftUI

struct IntervalShareView: View {
    let plan: IntervalSharePlan
    let confirm, cancel: () -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        LazyVStack(alignment: .leading, spacing: 14) {
            Text("動きと区間の共有").font(.title2.bold()).accessibilityAddTraits(.isHeader)
            if let date = plan.session.date {
                Text(date.formatted(date: .abbreviated, time: .standard)).font(.headline)
            }
            Text("記録全体の姿勢、重力、加速度（重力を除く）、角速度と経過時間を含みます。")
            Text("元の記録は各 \(plan.session.frames) 件です。開始前の測定は除きます。")
                .monospacedDigit()
            Text("日時、メモ、備考、目印、変更履歴、追加の測定は含みません。")
                .accessibilityIdentifier("reportExclusions")
            Text("動きや区間から行動が推測できます。共有先を確認してください。")
                .foregroundStyle(PhonePalette(scheme).warning)
            Button("キャンセル", action: cancel)
                .frame(minHeight: 44).accessibilityIdentifier("cancelReports")
            Divider()
            Text("共有する区間 \(plan.intervals.count) 件")
                .font(.headline).accessibilityAddTraits(.isHeader)
            ForEach(plan.intervals.indices, id: \.self) { index in
                let interval = plan.intervals[index]
                VStack(alignment: .leading, spacing: 5) {
                    Text(interval.kind.label).fontWeight(.semibold)
                    Text("\(ReportedInterval.seconds(interval.startNs)) 秒 〜 \(ReportedInterval.seconds(interval.endNs)) 秒")
                        .monospacedDigit()
                    Text("確信度　\(interval.confidence.label)").font(.subheadline)
                }.accessibilityElement(children: .combine)
                Divider()
            }
            Button(action: confirm) {
                Label("区間付きZIPを作成", systemImage: "square.and.arrow.up")
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.borderedProminent)
            .accessibilityIdentifier("confirmReports")
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
