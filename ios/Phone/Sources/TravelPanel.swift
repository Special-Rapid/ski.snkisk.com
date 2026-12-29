import SkiMotionArchive
import SwiftUI

extension TravelStatus {
    var message: String {
        switch self {
        case .waiting: "測位を待っています"
        case .receiving: "測定中"
        case .finished: "保存しました"
        case .notStarted: "測定を開始していません"
        case .silent: "最近の有効な測定値がありません"
        case .notAuthorized: "位置情報を利用できません"
        case .reducedAccuracy: "正確な位置情報がオフです"
        case .unavailable: "測位を利用できません"
        case .sensorError: "測位エラーで停止しました"
        case .overloaded: "保存が追いつかず停止しました"
        case .lowStorage: "空き容量が減ったため停止しました"
        case .writeFailed: "保存を確認できません"
        case .clockChanged: "端末の時計がずれたため停止しました"
        case .limitReached: "件数の上限で停止しました"
        }
    }
    var needsAttention: Bool { self != .waiting && self != .receiving && self != .finished }
}

struct TravelOption: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.colorScheme) private var scheme
    private var palette: PhonePalette { PhonePalette(scheme) }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if model.travelAccess == .authorized {
                Button {
                    model.chooseTravel(!model.selectedTravel)
                } label: {
                    Label("速度と進行方向", systemImage: model.selectedTravel ? "checkmark.square.fill" : "square")
                        .font(.headline).multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                }
                .buttonStyle(.plain).foregroundStyle(palette.teal)
                .accessibilityAddTraits(model.selectedTravel ? .isSelected : [])
                .accessibilityValue(model.selectedTravel ? "オン" : "オフ")
                .accessibilityIdentifier("travelOption")
            } else {
                Text("速度と進行方向").font(.headline).padding(.top, 6)
            }
            if model.checking == .travel {
                HStack {
                    ProgressView()
                    Text("位置情報の許可を確認中")
                }
                action("確認を取り消す", id: "cancelTravel", perform: model.cancelAccess)
            } else {
                explanation
            }
        }
        .font(.subheadline).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var explanation: some View {
        switch model.travelAccess {
        case .authorized, .undecided:
            Text("正確な位置情報を使って速度と進行方向を測ります。緯度と経度は保存しません。")
            Text("電池の消費が増えます。測定値から移動の様子がわかることがあります。")
                .foregroundStyle(model.selectedTravel ? palette.warning : palette.ink)
                .accessibilityIdentifier("travelNotice")
            if model.travelAccess == .undecided {
                Text(model.travelTimedOut ? "許可を確認できませんでした。ほかの測定を使えます。" :
                     "許可したあと、記録ごとにオンにしてください。")
                action("位置情報の許可を確認", id: "travelAccess", perform: model.requestTravel)
            }
        case .denied:
            Text("位置情報はオフです。使う場合は設定でアプリの使用中のみ許可してください。")
        case .reducedAccuracy:
            Text("概算の位置情報では測りません。使う場合は設定で「正確な位置情報」をオンにしてください。")
        case .restricted:
            Text("端末の制限で位置情報を使えません。")
        case .unavailable:
            Text("この端末では測位を使えません。")
        }
    }

    private func action(_ title: String, id: String, perform: @escaping () -> Void) -> some View {
        Button(title, action: perform)
            .font(.headline).frame(minHeight: 44).multilineTextAlignment(.leading)
            .buttonStyle(.plain).foregroundStyle(palette.teal).accessibilityIdentifier(id)
    }
}

struct TravelState: View {
    let status: TravelStatus
    let live: Bool
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = PhonePalette(scheme)
        Text("速度と進行方向　\(status.message)")
            .font(.subheadline).foregroundStyle(status.needsAttention ? palette.warning : palette.ink)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier(live ? "travelLive" : "travelResult")
    }
}

struct SavedTravel: View {
    let summary: TravelSummary?
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 3) {
            if let summary {
                Text("速度と進行方向　\(summary.status.message)")
                    .foregroundStyle(summary.status.needsAttention ? palette.warning : palette.ink)
                if summary.rows > 0 {
                    Text("有効な速度 \(summary.speeds) 件、進行方向 \(summary.courses) 件").monospacedDigit()
                    if summary.held > 0 {
                        Text("時刻を確認できず保留した測定が \(summary.held) 件あります。")
                            .foregroundStyle(palette.warning)
                    }
                    Text("通常のZIPに速度と進行方向は含まれません。")
                }
            } else {
                Text("速度と進行方向の保存を確認できません。").foregroundStyle(palette.warning)
            }
        }.font(.subheadline).fixedSize(horizontal: false, vertical: true)
    }
}
