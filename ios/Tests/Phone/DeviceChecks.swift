import Foundation
import SwiftUI

extension PhoneTests {
    static func checkDevice(_ store: SessionStore) async throws {
        let normal = DeviceReading(percent: 81, battery: .unplugged, heat: .nominal, lowPower: false)
        let charging = DeviceReading(percent: 79, battery: .charging, heat: .serious, lowPower: true)
        let unknown = DeviceReading(percent: nil, battery: .unknown, heat: .unknown, lowPower: false)
        var monitoring = false
        var changes = [Bool]()
        var current = normal
        let monitor = DeviceMonitor(enabled: { monitoring }, setEnabled: {
            changes.append($0)
            monitoring = $0
        }, read: { current })

        precondition(monitor.poll(now: 0) == nil)
        monitoring = true
        monitor.start()
        monitor.start()
        precondition(monitor.poll(now: 3) == normal && monitor.poll(now: 3.9) == nil)
        precondition(monitor.poll(now: 4) == normal && monitor.poll(now: 4.1, final: true) == normal)
        monitor.stop()
        precondition(changes.isEmpty && monitoring)
        monitoring = false

        let source = TestSource()
        let phone = PhoneModel(store: store, storage: RecordingStorage { _ in 4096 * 1024 * 1024 },
                               monitor: monitor) { source }
        phone.start()
        precondition(changes.isEmpty && phone.phase == .idle)
        phone.setActive(true)
        phone.start()
        try await waitFor { source.starts.count == 1 && phone.progress?.device != nil }
        source.send(0)
        precondition(monitoring && changes == [true])
        precondition(phone.progress?.device?.first == normal)
        current = charging
        try await waitFor { phone.progress?.device?.last == charging }
        source.send(0)
        let live = phone.progress!.device!
        phone.stop()
        precondition(!monitoring && changes == [true, false] && monitor.poll() == nil)
        try await waitFor { phone.phase == .idle }
        let record = SavedSession(directory: phone.result!.directory)
        guard let item = record.device else { preconditionFailure("Missing device status") }
        precondition(item.first == normal && item.last == charging && item.space.minimumMib == 4096)
        precondition(item.peak == .serious && item.minimumPercent == 79 && item.observations >= 2)
        precondition(record.canShare && record.frames == 2 && record.timing != nil)
        try render(DevicePanel(summary: live, live: true).padding().background(PhonePalette(.light).background),
                   "device-live", width: 320)
        try render(DevicePanel(summary: item, live: false).padding().background(PhonePalette(.dark).background),
                   "device-large", width: 320, dark: true, size: .accessibility3)
        try render(SavedSessionRow(session: record, busy: false, preparing: false, request: { _ in }, cancel: {})
            .padding().background(Color.white), "device-row", width: 320)

        let marker = record.id.appendingPathComponent("end.json")
        let original = try Data(contentsOf: marker)
        let fields = try JSONSerialization.jsonObject(with: original) as! [String: Any]
        for (key, value): (String, Any) in [("session_id", "other"), ("last_ns", -1), ("observations", 0),
                                           ("peak", 1), ("minimum_percent", 91), ("max_gap_ns", Int64.max),
                                           ("elapsed_ns", 45), ("plugged_in", false), ("space", "missing")] {
            var edited = fields
            var data = fields["device"] as! [String: Any]
            data[key] = value
            edited["device"] = data
            try JSONSerialization.data(withJSONObject: edited).write(to: marker)
            let row = SavedSession(directory: record.id)
            precondition(row.device == nil && row.canShare && row.timing != nil, key)
        }
        // The first and last readings account for all values in a two-sample run.
        var pair = DeviceSummary(session: item.sessionId, reading: normal, offset: 0, space: item.space)
        let second = DeviceReading(percent: 79, battery: .unplugged, heat: .fair, lowPower: false)
        pair.observe(second, offset: item.elapsedNs, final: true)
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let exact = try JSONSerialization.jsonObject(with: encoder.encode(pair)) as! [String: Any]
        var paired = fields
        paired["device"] = exact
        try JSONSerialization.data(withJSONObject: paired).write(to: marker)
        precondition(SavedSession(directory: record.id).device == pair)
        for (key, value): (String, Any) in [("minimum_percent", 1), ("peak", 4), ("missing", true),
                                           ("plugged_in", true), ("used_low_power", true)] {
            var wrong = exact
            wrong[key] = value
            paired["device"] = wrong
            try JSONSerialization.data(withJSONObject: paired).write(to: marker)
            let row = SavedSession(directory: record.id)
            precondition(row.device == nil && row.canShare && row.timing != nil, key)
        }
        var legacy = fields
        legacy.removeValue(forKey: "device")
        try JSONSerialization.data(withJSONObject: legacy).write(to: marker)
        let old = SavedSession(directory: record.id)
        precondition(old.device == nil && old.canShare)
        try store.export(old).discard()
        try original.write(to: marker)

        current = unknown
        phone.start()
        try await waitFor { source.starts.count == 2 && phone.progress?.device != nil }
        source.send(1)
        phone.setActive(false)
        precondition(!monitoring && monitor.poll() == nil)
        try await waitFor { phone.phase == .idle }
        let interrupted = SavedSession(directory: phone.result!.directory)
        precondition(interrupted.reason == .interrupted && interrupted.device?.missing == true)
        precondition(interrupted.device?.minimumPercent == nil && interrupted.device?.peak == .unknown)
        try render(DevicePanel(summary: interrupted.device!, live: false).padding().background(Color.white),
                   "device-unknown", width: 320)
        let blocked = PhoneModel(store: store, storage: RecordingStorage { _ in 1 }, monitor: monitor) { source }
        blocked.setActive(true)
        blocked.start()
        try await waitFor { blocked.phase == .idle }
        precondition(changes == [true, false, true, false] && blocked.startFailure == .lowStorage)
        print("Verified monitoring lifetime, charging, unknown readings, legacy sessions and isolated metadata failures.")
    }
}
