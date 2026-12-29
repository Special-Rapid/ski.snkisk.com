import AppKit
import Foundation
import SwiftUI

final class TestSource: MotionSource, @unchecked Sendable {
    let available: Bool
    private let lock = NSLock()
    private var receivers = [@Sendable (MotionFrame?) -> Void]()
    private var requested = [Int]()
    var starts: [Int] { lock.withLock { requested } }
    init(available: Bool = true) { self.available = available }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        lock.withLock {
            receivers.append(receive)
            requested.append(hz)
        }
    }
    func stop() {}
    func send(_ index: Int) {
        let deliver = lock.withLock { receivers[index] }
        let t = MotionTime.now()
        deliver(MotionFrame(uptime: t.uptime, receivedUptime: t.uptime, receivedUTC: t.utc,
                            attitude: [0, 0, 0, 1], rotationRate: [1, 0, 0], gravity: [0, 0, -1],
                            userAcceleration: [0, 0, 0]))
    }
}

private final class TestSpace: @unchecked Sendable {
    private let lock = NSLock()
    private var bytes: Int64 = 0
    func read() -> Int64 { lock.withLock { bytes } }
    func set(_ value: Int64) { lock.withLock { bytes = value } }
}

@main
@MainActor
struct PhoneTests {
    static func waitFor(_ condition: @MainActor () -> Bool) async throws {
        for _ in 0..<800 {
            if condition() { return }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        preconditionFailure("Timed out waiting for a phone model transition")
    }

    static func render(_ view: some View, _ name: String, width: CGFloat = 390,
                       dark: Bool = false, size: DynamicTypeSize = .large) throws {
        guard CommandLine.arguments.count == 2 else { return }
        let panel = view
            .environment(\.colorScheme, dark ? .dark : .light)
            .environment(\.locale, Locale(identifier: "ja_JP"))
            .environment(\.dynamicTypeSize, size)
            .frame(width: width)
            .fixedSize(horizontal: false, vertical: true)
        let renderer = ImageRenderer(content: panel)
        guard let image = renderer.cgImage, let png = NSBitmapImageRep(cgImage: image)
            .representation(using: .png, properties: [:]) else { preconditionFailure("Missing render") }
        try png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent(name + ".png"))
    }

    static func verifyStorage(_ store: SessionStore) async throws {
        let source = TestSource()
        let space = TestSpace()
        var timer = [Bool]()
        let phone = PhoneModel(store: store, storage: RecordingStorage { _ in space.read() },
                               setIdleTimerDisabled: { timer.append($0) }) { source }
        phone.setActive(true)
        phone.chooseDisplay(true)
        let before = try store.history().count
        phone.start()
        try await waitFor { phone.phase == .idle }
        let after = try store.history().count
        precondition(before == after && source.starts.isEmpty && phone.startFailure == .lowStorage)
        precondition(!phone.keepDisplayOn && timer.isEmpty)
        try render(RecorderPanel(model: phone) {}, "storage-blocked", width: 320, size: .accessibility3)

        space.set(RecordingStorage.startBytes)
        phone.chooseDisplay(true)
        phone.start()
        try await waitFor { source.starts == [50] }
        precondition(phone.startFailure == nil && timer == [true])
        space.set(RecordingStorage.recordingBytes - 1)
        for _ in 0..<450 where phone.phase == .recording {
            source.send(0)
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        precondition(phone.phase != .recording)
        try await waitFor { phone.phase == .idle }
        guard let result = phone.result else { preconditionFailure("No completion") }
        precondition(result.reason == .lowStorage, "Unexpected ending \(result.reason)")
        precondition(result.finalized && result.frames > 0)
        precondition(!phone.keepDisplayOn && timer == [true, false])
        guard let saved = try store.history().first(where: {
            $0.id.standardizedFileURL.path == result.directory.standardizedFileURL.path
        }) else { preconditionFailure("Missing storage stop in history") }
        precondition(saved.reason == .lowStorage && saved.canShare && saved.frames == result.frames)
        try render(RecorderPanel(model: phone) {}, "storage-interrupted", width: 320, dark: true)
        try render(SavedSessionRow(session: saved, busy: false, preparing: false, request: { _ in }, cancel: {})
                    .padding().background(Color.white), "storage-saved", width: 320)
        let file = try store.export(saved)
        file.discard()
        let marker = saved.id.appendingPathComponent("end.json")
        let original = try Data(contentsOf: marker)
        var fields = try JSONSerialization.jsonObject(with: original) as! [String: Any]
        fields["stop_detail"] = 1
        try JSONSerialization.data(withJSONObject: fields).write(to: marker)
        let legacy = SavedSession(directory: saved.id)
        precondition(legacy.reason == .interrupted && legacy.canShare)
        fields["stop_detail"] = "low_storage"
        fields["reason"] = "stopped"
        try JSONSerialization.data(withJSONObject: fields).write(to: marker)
        precondition(SavedSession(directory: saved.id).reason == .stopped)
        try original.write(to: marker)

        space.set(RecordingStorage.startBytes)
        phone.chooseDisplay(true)
        phone.start()
        try await waitFor { source.starts == [50, 50] }
        precondition(timer == [true, false, true])
        source.send(0)
        phone.setActive(false)
        precondition(!phone.keepDisplayOn && timer == [true, false, true, false])
        phone.setActive(true)
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .interrupted && timer == [true, false, true, false])
    }

    static func checkPlacementMetadata(_ session: SavedSession) throws {
        let url = session.id.appendingPathComponent("metadata.json")
        let original = try Data(contentsOf: url)
        var meta = try JSONSerialization.jsonObject(with: original) as! [String: Any]
        precondition(meta["placement"] as? [String: String] == [
            "source": "self_reported", "position": "chest", "top_edge": "down", "attachment": "fixed"
        ])
        for key in ["placement", "app_version", "app_build"] { meta.removeValue(forKey: key) }
        try JSONSerialization.data(withJSONObject: meta).write(to: url)
        let legacy = SavedSession(directory: session.id)
        precondition(legacy.placement == nil && legacy.recordingApp == RecordingApp(version: nil, build: nil))
        precondition(legacy.canShare && legacy.timing != nil)
        var values = Placement().fields
        values["top_edge"] = "unsupported"
        meta["placement"] = values
        meta["app_version"] = "1.invalid.3"
        meta["app_build"] = "42"
        try JSONSerialization.data(withJSONObject: meta).write(to: url)
        let edited = SavedSession(directory: session.id)
        precondition(edited.placement == nil && edited.recordingApp == RecordingApp(version: nil, build: "42"))
        precondition(edited.canShare && edited.frames == session.frames)
        precondition(RecordingApp(version: "1.2.3", build: "4..5").build == nil)
        precondition(Placement(fields: Placement().fields) == Placement())
        try original.write(to: url)
    }

    static func main() async throws {
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let store = SessionStore(records: root.appendingPathComponent("records", isDirectory: true),
                                 temporary: root.appendingPathComponent("exports", isDirectory: true))
        try manager.createDirectory(at: store.temporary, withIntermediateDirectories: true)
        defer { try? manager.removeItem(at: root) }
        try await verifyEstimates(store)
        let missing = PhoneModel(store: store) { TestSource(available: false) }
        missing.setActive(true)
        missing.chooseDisplay(true)
        precondition(!missing.keepDisplayOn)
        missing.start()
        precondition(missing.phase == .idle && !missing.available)
        try render(RecorderPanel(model: missing) {}, "unavailable", width: 320, dark: true)
        let source = TestSource()
        let app = RecordingApp(version: "1.2.3", build: "27")
        var timer = [Bool]()
        let phone = PhoneModel(store: store, recordingApp: app,
                               setIdleTimerDisabled: { timer.append($0) }) { source }
        phone.chooseDisplay(true)
        precondition(!phone.keepDisplayOn)
        precondition(phone.placement == Placement() && phone.placement.summary.isEmpty)
        phone.start()
        precondition(phone.phase == .idle && phone.rate == 50)
        phone.setActive(true)
        try render(RecorderPanel(model: phone) {}, "ready")
        try render(RecorderPanel(model: phone) {}, "large-text", width: 320, size: .accessibility3)
        phone.chooseDisplay(true)
        try render(RecorderPanel(model: phone) {}, "display-on", width: 320, size: .accessibility3)
        phone.setActive(false)
        phone.setActive(true)
        precondition(!phone.keepDisplayOn && timer.isEmpty)
        phone.chooseDisplay(true)
        phone.start()
        phone.setActive(false)
        phone.setActive(true)
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .interrupted && source.starts.isEmpty)
        precondition(!phone.keepDisplayOn && timer.isEmpty)
        phone.start()
        phone.stop()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .error && source.starts.isEmpty)
        phone.select(100)
        phone.select(77)
        let placement = Placement(position: .chest, topEdge: .down, attachment: .fixed)
        phone.place(placement)
        precondition(phone.placement.summary == "胸・下向き・固定")
        try render(PlacementControls(model: phone, expanded: true).padding().background(Color.white),
                   "placement", width: 320)
        try render(PlacementControls(model: phone, expanded: true, editing: "position").padding().background(Color.black),
                   "placement-large", width: 320, dark: true, size: .accessibility3)
        phone.chooseDisplay(true)
        phone.start()
        phone.chooseDisplay(false)
        precondition(phone.keepDisplayOn && timer.isEmpty)
        phone.place(Placement())
        precondition(phone.phase == .preparing && phone.placement == placement)
        phone.start()
        phone.select(25)
        try await waitFor { source.starts == [100] }
        for _ in 0..<3 {
            source.send(0)
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        try await waitFor { phone.progress?.accepted == 3 }
        precondition(phone.phase == .recording && phone.rate == 100)
        phone.place(Placement())
        phone.chooseDisplay(false)
        precondition(phone.keepDisplayOn && timer == [true])
        precondition(phone.placement == placement)
        try render(RecorderPanel(model: phone) {}, "recording", dark: true)
        phone.stop()
        phone.place(Placement())
        precondition(phone.phase == .finishing && phone.placement == placement)
        precondition(!phone.keepDisplayOn && timer == [true, false])
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .stopped && phone.result?.frames == 3)
        precondition(phone.result?.finalized == true)
        try render(RecorderPanel(model: phone) {}, "saved")
        phone.setActive(true)
        phone.select(25)
        let next = Placement(position: .backpack, topEdge: .right, attachment: .loose)
        phone.place(next)
        try render(RecorderPanel(model: phone) {}, "placement-selected", width: 320, size: .accessibility3)
        phone.start()
        try await waitFor { source.starts == [100, 25] }
        precondition(!phone.keepDisplayOn && timer == [true, false])
        source.send(0)
        source.send(1)
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        phone.setActive(true)
        precondition(phone.result?.reason == .interrupted && phone.result?.frames == 1)
        precondition(phone.result?.finalized == true && phone.phase == .idle)
        try render(RecorderPanel(model: phone) {}, "interrupted", width: 320)

        let incomplete = store.records.appendingPathComponent("ski-session-unfinished", isDirectory: true)
        try manager.createDirectory(at: incomplete, withIntermediateDirectories: false)
        let history = HistoryModel(store: store)
        await history.reload()
        guard let logs = history.sessions, logs.count == 5,
              let clean = logs.first(where: { $0.reason == .stopped }),
              let partial = logs.first(where: { $0.reason == .interrupted && $0.canShare }),
              let unfinished = logs.first(where: { $0.reason == nil }) else {
            preconditionFailure("Missing session state")
        }
        precondition(clean.rate == 100 && clean.frames == 3 && partial.rate == 25)
        precondition(clean.placement == placement && partial.placement == next)
        precondition(clean.recordingApp == app && partial.recordingApp == app)
        precondition(unfinished.placement == nil && unfinished.recordingApp.version == nil)
        try render(SavedSessionRow(session: partial, busy: false, preparing: false, request: { _ in }, cancel: {})
            .padding().background(Color.black), "placement-history", width: 320, dark: true, size: .accessibility3)
        try checkPlacementMetadata(clean)
        precondition(clean.timing?.frames == 3 && clean.timing?.maxDelayNs == 0)
        precondition(partial.timing?.frames == 1 && partial.timing?.measuredHz == nil)
        precondition(partial.timing?.maxIntervalNs == nil)
        let marker = clean.id.appendingPathComponent("end.json")
        let originalMarker = try Data(contentsOf: marker)
        var end = try JSONSerialization.jsonObject(with: originalMarker) as! [String: Any]
        var timing = end["timing"] as! [String: Any]
        let stored = end
        timing["gaps"] = 10
        for value: Any? in [nil, "missing", timing] {
            end["timing"] = value
            try JSONSerialization.data(withJSONObject: end).write(to: marker)
            let loaded = SavedSession(directory: clean.id)
            precondition(loaded.frames == 3 && loaded.timing == nil && loaded.canShare)
        }
        // Exercise the arithmetic checks independently of accidental disk corruption.
        func checked(_ fields: [String: Any], for directory: URL) throws -> Data {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            let raw = try JSONSerialization.data(withJSONObject: fields["timing"]!)
            let summary = try decoder.decode(FrameTiming.self, from: raw)
            let id = String(directory.lastPathComponent.dropFirst("ski-session-".count))
            var result = fields
            result["timing_check"] = summary.check(session: id, elapsedNs: Int64(fields["elapsed_ns"] as! String)!,
                                                    shifts: fields["clock_shifts"] as! Int)
            return try JSONSerialization.data(withJSONObject: result)
        }
        // A plausible maximum cannot be distinguished by arithmetic checks alone.
        for change in ["timing_check", "clock_shifts", "max_delay_ns", "elapsed_ns"] {
            var edited = stored
            if change == "timing_check" { edited.removeValue(forKey: change) }
            if change == "clock_shifts" { edited[change] = 1 }
            if change == "elapsed_ns" { edited[change] = "700000000" }
            if change == "max_delay_ns" {
                var valid = stored["timing"] as! [String: Any]
                valid[change] = 1
                edited["timing"] = valid
            }
            try JSONSerialization.data(withJSONObject: edited).write(to: marker)
            let loaded = SavedSession(directory: clean.id)
            precondition(loaded.canShare && loaded.timing == nil && loaded.clockShifts == nil)
        }

        // Only the second frame can carry pairwise flags. A reversed receipt
        // across a 100 ms rise requires more than 100 ms of delivery variation.
        for (reversed, flagged, delay, valid) in [
            (true, 2, 1_000_000, false), (true, 1, 1_000_000, true),
            (false, 1, 1_000_000, false), (false, 1, 100_000_000, false),
            (false, 1, 100_000_001, true)
        ] {
            var pair = stored
            pair["frames"] = 2
            pair["samples"] = 8
            pair["elapsed_ns"] = "200000000"
            pair["timing_warnings"] = flagged
            var metrics = stored["timing"] as! [String: Any]
            metrics["frames"] = 2
            metrics["warnings"] = flagged
            metrics["reversals"] = reversed ? 1 : 0
            metrics["receipt_reversals"] = 1
            metrics["max_delay_ns"] = delay
            metrics["max_interval_ns"] = reversed ? nil : 100_000_000
            metrics["span_ns"] = reversed ? nil : 100_000_000
            pair["timing"] = metrics
            try checked(pair, for: clean.id).write(to: marker)
            let loaded = SavedSession(directory: clean.id)
            precondition(loaded.canShare && (loaded.timing != nil) == valid)
        }
        // Three ordered frames give exactly two intervals. At least one is the reported maximum.
        end["elapsed_ns"] = "700000000"
        for (gaps, span, valid) in [
            (2, 400_000_000, false), (2, 550_000_000, false), (2, 550_000_001, true),
            (2, 600_000_000, true), (2, 600_000_001, false),
            (1, 300_000_000, false), (1, 300_000_001, true), (1, 550_000_000, true),
            (1, 550_000_001, false)
        ] {
            end["timing_warnings"] = gaps
            timing["warnings"] = gaps
            timing["gaps"] = gaps
            timing["max_delay_ns"] = 0
            timing["max_interval_ns"] = 300_000_000
            timing["span_ns"] = span
            end["timing"] = timing
            try checked(end, for: clean.id).write(to: marker)
            let loaded = SavedSession(directory: clean.id)
            precondition(loaded.canShare && (loaded.timing != nil) == valid)
        }
        // Recreate a plausible end marker with a single receipt outside its declared duration.
        let single = partial.id.appendingPathComponent("end.json")
        let bytes = try Data(contentsOf: single)
        var markerFields = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
        var receipt = markerFields["timing"] as! [String: Any]
        markerFields["elapsed_ns"] = "80000000"
        for early in [false, true] {
            let warnings = early ? 1 : 0
            markerFields["timing_warnings"] = warnings
            receipt["warnings"] = warnings
            receipt["early_receipts"] = warnings
            receipt["max_delay_ns"] = early ? nil : 1_000_000_000
            receipt["max_early_ns"] = early ? 1_000_000_000 : nil
            markerFields["timing"] = receipt
            try checked(markerFields, for: partial.id).write(to: single)
            let outOfRange = SavedSession(directory: partial.id)
            precondition(outOfRange.canShare && outOfRange.timing == nil)
        }
        for (measuredBefore, receivedBefore, early, valid) in [
            (0, 1, 0, false), (1, 0, 0, false), (1, 0, 1, false),
            (1, 1, 0, true), (0, 1, 1, true), (1, 1, 1, true)
        ] {
            markerFields["timing_warnings"] = 1
            receipt["warnings"] = 1
            receipt["before_start"] = measuredBefore
            receipt["receipt_before_start"] = receivedBefore
            receipt["early_receipts"] = early
            receipt["max_delay_ns"] = early == 0 ? 0 : nil
            receipt["max_early_ns"] = early == 0 ? nil : 1
            markerFields["timing"] = receipt
            try checked(markerFields, for: partial.id).write(to: single)
            let loaded = SavedSession(directory: partial.id)
            precondition(loaded.canShare && (loaded.timing != nil) == valid)
        }
        try bytes.write(to: single)
        try originalMarker.write(to: marker)
        if let valid = clean.timing {
            try render(TimingDetails(timing: valid, shifts: 0).padding()
                .background(PhonePalette(.dark).background), "quality-dark", width: 320, dark: true)
        }
        var uneven = FrameTiming()
        _ = uneven.append(measured: 0, received: 3_000_000, start: 0, first: nil, previous: nil)
        _ = uneven.append(measured: 278_000_000, received: 275_000_000, start: 0,
                          first: 0, previous: (0, 3_000_000))
        precondition(uneven.gaps == 1 && uneven.earlyReceipts == 1 && uneven.warnings == 1)
        try render(TimingDetails(timing: uneven, shifts: 1).padding().background(Color.white),
                   "quality-large-text", width: 320, size: .accessibility3)
        precondition(logs.filter(\.canShare).count == 2)
        try render(VStack(alignment: .leading) {
            ForEach(logs) { session in
                SavedSessionRow(session: session, busy: false, preparing: false, request: { _ in }, cancel: {})
                Divider()
            }
        }.padding().background(Color.white), "history")
        history.export(unfinished)
        precondition(history.preparing == nil && history.share == nil)
        history.export(clean)
        history.cancel()
        history.export(partial)
        try await waitFor { history.share != nil || history.error != nil }
        guard let file = history.share?.id else { preconditionFailure("Missing ZIP") }
        precondition(manager.fileExists(atPath: file.path))
        history.closeShare()
        precondition(!manager.fileExists(atPath: file.path))
        try await waitFor { (try? manager.contentsOfDirectory(atPath: store.temporary.path).isEmpty) == true }
        let channel = clean.id.appendingPathComponent("gravity.csv")
        let original = try Data(contentsOf: channel)
        try Data("invalid\n".utf8).write(to: channel)
        history.export(clean)
        try await waitFor { history.error != nil }
        precondition(history.share == nil && manager.fileExists(atPath: channel.path))
        try original.write(to: channel)
        history.export(clean)
        try await waitFor { history.share != nil || history.error != nil }
        precondition(history.share != nil && history.error == nil)
        history.closeShare()
        let remaining = try manager.contentsOfDirectory(atPath: store.temporary.path)
        precondition(remaining.isEmpty && manager.fileExists(atPath: channel.path))
        try await checkNotes(store, clean: clean, partial: partial)
        try await verifyStorage(store)
        try await checkBusyStart(store)
        try await checkTrials(store)
        try await checkAcceleration(store)
        try await checkPresets(store)
        try await checkSensorOptions(store)
        try await checkAltitude(store)
        try await checkTravel(store)
        try await checkRemoval(store)
        try await checkDevice(store)
        try await checkRecovery(store)
        try await checkMarkers(store)
        try await checkIntervals(store)
        print("Verified phone availability, foreground loss, storage, stop races, rates, late callbacks, history and ZIP lifetime.")
    }
}
