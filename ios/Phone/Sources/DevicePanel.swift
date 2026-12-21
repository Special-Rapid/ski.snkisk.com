import SwiftUI
#if os(iOS)
import UIKit
#endif

/// A foreground recording owns at most one monitoring interval. Do not
/// disable battery monitoring if it was enabled before we started.
@MainActor
final class DeviceMonitor {
    private let enabled: () -> Bool
    private let setEnabled: (Bool) -> Void
    private let read: () -> DeviceReading
    private var previous: Bool?
    private var next = 0.0

    init(enabled: @escaping () -> Bool, setEnabled: @escaping (Bool) -> Void,
         read: @escaping () -> DeviceReading) {
        self.enabled = enabled
        self.setEnabled = setEnabled
        self.read = read
    }

    func start() {
        guard previous == nil else { return }
        previous = enabled()
        if previous == false { setEnabled(true) }
        next = 0
    }

    func poll(now: Double = ProcessInfo.processInfo.systemUptime, final: Bool = false) -> DeviceReading? {
        guard previous != nil, final || now >= next else { return nil }
        next = now + 1
        return read()
    }

    func stop() {
        if previous == false { setEnabled(false) }
        previous = nil
    }

    #if os(iOS)
    static func phone() -> DeviceMonitor {
        let device = UIDevice.current
        return DeviceMonitor(enabled: { device.isBatteryMonitoringEnabled },
                             setEnabled: { device.isBatteryMonitoringEnabled = $0 }) {
            let level = device.batteryLevel
            let battery: DeviceReading.Battery = switch device.batteryState {
            case .unplugged: .unplugged
            case .charging: .charging
            case .full: .full
            default: .unknown
            }
            let process = ProcessInfo.processInfo
            let heat: DeviceReading.Heat = switch process.thermalState {
            case .nominal: .nominal
            case .fair: .fair
            case .serious: .serious
            case .critical: .critical
            @unknown default: .unknown
            }
            return DeviceReading(percent: (0...1).contains(level) ? Int((level * 100).rounded()) : nil,
                                 battery: battery, heat: heat, lowPower: process.isLowPowerModeEnabled)
        }
    }
    #endif
}

private extension DeviceReading.Heat {
    var label: String {
        switch self {
        case .unknown: "取得できず"
        case .nominal: "通常"
        case .fair: "やや高い"
        case .serious: "高い"
        case .critical: "非常に高い"
        }
    }
}

private extension DeviceReading.Battery {
    var label: String {
        switch self {
        case .unknown: "充電状態不明"
        case .unplugged: "電源未接続"
        case .charging: "充電中"
        case .full: "満充電"
        }
    }
}

struct DevicePanel: View {
    let summary: DeviceSummary
    let live: Bool
    @Environment(\.colorScheme) private var scheme

    private func percent(_ value: Int?) -> String { value.map { "\($0)%" } ?? "取得できず" }
    private func capacity(_ value: Int64?) -> String { value.map { "\($0.formatted()) MiB" } ?? "取得できず" }
    private func elapsed(_ ns: Int64) -> String { clockText(Double(ns) / 1e9) }

    var body: some View {
        let heat = live ? summary.last.heat : summary.peak
        let power = live ? summary.last.lowPower : summary.usedLowPower
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 6) {
            if live {
                Text("端末の状態").font(.headline)
                Text("電池 \(percent(summary.last.percent))　\(summary.last.battery.label)")
                Text("空き容量 \(capacity(summary.space.latestMib))")
            } else {
                if let minimum = summary.minimumPercent {
                    Text("電池 \(percent(summary.first.percent)) → \(percent(summary.last.percent))　最低 \(percent(minimum))")
                } else {
                    Text("電池残量を取得できませんでした。")
                }
                Text("空き容量の最小値 \(capacity(summary.space.minimumMib))")
            }
            Text(live ? "熱状態　\(heat.label)" : "最も高い熱状態　\(heat.label)")
                .foregroundStyle(heat == .serious || heat == .critical ? colors.warning : colors.ink)
            Text(live ? "低電力モード　\(power ? "オン" : "オフ")" : "低電力モード　\(power ? "使用あり" : "使用なし")")
            if !live {
                Text("開始後 \(elapsed(summary.firstNs)) 〜 \(elapsed(summary.lastNs)) に \(summary.observations) 回観測")
                Text("観測の最大間隔 \(String(format: "%.1f", Double(summary.maxGapNs) / 1e9)) 秒（開始・終了までを含む）")
                if summary.maxGapNs > 65_000_000_000 || summary.elapsedNs - summary.lastNs > 5_000_000_000 {
                    Text("観測できていない時間があります。").foregroundStyle(colors.warning)
                }
                if summary.missing || summary.space.missed {
                    Text("取得できなかった値があります。").foregroundStyle(colors.warning)
                }
                Text("端末全体の変化です。ZIPには含みません。")
            }
            if summary.pluggedIn {
                Text("電源に接続した時間があるため、残量の差から電池の消費量は分かりません。")
                    .foregroundStyle(colors.warning)
            }
        }
        .font(.subheadline.monospacedDigit())
        .foregroundStyle(colors.ink)
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(live ? "deviceLive" : "deviceDetails")
    }
}
