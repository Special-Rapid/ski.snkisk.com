import SkiMotionArchive
import SwiftUI

struct SavedSessionRow: View {
    let session: SavedSession
    let busy: Bool
    let preparing: Bool
    let request: (ShareSensor?) -> Void
    let cancel: () -> Void
    var note: SessionNote? = nil
    var editNote: (() -> Void)? = nil
    var editIntervals: (() -> Void)? = nil
    var requestReports: (() -> Void)? = nil
    var checkingReports = false
    var preparingSensor: ShareSensor?
    var requestTravel: (() -> Void)?
    var preparingTravel = false
    var inspect: (() -> Void)? = nil
    var inspecting = false
    var recover: (() -> Void)?
    var recovery: SessionArchive.Recovery?
    var shareRecovery: ((URL) -> Void)?
    @State private var showingQuality = false
    @State private var showingDevice = false
    @Environment(\.colorScheme) private var scheme
    private var colors: PhonePalette { PhonePalette(scheme) }

    @ViewBuilder private var altitudeDetails: some View {
        if let extra = session.altitude {
            VStack(alignment: .leading, spacing: 3) {
                Text("相対高度と気圧　\(extra.status.label)").fontWeight(.semibold)
                    .foregroundStyle(extra.status.failed ? colors.warning : colors.ink)
                if extra.timing.frames > 0 {
                    let hz = extra.timing.measuredHz.map { String(format: "%.2f Hz", $0) } ?? "算出不可"
                    Text("\(extra.timing.frames) 件　実測 \(hz)").monospacedDigit()
                    Text("最初の測定を基準にした高さと気圧です。")
                    if extra.timing.warnings > 0 {
                        Text("時刻に注意が必要な測定が \(extra.timing.warnings) 件あります。")
                            .foregroundStyle(colors.warning)
                    }
                }
                if !session.canShare(.altimeter) {
                    Text("相対高度と気圧の記録は共有できません。")
                }
            }.font(.subheadline)
        } else {
            Text("相対高度と気圧の保存を確認できません。").font(.subheadline).foregroundStyle(colors.warning)
        }
    }

    @ViewBuilder private func sensorDetails(_ sensor: RawSensor) -> some View {
        if let extra = session.summaries[sensor] {
            let timing = extra.timing
            VStack(alignment: .leading, spacing: 3) {
                Text("追加の\(sensor.title)　\(extra.status.label)").fontWeight(.semibold)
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
                } else if !session.canShare(sensor.archiveSensor) {
                    Text("追加の\(sensor.title)は共有できません。")
                }
            }
            .font(.subheadline)
        } else {
            Text("追加の\(sensor.title)の保存を確認できません。").font(.subheadline).foregroundStyle(colors.warning)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let title = note?.text.title, !title.isEmpty {
                Text(verbatim: title).font(.title3.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("noteHeading")
            }
            if note?.text.conditions != nil {
                Text("滑走条件あり").font(.subheadline).accessibilityIdentifier("hasConditions")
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
                if let device = session.device {
                    Button {
                        showingDevice.toggle()
                    } label: {
                        Label(showingDevice ? "端末の状態を閉じる" : "端末の状態を見る",
                              systemImage: showingDevice ? "chevron.up" : "chevron.down")
                            .font(.headline).frame(minHeight: 44)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal)
                        .accessibilityIdentifier("device")
                    if showingDevice { DevicePanel(summary: device, live: false) }
                }
                ForEach(session.requestedSensors, id: \.self) { sensor in
                    sensorDetails(sensor)
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier(sensor.summaryName + "Details")
                }
                if session.requestedAltitude {
                    altitudeDetails
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("altimeterDetails")
                }
                if session.requestedTravel {
                    SavedTravel(summary: session.travel)
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("travelDetails")
                }
                if !session.canShare { Text("共有できるデータがありません。") }
            } else if session.canRecover {
                Text("終了情報がありません。").font(.headline).foregroundStyle(colors.warning)
                if !preparing && recovery == nil {
                    Text("4種類の動きがそろった先頭部分だけを回収用ZIPにまとめます。元の記録は残ります。")
                        .font(.subheadline)
                }
            } else {
                Text("保存の完了を確認できないため共有できません。").foregroundStyle(colors.warning)
            }
            MarkerList(times: session.markers)
            if session.canReport, let editIntervals {
                Button(action: editIntervals) {
                    Label("区間を編集", systemImage: "timeline.selection")
                        .frame(minHeight: 44)
                }
                .accessibilityIdentifier("editIntervals")
                .disabled(busy)
            }
            if session.canReport && session.hasIntervalFile, let requestReports {
                Button(action: requestReports) {
                    Label("動きと区間の共有内容を確認", systemImage: "doc.text.magnifyingglass")
                        .frame(minHeight: 44)
                }
                .accessibilityIdentifier("reviewReports")
                .disabled(busy)
            }
            if session.canEditNote, let editNote {
                if note != nil {
                    Button(action: editNote) {
                        Label("メモ・滑走条件", systemImage: "square.and.pencil")
                            .font(.headline).frame(minHeight: 44)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                        .accessibilityIdentifier("editNote")
                } else {
                    Text("メモと滑走条件を読み込めませんでした。").foregroundStyle(colors.warning)
                }
            }
            if preparing {
                HStack {
                    ProgressView()
                    if checkingReports {
                        Text("共有する区間を確認中")
                    } else if preparingTravel {
                        Text("速度と進行方向のZIPを作成中")
                    } else if session.canRecover {
                        Text("回収できる範囲を確認中")
                    } else {
                        Text(preparingSensor.map { $0.title + "のZIPを作成中" } ?? "ZIPを作成中")
                    }
                }
                Button(checkingReports ? "確認を取り消す" : "作成を取り消す", action: cancel).frame(minHeight: 44)
            } else if let recovery, let shareRecovery {
                RecoveryDetails(file: recovery, cancel: cancel, share: shareRecovery)
            } else if session.canRecover, let recover {
                Button(action: recover) {
                    Label("回収できる範囲を確認", systemImage: "doc.text.magnifyingglass")
                        .font(.headline).frame(minHeight: 44).multilineTextAlignment(.leading)
                }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                    .accessibilityIdentifier("attemptRecovery")
            } else if session.canShare {
                Button { request(nil) } label: {
                    Label(session.requestedSensors.isEmpty && !session.requestedAltitude && !session.requestedTravel ? "ZIPを共有" : "通常の4種類を共有", systemImage: "square.and.arrow.up")
                        .font(.headline)
                        .frame(minHeight: 44)
                }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                    .accessibilityIdentifier("export")
                ForEach(session.requestedSensors, id: \.self) { sensor in
                    if session.canShare(sensor.archiveSensor) {
                        Button { request(sensor.archiveSensor) } label: {
                            Label("追加の\(sensor.title)だけを共有", systemImage: "waveform.path.ecg")
                                .font(.headline).frame(minHeight: 44)
                                .multilineTextAlignment(.leading)
                        }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                            .accessibilityIdentifier("export" + sensor.summaryName.capitalized)
                    }
                }
                if session.canShareTravel, let requestTravel {
                    Button(action: requestTravel) {
                        Label("速度と進行方向だけを共有", systemImage: "square.and.arrow.up")
                            .font(.headline).frame(minHeight: 44)
                            .multilineTextAlignment(.leading)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                        .accessibilityIdentifier("exportTravel")
                }
                if session.canShare(.altimeter) {
                    Button { request(.altimeter) } label: {
                        Label("相対高度と気圧だけを共有", systemImage: "square.and.arrow.up")
                            .font(.headline).frame(minHeight: 44)
                            .multilineTextAlignment(.leading)
                    }.buttonStyle(.plain).foregroundStyle(colors.teal).disabled(busy)
                        .accessibilityIdentifier("exportAltimeter")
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

struct RecoveryDetails: View {
    let file: SessionArchive.Recovery
    let cancel: () -> Void
    let share: (URL) -> Void
    @Environment(\.colorScheme) private var scheme

    private var boundary: String {
        switch file.boundary {
        case .availableEnd: "保存されていた最後の行まで照合しました。"
        case .unequalLengths: "種類によって保存できた件数が違うため、4種類がそろうところで区切りました。"
        case .partialRow: "書きかけの行の手前で区切りました。"
        case .inconsistentRow: "記録の内容が一致しなくなったところで区切りました。"
        }
    }

    var body: some View {
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 8) {
            Text("回収できた範囲").font(.headline)
            Text("4種類の動き　\(file.frames) フレーム")
                .font(.body.monospacedDigit()).accessibilityIdentifier("recoveryFrames")
            Text("最後の観測は開始から \(String(format: "%.3f", Double(file.lastNs) / 1e9)) 秒後です。")
            Text(boundary)
            if file.excluded > 0 { Text("開始前の \(file.excluded) フレームを除きました。") }
            if file.warnings > 0 {
                Text("時刻に注意が必要なフレームが \(file.warnings) 件あります。").foregroundStyle(colors.warning)
            }
            Text("終了時刻と失われた範囲は分かりません。").fontWeight(.semibold).foregroundStyle(colors.warning)
            Text("動きと経過時間、回収結果だけを共有します。日時、メモ、追加の測定は含みません。共有先を確認してください。")
            Button { share(file.url) } label: {
                Label("回収用ZIPを共有", systemImage: "square.and.arrow.up")
                    .font(.headline).multilineTextAlignment(.leading).frame(minHeight: 44)
            }.buttonStyle(.plain).foregroundStyle(colors.teal).accessibilityIdentifier("shareRecovery")
            Button("共有せずに閉じる", action: cancel).frame(minHeight: 44)
                .foregroundStyle(colors.teal).accessibilityIdentifier("discardRecovery")
        }
        .font(.subheadline).foregroundStyle(colors.ink)
        .fixedSize(horizontal: false, vertical: true)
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
