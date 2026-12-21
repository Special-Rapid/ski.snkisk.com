import SwiftUI

func markerTime(_ ns: Int64) -> String {
    let ms = ns / 1_000_000
    return String(format: "%02lld:%02lld:%02lld.%03lld", ms / 3_600_000,
                  ms / 60_000 % 60, ms / 1000 % 60, ms % 1000)
}

struct MarkerFeedback: View {
    let progress: MarkerProgress
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let latest = progress.latestNs {
                Text("目印 \(progress.count) 件　直近 \(markerTime(latest))")
                    .fontWeight(.medium).monospacedDigit().accessibilityIdentifier("markerSaved")
            }
            if progress.pending {
                Text("目印を保存中…")
            } else if progress.failed {
                Text("直前の目印を保存できませんでした。")
                    .foregroundStyle(PhonePalette(scheme).warning)
            } else if progress.count == SessionMarkers.limit {
                Text("目印が上限の \(SessionMarkers.limit) 件に達しました。")
            }
        }
        .font(.subheadline)
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct MarkerControl: View {
    let progress: MarkerProgress
    let ready: Bool
    let mark: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button(action: mark) {
                Label("目印を付ける", systemImage: "flag")
                    .font(.headline).frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
            .disabled(!ready || !progress.available)
            .accessibilityIdentifier("mark")
            .accessibilityHint("安全な場所で停止中に押すと、経過時間をこの端末に残します。")
            MarkerFeedback(progress: progress)
            Text("安全な場所で停止中に押してください。開始からの時間をこの端末だけに残します。")
                .font(.footnote).fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct MarkerList: View {
    let times: [Int64]?
    @Environment(\.colorScheme) private var scheme
    @State var expanded = false
    @State var page = 0
    private let size = 8

    var body: some View {
        if let times {
            if !times.isEmpty {
                Button {
                    expanded.toggle()
                    page = 0
                } label: {
                    Label("目印 \(times.count) 件", systemImage: expanded ? "chevron.up" : "flag")
                        .frame(minHeight: 44)
                }
                .accessibilityIdentifier("savedMarkers")
                .accessibilityValue(expanded ? "展開中" : "折りたたみ中")
                if expanded {
                    let start = max(0, min(page, (times.count - 1) / size)) * size
                    let end = min(times.count, start + size)
                    VStack(alignment: .leading, spacing: 6) {
                        Text("開始からの時間です。目印はZIPには含みません。")
                            .fixedSize(horizontal: false, vertical: true)
                        ForEach(start..<end, id: \.self) { index in
                            Text("目印 \(index + 1)　\(markerTime(times[index]))")
                                .monospacedDigit().accessibilityIdentifier("marker-\(index)")
                        }
                        if times.count > size {
                            HStack(spacing: 20) {
                                Button("前へ") { page -= 1 }.disabled(start == 0)
                                Text("\(start + 1)–\(end) / \(times.count)").monospacedDigit()
                                Button("次へ") { page += 1 }.disabled(end == times.count)
                            }.buttonStyle(.bordered).controlSize(.large)
                        }
                    }
                    .font(.subheadline)
                }
            }
        } else {
            Text("目印を読み取れませんでした。").font(.subheadline)
                .foregroundStyle(PhonePalette(scheme).warning)
        }
    }
}
