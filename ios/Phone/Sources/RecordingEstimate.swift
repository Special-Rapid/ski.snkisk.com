import Foundation
import SwiftUI

struct RecordingEstimate: Equatable {
    enum Notice { case belowStart, halfHour, twoHours }
    enum Space: Equatable, Sendable { case checking, unknown, available(Int64) }

    static let mib: Int64 = 1_048_576
    let halfHour: Int64
    let twoHours: Int64
    let reserve: Int64
    let space: Space

    init(hz: Int, sensors: Set<RawSensor>, altimeter: Bool, travel: Bool, space: Space) {
        // Budget one row per independent input. The altitude pair shares a row.
        // Event-driven inputs use a planning assumption, not a sampling limit.
        let rate = Int64(hz) * (4 + Int64(sensors.count)) * 256
        func estimate(_ seconds: Int64) -> Int64 {
            let pressure: Int64 = altimeter ? seconds * 10 * 256 : 0
            let location: Int64 = travel ? min(100_000, seconds * 10) * 768 : 0
            let bytes = seconds * rate + pressure + location
            return 10 + (bytes + Self.mib - 1) / Self.mib
        }
        halfHour = estimate(1800)
        twoHours = estimate(7200)
        let extra = !sensors.isEmpty || altimeter || travel
        reserve = (extra ? SensorCapture.reserveBytes : RecordingStorage.recordingBytes) / Self.mib
        self.space = space
    }

    var notice: Notice? {
        guard case let .available(free) = space else { return nil }
        if free < RecordingStorage.startBytes / Self.mib { return .belowStart }
        if free < halfHour + reserve { return .halfHour }
        if free < twoHours + reserve { return .twoHours }
        return nil
    }
}

struct RecordingEstimateView: View {
    let estimate: RecordingEstimate
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var size

    private var space: Text {
        switch estimate.space {
        case .checking: Text("確認中")
        case .unknown: Text("取得できません")
        case .available(let free): Text("\(free) MiB")
        }
    }

    @ViewBuilder private func row(_ title: LocalizedStringKey, _ value: Text) -> some View {
        if size.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.medium)
                value
            }
        } else {
            GridRow {
                Text(title)
                value
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("保存量の目安").font(.headline).accessibilityAddTraits(.isHeader)
            Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 4) {
                row("30分", Text("約\(estimate.halfHour) MiB"))
                row("2時間", Text("約\(estimate.twoHours) MiB"))
                row("空き", space)
            }.monospacedDigit()
            if let notice = estimate.notice {
                Text(warning(notice)).fontWeight(.medium).foregroundStyle(PhonePalette(scheme).warning)
            }
            Text("実際の保存量は測定値や頻度で変わります。ZIP作成やコピーには別に空きが必要です。")
        }
        .font(.subheadline).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine).accessibilityIdentifier("recordingEstimate")
    }

    private func warning(_ notice: RecordingEstimate.Notice) -> String {
        switch notice {
        case .belowStart: "記録を始めるには128 MiB以上の空きが必要です。"
        case .halfHour: "30分以内に測定が止まる可能性があります。保存量に加えて\(estimate.reserve) MiBの空きを見込んでください。"
        case .twoHours: "2時間以内に測定が止まる可能性があります。保存量に加えて\(estimate.reserve) MiBの空きを見込んでください。"
        }
    }
}
