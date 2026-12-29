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

extension SensorStatus {
    var label: String {
        switch self {
        case .waiting: return "最初のデータを待っています"
        case .receiving: return "受信中"
        case .finished: return "保存しました"
        case .unsupported: return "この端末では取得できません"
        case .notStarted: return "取得開始前に終了しました"
        case .silent: return "受信できず停止しました"
        case .sensorError: return "取得エラーで停止しました"
        case .overloaded: return "保存が追いつかず停止しました"
        case .lowStorage: return "空き容量が少ないため停止しました"
        case .writeFailed: return "保存できませんでした"
        }
    }

    var failed: Bool { self != .waiting && self != .receiving && self != .finished }
}

extension AltitudeStatus {
    var label: String {
        if self == .notAuthorized { return "許可がないため取得できません" }
        return SensorStatus(rawValue: rawValue)?.label ?? "状態を確認できません"
    }

    var failed: Bool { self != .waiting && self != .receiving && self != .finished }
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

extension Placement {
    private static let positions: [Position: String] = [
        .chest: "胸", .waist: "腰", .thigh: "太もも", .backpack: "バックパック"
    ]
    private static let edges: [TopEdge: String] = [
        .up: "上向き", .down: "下向き", .left: "左向き", .right: "右向き"
    ]
    private static let attachments: [Attachment: String] = [.fixed: "固定", .loose: "固定なし"]

    static func positionTitle(_ value: Position) -> String { positions[value] ?? "未指定" }
    static func edgeTitle(_ value: TopEdge) -> String { edges[value] ?? "未指定" }
    static func attachmentTitle(_ value: Attachment) -> String { attachments[value] ?? "未指定" }

    var summary: String {
        let parts = [Self.positions[position], Self.edges[topEdge], Self.attachments[attachment]]
        return parts.compactMap { $0 }.joined(separator: "・")
    }
}

struct PlacementControls: View {
    @ObservedObject var model: PhoneModel
    @State var expanded = false
    @State var editing: String?
    @Environment(\.colorScheme) private var scheme
    private var colors: PhonePalette { PhonePalette(scheme) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                expanded.toggle()
                editing = nil
            } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("端末の収納方法（任意）").font(.headline)
                        if !model.placement.summary.isEmpty {
                            Text(model.placement.summary).font(.subheadline).foregroundStyle(colors.ink)
                        }
                    }
                    Spacer()
                    Image(systemName: expanded ? "chevron.up" : "chevron.down")
                }
                .multilineTextAlignment(.leading)
                .frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain).foregroundStyle(colors.teal)
            .accessibilityIdentifier("placement")
            .accessibilityValue(expanded ? "展開中" : "閉じています")
            if expanded {
                Text("端末をどこに、どの向きで入れたかを履歴に残せます。ZIPには含まれません。")
                    .font(.subheadline).lineSpacing(3)
                choice("収納場所", id: "position", options: Placement.Position.allCases,
                       key: \.position, title: Placement.positionTitle)
                choice("端末の上辺", id: "topEdge", options: Placement.TopEdge.allCases,
                       key: \.topEdge, title: Placement.edgeTitle)
                choice("固定状態", id: "attachment", options: Placement.Attachment.allCases,
                       key: \.attachment, title: Placement.attachmentTitle)
            }
        }
    }

    private func choice<T: Hashable>(_ name: String, id: String, options: [T],
                                     key: WritableKeyPath<Placement, T>, title: @escaping (T) -> String) -> some View {
        let selected = model.placement[keyPath: key]
        return VStack(alignment: .leading, spacing: 0) {
            Button {
                editing = editing == id ? nil : id
            } label: {
                HStack {
                    Text(name).foregroundStyle(colors.ink)
                    Spacer()
                    Text(title(selected)).fontWeight(.semibold)
                    Image(systemName: editing == id ? "chevron.up" : "chevron.down").font(.caption)
                }
                .frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityIdentifier(id)
            .accessibilityLabel(name)
            .accessibilityValue(title(selected) + (editing == id ? "、展開中" : ""))
            if editing == id {
                ForEach(options, id: \.self) { option in
                    Button {
                        var current = model.placement
                        current[keyPath: key] = option
                        model.place(current)
                        editing = nil
                    } label: {
                        HStack {
                            Text(title(option))
                            Spacer()
                            if selected == option { Image(systemName: "checkmark") }
                        }
                        .padding(.horizontal, 14).frame(minHeight: 44)
                        .background(colors.teal.opacity(selected == option ? 0.13 : 0.05))
                        .contentShape(Rectangle())
                    }
                    .accessibilityLabel(title(option))
                    .accessibilityAddTraits(selected == option ? .isSelected : [])
                }
            }
            Divider()
        }
        .buttonStyle(.plain)
        .foregroundStyle(colors.teal)
        .multilineTextAlignment(.leading)
    }
}

struct RecorderPanel: View {
    @ObservedObject var model: PhoneModel
    var history: () -> Void
    @State private var checkingSensors = false
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var typeSize
    private var colors: PhonePalette { PhonePalette(scheme) }
    private var idle: Bool { model.phase == .idle }
    private let retryMessage = "追加の測定や画面点灯を使う場合は選び直してください。ほかの操作が終わったら、もう一度記録を開始してください。"

    private var status: String {
        guard model.available else { return "この端末では計測できません" }
        switch model.phase {
        case .idle:
            if model.startFailure == .storeInUse { return "記録は始まっていません" }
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
                    MarkerFeedback(progress: result.markers)
                    sensorStates(result.sensors, live: false)
                    if let extra = result.altitude { altitudeState(extra, live: false) }
                    if let extra = result.travel { TravelState(status: extra, live: false) }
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
                if model.available {
                    Button(action: model.editPreset) {
                        Label("頻度とセンサーを保存・呼び出し", systemImage: "slider.horizontal.3")
                            .frame(minHeight: 44).fixedSize(horizontal: false, vertical: true)
                    }
                    .buttonStyle(.plain).foregroundStyle(colors.teal)
                    .disabled(model.checkingAccess).accessibilityIdentifier("editPreset")
                }
                PlacementControls(model: model)
                if model.available {
                    VStack(alignment: .leading, spacing: 8) {
                        sensorOptions
                        Divider()
                        displayOption
                        Divider()
                        RecordingEstimateView(estimate: model.estimate)
                    }
                }
            } else {
                captureButton
                if model.phase == .recording, let state = model.progress {
                    MarkerControl(progress: state.markers, ready: state.canMark,
                                  mark: model.addMarker)
                }
                VStack(alignment: .leading, spacing: 10) {
                    Text("記録頻度").font(.headline)
                    HStack(spacing: 0) {
                        metric("設定", "\(model.rate) Hz")
                        Divider()
                        metric("平均受付数", average)
                    }.fixedSize(horizontal: false, vertical: true)
                    Text("開始からの1秒あたりの平均です。").font(.subheadline)
                    if model.phase == .recording, let states = model.progress?.sensors {
                        sensorStates(states, live: true)
                        if let extra = model.progress?.altitude { altitudeState(extra, live: true) }
                        if let extra = model.progress?.travel { TravelState(status: extra, live: true) }
                        if states.values.contains(where: \.failed) || model.progress?.altitude?.failed == true
                            || model.progress?.travel?.needsAttention == true {
                            Text("通常の記録は続いています。").font(.subheadline)
                        }
                    }
                    if model.phase == .recording, let summary = model.progress?.device {
                        Divider()
                        DevicePanel(summary: summary, live: true)
                    }
                    if model.phase == .recording && model.keepDisplayOn {
                        Label("画面の自動消灯を一時的にオフにしています", systemImage: "sun.max")
                            .font(.subheadline).accessibilityIdentifier("displayHeld")
                    }
                }
            }
            VStack(alignment: .leading, spacing: 15) {
                if idle {
                    if model.startFailure == .storeInUse {
                        VStack(alignment: .leading, spacing: 5) {
                            Text(status).font(.headline)
                            Text(retryMessage).font(.subheadline).lineSpacing(3)
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        .foregroundStyle(colors.warning)
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("retryRecording")
                    }
                    captureButton
                }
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
        .disabled(model.testing)
        .sheet(item: $model.preset) { editor in
            PresetSheet(editor: editor, model: model)
        }
        .sheet(isPresented: $checkingSensors, onDismiss: model.closeTrial) {
            TrialSheet(model: model)
        }
    }

    private var captureButton: some View {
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
        .accessibilityHint(model.startFailure == .storeInUse ? retryMessage : "")
        .accessibilityIdentifier("capture")
        .disabled(!model.available || model.phase == .finishing || model.checkingAccess)
        .id("capture")
    }

    private func sensorStates(_ states: [RawSensor: SensorStatus], live: Bool) -> some View {
        ForEach(RawSensor.allCases, id: \.self) { sensor in
            if let state = states[sensor] {
                Text("追加の\(sensor.title)　\(state.label)")
                    .font(.subheadline).foregroundStyle(state.failed ? colors.warning : colors.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier(sensor.summaryName + (live ? "Live" : "Result"))
            }
        }
    }

    @ViewBuilder private var altitudeOption: some View {
        if model.checking == .altitude {
            HStack {
                ProgressView()
                Text("モーションの許可を確認中")
            }.font(.subheadline).padding(.top, 6)
            Button("確認を取り消す", action: model.cancelAccess)
                .frame(minHeight: 44).buttonStyle(.plain).foregroundStyle(colors.teal)
                .accessibilityIdentifier("cancelAltimeterAccess")
        } else {
            switch model.altitudeAccess {
            case .authorized:
                option("相対高度と気圧", id: "altimeterOption", selected: model.selectedAltitude) {
                    model.chooseAltitude(!model.selectedAltitude)
                }
            case .undecided:
                Text("相対高度と気圧").font(.headline).padding(.top, 8)
                Text(model.accessTimedOut
                     ? "許可を確認できませんでした。ほかの測定はそのまま使えます。"
                     : "モーションの許可が必要です。確認中の測定値は保存しません。")
                    .font(.subheadline).fixedSize(horizontal: false, vertical: true)
                Button("モーションの許可を確認", action: model.requestAccess)
                    .font(.headline).frame(minHeight: 44)
                    .buttonStyle(.plain).foregroundStyle(colors.teal)
                    .accessibilityIdentifier("altimeterAccess")
            case .denied:
                Text("相対高度と気圧はオフです。使うには設定でモーションとフィットネスを許可してください。")
                    .font(.subheadline).padding(.vertical, 4)
            case .restricted:
                Text("端末の制限で相対高度と気圧は追加できません。").font(.subheadline).padding(.vertical, 4)
            case .unavailable:
                Text("この端末では相対高度と気圧は追加できません。").font(.subheadline).padding(.vertical, 4)
            }
        }
    }

    private func altitudeState(_ state: AltitudeStatus, live: Bool) -> some View {
        Text("相対高度と気圧　\(state.label)")
            .font(.subheadline).foregroundStyle(state.failed ? colors.warning : colors.ink)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier(live ? "altimeterLive" : "altimeterResult")
    }

    private var sensorOptions: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("今回だけ追加する測定").font(.headline).accessibilityAddTraits(.isHeader)
            ForEach(RawSensor.allCases, id: \.self) { sensor in
                let label = switch sensor {
                case .accelerometer: "加速度（重力を含む）"
                case .gyroscope: "角速度（ジャイロ）"
                case .magnetometer: "磁場"
                }
                if model.supportedSensors.contains(sensor) {
                    let selected = model.selectedSensors.contains(sensor)
                    option(label, id: sensor.summaryName + "Option", selected: selected) {
                        model.choose(sensor, enabled: !selected)
                    }
                } else {
                    Text(label + "は追加できません。").font(.subheadline).padding(.vertical, 4)
                }
            }
            altitudeOption.disabled(model.checking == .travel)
            TravelOption(model: model).disabled(model.checking == .altitude)
            if !model.selectedSensors.isEmpty || model.selectedAltitude || model.selectedTravel {
                VStack(alignment: .leading, spacing: 5) {
                    Text("電池と容量を多く使います。5秒間の確認では追加分は測りません。")
                    if model.selectedSensors.contains(.gyroscope) {
                        Text("通常の角速度とは別に、ジャイロの値も保存します。")
                    }
                    if model.selectedAltitude {
                        Text("最初の測定を基準に高さの変化を記録します。気圧から周囲の環境が推測されることがあります。")
                            .foregroundStyle(colors.warning).accessibilityIdentifier("altimeterNotice")
                    }
                    if model.selectedSensors.contains(.magnetometer) {
                        Text("磁場から周囲の環境が推測されることがあります。")
                            .foregroundStyle(colors.warning).accessibilityIdentifier("magneticNotice")
                    }
                }
                .font(.subheadline).lineSpacing(3)
            }
        }
    }

    private func option(_ label: String, id: String, selected: Bool, toggle: @escaping () -> Void) -> some View {
        Button(action: toggle) {
            HStack(spacing: 12) {
                Image(systemName: selected ? "checkmark.square.fill" : "square")
                    .font(.title2).foregroundStyle(colors.teal)
                Text(label).font(.headline).multilineTextAlignment(.leading)
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(id)
        .accessibilityLabel(label)
        .accessibilityValue(selected ? "オン" : "オフ")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var displayOption: some View {
        VStack(alignment: .leading, spacing: 2) {
            option("今回の記録中は画面をつけておく", id: "displayOption", selected: model.keepDisplayOn) {
                model.chooseDisplay(!model.keepDisplayOn)
            }
            Text("電池の消費が増えます。手動でロックすると記録は中断します。")
                .font(.subheadline).lineSpacing(3)
        }
    }

    private var average: String {
        guard let progress = model.progress, progress.elapsed >= 1 else { return "計測中" }
        return String(format: "%.1f", Double(progress.accepted) / progress.elapsed)
    }

    private var rates: some View {
        VStack(alignment: .leading, spacing: 10) {
            let header = typeSize.isAccessibilitySize ?
                AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) : AnyLayout(HStackLayout(spacing: 8))
            header {
                Text("記録頻度").font(.headline).accessibilityAddTraits(.isHeader)
                if model.available {
                    if !typeSize.isAccessibilitySize { Spacer() }
                    Button { checkingSensors = true } label: {
                        Label("センサーを確認", systemImage: "waveform.path.ecg")
                            .font(.headline).frame(minHeight: 44)
                    }
                    .buttonStyle(.plain).foregroundStyle(colors.teal)
                    .disabled(model.checkingAccess)
                    .accessibilityIdentifier("openTrial")
                }
            }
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
        .disabled(!idle || model.checkingAccess)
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
