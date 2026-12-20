import SwiftUI

struct SavedSessionRow: View {
    let session: SavedSession
    let busy: Bool
    let preparing: Bool
    let request: () -> Void
    let cancel: () -> Void
    @Environment(\.colorScheme) private var scheme
    private var colors: PhonePalette { PhonePalette(scheme) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let date = session.date {
                Text(date.formatted(date: .abbreviated, time: .standard))
                    .font(.headline).accessibilityAddTraits(.isHeader)
            } else {
                Text("開始日時不明").font(.headline)
            }
            if let reason = session.reason, let rate = session.rate {
                Text(reason.title).font(.subheadline.weight(.semibold))
                    .foregroundStyle(reason.normal ? colors.teal : colors.warning)
                Text("\(clockText(session.seconds))  ·  \(rate) Hz  ·  \(session.frames) フレーム")
                    .font(.subheadline.monospacedDigit())
                if session.warnings > 0 {
                    Text("時刻に注意が必要なフレームが \(session.warnings) 件あります。")
                        .foregroundStyle(colors.warning)
                }
                if !session.canShare { Text("共有できるデータがありません。") }
            } else {
                Text("保存の完了を確認できないため共有できません。").foregroundStyle(colors.warning)
            }
            if preparing {
                HStack {
                    ProgressView()
                    Text("ZIPを作成中")
                }
                Button("作成を取り消す", action: cancel).frame(minHeight: 44)
            } else if session.canShare {
                Button(action: request) {
                    Label("ZIPを共有", systemImage: "square.and.arrow.up")
                        .font(.headline)
                        .frame(minHeight: 44)
                }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                    .accessibilityIdentifier("export")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 12)
    }
}
