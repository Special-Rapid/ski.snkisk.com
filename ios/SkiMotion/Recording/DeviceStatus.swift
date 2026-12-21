import Foundation

struct DeviceReading: Codable, Equatable, Sendable {
    enum Battery: String, Codable { case unknown, unplugged, charging, full }
    enum Heat: Int, Codable { case unknown, nominal, fair, serious, critical }

    let percent: Int?
    let battery: Battery
    let heat: Heat
    let lowPower: Bool

    var connected: Bool { battery == .charging || battery == .full }
    var incomplete: Bool { percent == nil || battery == .unknown || heat == .unknown }
    var valid: Bool { percent.map { (0...100).contains($0) } ?? true }
}

// Reuse the volume checks. Their cadence and availability differ from UIKit's.
struct DeviceSpace: Codable, Equatable, Sendable {
    private(set) var latestMib: Int64?
    private(set) var minimumMib: Int64?
    private(set) var missed = false

    mutating func update(_ bytes: Int64?) {
        guard let bytes, bytes >= 0 else {
            latestMib = nil
            missed = true
            return
        }
        let mib = bytes / (1024 * 1024)
        latestMib = mib
        minimumMib = min(minimumMib ?? mib, mib)
    }

    var valid: Bool {
        guard let minimumMib else { return latestMib == nil && missed }
        let limit = Int64.max / (1024 * 1024)
        guard (0...limit).contains(minimumMib) else { return false }
        return latestMib.map { (minimumMib...limit).contains($0) } ?? missed
    }
}

/// Constant-space, local-only observations. The first and last offsets describe
/// actual observations, including when an automatic stop precedes the next poll.
struct DeviceSummary: Codable, Equatable, Sendable {
    let schema: Int
    let sessionId: String
    let first: DeviceReading
    let firstNs: Int64
    private(set) var last: DeviceReading
    private(set) var lastNs: Int64
    private(set) var observations = 1
    private(set) var minimumPercent: Int?
    private(set) var pluggedIn: Bool
    private(set) var usedLowPower: Bool
    private(set) var missing: Bool
    private(set) var peak: DeviceReading.Heat
    private(set) var maxGapNs: Int64
    private(set) var elapsedNs: Int64
    var space: DeviceSpace

    init(session: String, reading: DeviceReading, offset: Int64, space: DeviceSpace) {
        schema = 1
        sessionId = session
        first = reading
        firstNs = offset
        last = reading
        lastNs = offset
        minimumPercent = reading.percent
        pluggedIn = reading.connected
        usedLowPower = reading.lowPower
        missing = reading.incomplete
        peak = reading.heat
        maxGapNs = offset
        elapsedNs = offset
        self.space = space
    }

    mutating func observe(_ reading: DeviceReading, offset: Int64, final: Bool) {
        guard offset > lastNs, reading.valid,
              final || reading != last || offset - lastNs >= 60_000_000_000 else { return }
        maxGapNs = max(maxGapNs, offset - lastNs)
        lastNs = offset
        elapsedNs = offset
        last = reading
        observations += 1
        if let percent = reading.percent { minimumPercent = min(minimumPercent ?? percent, percent) }
        pluggedIn = pluggedIn || reading.connected
        usedLowPower = usedLowPower || reading.lowPower
        missing = missing || reading.incomplete
        if reading.heat.rawValue > peak.rawValue { peak = reading.heat }
    }

    func finished(elapsed: Int64) -> Self? {
        guard elapsed >= lastNs else { return nil }
        var copy = self
        copy.elapsedNs = elapsed
        copy.maxGapNs = max(maxGapNs, elapsed - lastNs)
        return copy
    }

    func valid(session: String, elapsed: Int64) -> Bool {
        guard schema == 1, sessionId == session, elapsedNs == elapsed, elapsed > 0,
              firstNs >= 0, firstNs <= lastNs, lastNs <= elapsed, (1...32_000).contains(observations),
              first.valid, last.valid, space.valid,
              maxGapNs >= max(firstNs, elapsed - lastNs),
              maxGapNs <= max(firstNs, lastNs - firstNs, elapsed - lastNs),
              min(first.percent ?? 101, last.percent ?? 101) >= (minimumPercent ?? 101),
              minimumPercent.map({ (0...100).contains($0) }) ?? missing,
              missing || !(first.incomplete || last.incomplete),
              pluggedIn || !(first.connected || last.connected),
              usedLowPower || !(first.lowPower || last.lowPower),
              peak.rawValue >= max(first.heat.rawValue, last.heat.rawValue) else { return false }
        // One or two observations are fully described by their endpoints.
        // Rebuild every aggregate, including the gap before the automatic stop.
        if observations <= 2 {
            var exact = Self(session: session, reading: first, offset: firstNs, space: space)
            if observations == 2 { exact.observe(last, offset: lastNs, final: true) }
            return exact.finished(elapsed: elapsed) == self
        }
        let intervals = Int64(observations - 1)
        let span = lastNs - firstNs
        return intervals <= span && maxGapNs >= 1 + (span - 1) / intervals
    }
}
