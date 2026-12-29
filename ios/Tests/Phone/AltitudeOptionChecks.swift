import Foundation
import SwiftUI

final class PhoneAltitudeInput: AltitudePermissionSource, @unchecked Sendable {
    private let lock = NSLock()
    private var state: AltitudeAccess = .undecided
    private var query: (@Sendable () -> Void)?
    private var readings: (@Sendable (AltitudeReading?) -> Void)?
    private var inquiries = 0
    private var starts = 0
    private var stops = 0

    var altitudeAccess: AltitudeAccess { lock.withLock { state } }
    var pending: (@Sendable () -> Void)? { lock.withLock { query } }
    var counts: (Int, Int, Int) { lock.withLock { (inquiries, starts, stops) } }
    func set(_ access: AltitudeAccess) { lock.withLock { state = access } }

    func requestAltitudeAccess(_ reply: @escaping @Sendable () -> Void) {
        lock.withLock {
            precondition(state == .undecided && query == nil && readings == nil)
            query = reply
            inquiries += 1
        }
    }

    func startAltitude(_ receive: @escaping @Sendable (AltitudeReading?) -> Void) {
        lock.withLock {
            precondition(state == .authorized && query == nil && readings == nil)
            readings = receive
            starts += 1
        }
    }

    func send(_ meters: Double) {
        let stamp = MotionTime.now()
        let read = lock.withLock { readings }
        precondition(read != nil)
        read?(AltitudeReading(measured: stamp.uptime, receipt: stamp, relativeMeters: meters, kilopascals: 101))
    }

    func stopAltitude() {
        lock.withLock {
            precondition(query != nil || readings != nil)
            query = nil
            readings = nil
            stops += 1
        }
    }
}

extension PhoneTests {
    static func checkAltitude(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("altitude", isDirectory: true),
                                 temporary: parent.temporary)
        let source = PairedSource()
        let input = PhoneAltitudeInput()
        let phone = PhoneModel(store: store, altitudeInput: input) { source }
        phone.requestAccess()
        precondition(!phone.checkingAccess)
        for state in [AltitudeAccess.unavailable, .denied, .restricted] {
            input.set(state)
            phone.setActive(true)
            phone.requestAccess()
            phone.chooseAltitude(true)
            precondition(phone.altitudeAccess == state && !phone.selectedAltitude && !phone.checkingAccess)
            if state == .denied { try render(RecorderPanel(model: phone) {}, "altitude-denied", width: 320) }
        }
        input.set(.undecided)
        phone.setActive(true)
        try render(RecorderPanel(model: phone) {}, "altitude-permission", width: 320)
        phone.requestAccess()
        phone.requestAccess()
        phone.start()
        phone.startTrial()
        phone.chooseAltitude(true)
        precondition(phone.checkingAccess && !phone.selectedAltitude && !phone.testing && phone.phase == .idle)
        precondition(input.counts == (1, 0, 0))
        let stale = input.pending!
        phone.cancelAccess()
        precondition(!phone.checkingAccess && input.counts == (1, 0, 1))
        phone.requestAccess()
        stale()
        try await Task.sleep(nanoseconds: 20_000_000)
        precondition(phone.checkingAccess && input.counts == (2, 0, 1))
        phone.setActive(false)
        precondition(phone.checkingAccess && !phone.selectedAltitude)
        input.set(.authorized)
        phone.setActive(true)
        precondition(phone.altitudeAccess == .authorized && !phone.checkingAccess && !phone.selectedAltitude)
        precondition(input.counts == (2, 0, 2))
        let noRecordings = try store.history()
        precondition(noRecordings.isEmpty)
        phone.chooseAltitude(true)
        phone.setActive(false)
        phone.setActive(true)
        precondition(!phone.selectedAltitude)
        input.set(.undecided)
        phone.requestAccess()
        input.set(.denied)
        input.pending?()
        try await waitFor { !phone.checkingAccess }
        precondition(!phone.selectedAltitude && phone.altitudeAccess == .denied && input.counts == (3, 0, 3))

        let slow = PhoneAltitudeInput()
        let waiting = PhoneModel(store: store, altitudeInput: slow, permissionTimeoutNs: 1_000_000) { source }
        waiting.setActive(true)
        waiting.requestAccess()
        try await waitFor { !waiting.checkingAccess }
        precondition(waiting.accessTimedOut && slow.counts == (1, 0, 1))
        waiting.requestAccess()
        slow.set(.authorized)
        slow.pending?()
        try await waitFor { !waiting.checkingAccess }
        precondition(!waiting.accessTimedOut && !waiting.selectedAltitude && slow.counts == (2, 0, 2))

        input.set(.authorized)
        phone.setActive(true)
        phone.chooseAltitude(true)
        try render(RecorderPanel(model: phone) {}, "altitude-selected", width: 320, dark: true, size: .accessibility3)
        phone.start()
        phone.chooseAltitude(false)
        phone.requestAccess()
        try await waitFor { source.started && input.counts.1 == 1 }
        source.emit()
        input.send(0.125)
        try await waitFor { phone.progress?.altitude == .receiving }
        try render(RecorderPanel(model: phone) {}, "altitude-live", width: 320)
        source.emit()
        input.send(-2)
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.altitude == .finished && !phone.selectedAltitude && input.counts == (3, 1, 4))
        let history = HistoryModel(store: store)
        await history.reload()
        let row = history.sessions!.first!
        try await addSkiFields(row, in: store)
        precondition(row.canShare && row.requestedAltitude && row.canShare(.altimeter))
        precondition(row.altitude?.timing.frames == 2 && row.altitude?.firstRelativeMeters == 0.125)
        let view = SavedSessionRow(session: row, busy: false, preparing: false, request: { _ in }, cancel: {},
                                   note: history.notes[row.id], editNote: {}, inspect: {})
        try render(view.padding().background(PhonePalette(.light).background), "altitude-history", width: 320)
        history.export(row, sensor: .altimeter)
        let sharing = history.preparing!
        precondition(sharing.title.contains("相対高度と気圧") && sharing.message.contains("周囲の環境"))
        history.cancel()
        try await waitFor { !history.busy }
        history.export(row, sensor: .altimeter)
        try await waitFor { history.share != nil || history.error != nil }
        let archive = history.share!.id
        try checkNoConditions(archive)
        precondition(archive.lastPathComponent.hasPrefix("SkiMotion-Altimeter-"))
        history.closeShare()
        precondition(!FileManager.default.fileExists(atPath: archive.path))
        let summary = row.id.appendingPathComponent("altimeter.json")
        let original = try Data(contentsOf: summary)
        for (key, bad) in [("units", ["m", "hPa"] as Any), ("referenceElapsedNs", -1 as Any),
                           ("sessionID", "other" as Any), ("status", "sensorError" as Any)] {
            var fields = try JSONSerialization.jsonObject(with: original) as! [String: Any]
            fields[key] = bad
            try JSONSerialization.data(withJSONObject: fields).write(to: summary)
            let changed = SavedSession(directory: row.id)
            precondition(!changed.canShare(.altimeter) && changed.canShare)
        }
        try original.write(to: summary)
        await history.inspect(row)
        let plan = history.removal!
        precondition(plan.includesAltitude && plan.contents.contains("相対高度と気圧"))
        history.cancelRemoval()
        precondition(FileManager.default.fileExists(atPath: summary.path))
        await history.inspect(row)
        await history.confirmRemoval(history.removal!)
        precondition(!FileManager.default.fileExists(atPath: row.id.path))

        // Permission loss does not stop the main recording or start a new request.
        phone.chooseAltitude(true)
        input.set(.denied)
        phone.start()
        try await waitFor { source.started && phone.progress?.altitude == .notAuthorized }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let denied = SavedSession(directory: phone.result!.directory)
        precondition(denied.canShare && !denied.canShare(.altimeter) && input.counts == (3, 1, 4))
        input.set(.authorized)
        phone.setActive(true)
        phone.chooseAltitude(true)
        phone.start()
        try await waitFor { source.started && input.counts.1 == 2 }
        source.emit()
        input.send(0)
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        let interrupted = SavedSession(directory: phone.result!.directory)
        precondition(!phone.selectedAltitude && interrupted.reason == .interrupted && !interrupted.canShare(.altimeter))
        print("Verified altitude permission, independent choices, timeout, interruption, sharing and removal.")
    }
}
