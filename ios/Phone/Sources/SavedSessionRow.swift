import SwiftUI

struct SavedSessionRow: View {
    let session: SavedSession
    let busy: Bool
    let preparing: Bool
    let request: () -> Void
    let cancel: () -> Void
    var note: SessionNote? = nil
    var editNote: (() -> Void)? = nil
    var requestAcceleration: (() -> Void)? = nil
    var preparingAcceleration = false
    var inspect: (() -> Void)? = nil
    var inspecting = false
    @State private var showingQuality = false
    @Environment(\.colorScheme) private var scheme
    private var colors: PhonePalette { PhonePalette(scheme) }

    @ViewBuilder private var accelerationDetails: some View {
        if let extra = session.acceleration {
            let timing = extra.timing
            VStack(alignment: .leading, spacing: 3) {
                Text("追加の加速度　\(extra.status.label)").fontWeight(.semibold)
                    .foregroundStyle(extra.status.failed ? colors.warning : colors.ink)
                if timing.frames > 0 {
                    let hz = timing.measuredHz.map { String(format: "%.1f Hz", $0) } ?? "算出不可"
                    Text("\(timing.frames) 件　実測 \(hz)").monospacedDigit()
                    if timing.warnings > 0 {
                        Text("時刻に注意が必要な測定が \(timing.warnings) 件あります。").foregroundStyle(colors.warning)
                    }
                }
                if session.reason?.normal != true {
                    Text("通常の記録が完了しなかったため、追加分は共有できません。")
                } else if !session.canShareAcceleration {
                    Text("追加の加速度は共有できません。")
                }
            }
            .font(.subheadline)
        } else {
            Text("追加の加速度の保存を確認できません。").font(.subheadline).foregroundStyle(colors.warning)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let title = note?.text.title, !title.isEmpty {
                Text(verbatim: title).font(.title3.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("noteHeading")
            }
            if let date = session.date {
                Text(date.formatted(date: .abbreviated, time: .standard))
                    .font(.headline).accessibilityAddTraits(.isHeader)
            } else {
                Text("開始日時不明").font(.headline)
            }
            if let reason = session.reason, let rate = session.rate {
                Text(reason.title).font(.subheadline.weight(.semibold))
                    .foregroundStyle(reason.normal ? colors.teal : colors.warning)
                Text("\(clockText(session.seconds))  ·  設定 \(rate) Hz  ·  \(session.frames) フレーム")
                    .font(.subheadline.monospacedDigit())
                if let placement = session.placement {
                    let summary = placement.summary
                    Text("収納方法　\(summary.isEmpty ? "未指定" : summary)")
                        .font(.subheadline).accessibilityIdentifier("savedPlacement")
                } else {
                    Text("収納方法　記録なし").font(.subheadline)
                }
                let app = session.recordingApp
                Text("アプリ \(app.version ?? "記録なし")　ビルド \(app.build ?? "記録なし")")
                    .font(.subheadline.monospacedDigit()).accessibilityIdentifier("recordingApp")
                if session.warnings > 0 {
                    Text("時刻に注意が必要なフレームが \(session.warnings) 件あります。")
                        .foregroundStyle(colors.warning)
                }
                if let timing = session.timing, let shifts = session.clockShifts, session.frames > 0 {
                    let hz = timing.measuredHz.map { String(format: "%.1f Hz", $0) } ?? "算出不可"
                    Text(timing.frames > 1 ? "実測 \(hz)　250 ms超 \(timing.gaps) 回" : "実測頻度は2件以上で算出します。")
                        .font(.subheadline.monospacedDigit())
                        .accessibilityIdentifier("measuredRate")
                    if shifts > 0 {
                        Text("端末の時計にずれがあります。").foregroundStyle(colors.warning)
                    }
                    Button {
                        showingQuality.toggle()
                    } label: {
                        Label(showingQuality ? "記録品質を閉じる" : "記録品質を見る",
                              systemImage: showingQuality ? "chevron.up" : "chevron.down")
                            .font(.headline).frame(minHeight: 44)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal)
                        .accessibilityIdentifier("timing")
                    if showingQuality {
                        TimingDetails(timing: timing, shifts: shifts)
                    }
                } else if session.frames > 0 {
                    Text("時刻の詳細は確認できません。").font(.subheadline)
                }
                if session.requestedAcceleration {
                    accelerationDetails
                }
                if !session.canShare { Text("共有できるデータがありません。") }
            } else {
                Text("保存の完了を確認できないため共有できません。").foregroundStyle(colors.warning)
            }
            if session.canEditNote, let editNote {
                if let note {
                    Button(action: editNote) {
                        Label(note.text == NoteText() ? "メモを追加" : "メモを編集", systemImage: "square.and.pencil")
                            .font(.headline).frame(minHeight: 44)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                        .accessibilityIdentifier("editNote")
                } else {
                    Text("メモを読み込めませんでした。").foregroundStyle(colors.warning)
                }
            }
            if preparing {
                HStack {
                    ProgressView()
                    Text(preparingAcceleration ? "加速度のZIPを作成中" : "ZIPを作成中")
                }
                Button("作成を取り消す", action: cancel).frame(minHeight: 44)
            } else if session.canShare {
                Button(action: request) {
                    Label("ZIPを共有", systemImage: "square.and.arrow.up")
                        .font(.headline)
                        .frame(minHeight: 44)
                }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                    .accessibilityIdentifier("export")
                if session.canShareAcceleration, let requestAcceleration {
                    Button(action: requestAcceleration) {
                        Label("追加の加速度だけを共有", systemImage: "waveform.path.ecg")
                            .font(.headline).frame(minHeight: 44)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                        .accessibilityIdentifier("exportAcceleration")
                }
            }
            if session.date != nil, let inspect {
                Button(action: inspect) {
                    Label(inspecting ? "容量を確認中…" : "容量と削除", systemImage: "internaldrive")
                        .font(.headline).frame(minHeight: 44)
                }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                    .accessibilityIdentifier("inspectRecording")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 12)
    }
}

struct TimingDetails: View {
    let timing: FrameTiming
    let shifts: Int
    @Environment(\.colorScheme) private var scheme

    private func duration(_ ns: Int64?) -> String {
        guard let ns else { return "算出不可" }
        return String(format: "%.2f ms", Double(ns) / 1e6)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("4種類のデータに共通の測定時刻です。")
                .accessibilityIdentifier("timingDetails")
            Text("最大測定間隔　\(duration(timing.maxIntervalNs))")
            Text("測定時刻の逆転 \(timing.reversals) 回　重複 \(timing.duplicates) 回")
            Text("最大受信遅延　\(duration(timing.maxDelayNs))")
            if timing.earlyReceipts > 0 {
                Text("測定より早い受信 \(timing.earlyReceipts) 回　最大 \(duration(timing.maxEarlyNs))")
            }
            if timing.receiptReversals > 0 {
                Text("受信時刻の逆転 \(timing.receiptReversals) 回")
            }
            if timing.beforeStart > 0 || timing.receiptBeforeStart > 0 {
                Text("開始より前の測定 \(timing.beforeStart) 回　受信 \(timing.receiptBeforeStart) 回")
            }
            if shifts > 0 { Text("端末の時計のずれ \(shifts) 回") }
            Text("250 ms超は測定間隔が長く空いた回数です。欠けたデータの件数は分かりません。")
                .font(.footnote)
        }
        .font(.subheadline.monospacedDigit())
        .foregroundStyle(PhonePalette(scheme).ink)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.bottom, 8)
    }
}

struct RemovalDetails: View {
    let plan: RemovalPlan
    let removing: Bool
    let cancel: () -> Void
    let confirm: () -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 18) {
            Text("この記録を削除しますか？")
                .font(.title2.bold()).accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 6) {
                if let title = plan.title {
                    Text(verbatim: title).font(.headline)
                }
                if let date = plan.session.date {
                    Text(date.formatted(date: .abbreviated, time: .standard)).monospacedDigit()
                }
                Text("保存容量（圧縮前）　\(plan.size)")
                    .font(.subheadline.weight(.semibold)).foregroundStyle(colors.teal)
                    .accessibilityIdentifier("removalSize")
            }
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                Text("\(plan.contents)をこの端末から削除します。")
                    .accessibilityIdentifier("removalContents")
                Text("元に戻せません。").fontWeight(.semibold).foregroundStyle(colors.warning)
            }
            Text("書き出したZIPは保存先に残ります。必要なデータを退避したか確認してください。")
                .font(.subheadline)
            Button(action: cancel) {
                Text("キャンセル").font(.headline).frame(maxWidth: .infinity, minHeight: 52)
                    .background(colors.teal).foregroundStyle(colors.onAccent)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
            }.buttonStyle(.plain).accessibilityIdentifier("cancelRemoval")
            Button(role: .destructive, action: confirm) {
                Text(removing ? "削除中…" : "この記録を削除する").font(.headline)
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .foregroundStyle(colors.warning)
            }.buttonStyle(.plain).accessibilityIdentifier("confirmRemoval")
        }
        .padding(.horizontal, 22).padding(.vertical, 30)
        .foregroundStyle(colors.ink).background(colors.background)
        .disabled(removing)
    }
}
