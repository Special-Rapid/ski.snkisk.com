import Foundation
import SkiMotionArchive
import SwiftUI
import ZIPFoundation

@MainActor
private final class TravelAccessStub: TravelPermissionSource {
    var travelAccess = TravelAccess.undecided
    var pending: (@MainActor () -> Void)?
    var requests = 0
    var inputs: [TravelStub] = []

    func requestTravelAccess(_ reply: @escaping @MainActor () -> Void) {
        precondition(pending == nil)
        requests += 1
        pending = reply
    }

    func cancelTravelAccess() { pending = nil }

    func makeTravelSource() -> any TravelSource {
        let input = TravelStub()
        inputs.append(input)
        return input
    }
}

private final class TravelStub: TravelSource, @unchecked Sendable {
    private let lock = NSLock()
    private var receive: (@Sendable (TravelEvent) -> Void)?
    var callback: (@Sendable (TravelEvent) -> Void)? { lock.withLock { receive } }

    func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void) {
        lock.withLock { self.receive = receive }
    }

    func stopTravel() { lock.withLock { self.receive = nil } }

    func emit() {
        let stamp = MotionTime.now()
        callback?(.fix(TravelFix(measured: stamp.utc, receipt: stamp,
                                 speed: 0, speedAccuracy: 1, course: -1, courseAccuracy: -1,
                                 horizontalAccuracy: 9, simulated: true, accessory: false)))
    }
}

extension PhoneTests {
    static func checkTravel(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("travel", isDirectory: true),
                                 temporary: parent.temporary)
        let source = PairedSource()
        let altitude = PhoneAltitudeInput()
        let access = TravelAccessStub()
        let phone = PhoneModel(store: store, altitudeInput: altitude, travelInput: access) { source }
        phone.requestTravel()
        precondition(!phone.checkingAccess && access.requests == 0)
        for setting in [TravelAccess.denied, .restricted, .reducedAccuracy, .unavailable] {
            access.travelAccess = setting
            phone.setActive(true)
            phone.requestTravel()
            phone.chooseTravel(true)
            precondition(phone.travelAccess == setting && !phone.selectedTravel && access.requests == 0)
            if setting == .reducedAccuracy {
                try render(TravelOption(model: phone).padding().background(PhonePalette(.light).background),
                           "travel-reduced", width: 320)
            }
        }
        phone.start()
        try await waitFor { source.started }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let ordinary = try store.history().first!
        precondition(ordinary.canShare && !ordinary.canShareTravel && !ordinary.requestedTravel && ordinary.travel == nil && access.inputs.isEmpty)

        access.travelAccess = .undecided
        phone.setActive(true)
        try render(TravelOption(model: phone).padding().background(PhonePalette(.light).background),
                   "travel-permission", width: 320)
        phone.requestAccess()
        phone.requestTravel()
        precondition(phone.checking == .altitude && access.requests == 0)
        phone.cancelAccess()
        phone.requestTravel()
        let old = access.pending!
        phone.requestTravel()
        phone.requestAccess()
        phone.startTrial()
        phone.start()
        phone.chooseTravel(true)
        precondition(phone.checking == .travel && access.requests == 1 && altitude.pending == nil)
        precondition(phone.phase == .idle && !phone.testing && !phone.selectedTravel && !source.started)
        phone.cancelAccess()
        precondition(access.pending == nil && !phone.checkingAccess)
        phone.requestTravel()
        old()
        precondition(phone.checking == .travel && access.requests == 2)
        phone.setActive(false)
        access.travelAccess = .authorized
        phone.setActive(true)
        precondition(!phone.checkingAccess && !phone.selectedTravel && access.pending == nil)
        phone.chooseTravel(true)
        phone.setActive(false)
        precondition(!phone.selectedTravel)
        phone.setActive(true)
        phone.chooseTravel(true)
        precondition(phone.selectedTravel)
        try render(TravelOption(model: phone).padding().background(PhonePalette(.dark).background),
                   "travel-selected", width: 320, dark: true, size: .accessibility3)
        phone.start()
        try await waitFor { source.started && access.inputs.first?.callback != nil }
        source.emit()
        let first = access.inputs[0]
        let late = first.callback
        first.emit()
        try await waitFor { phone.progress?.travel == .receiving }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle && first.callback == nil }
        precondition(!phone.selectedTravel && phone.result?.travel == .finished)
        try render(RecorderPanel(model: phone) {}, "travel-complete", width: 320)
        let row = SavedSession(directory: phone.result!.directory)
        precondition(row.requestedTravel && row.travel?.speeds == 1 && row.travel?.courses == 0 && row.canShare)
        try render(SavedTravel(summary: row.travel).padding().background(PhonePalette(.light).background),
                   "travel-history", width: 320)
        try await addSkiFields(row, in: store)
        try await checkTravelShare(row, store)
        let summary = row.id.appendingPathComponent("travel.json")
        let bytes = try Data(contentsOf: summary)
        let changed = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
        let invalidFields: [(String, Any)] = [
            ("speeds", 2), ("sessionID", "other"), ("held", -1),
            ("status", "receiving"), ("status", "limitReached")
        ]
        for (key, value) in invalidFields {
            var invalid = changed
            invalid[key] = value
            try JSONSerialization.data(withJSONObject: invalid).write(to: summary)
            let reread = SavedSession(directory: row.id)
            precondition(reread.requestedTravel && reread.travel == nil && reread.canShare)
        }
        try bytes.write(to: summary, options: .atomic)
        let log = row.id.appendingPathComponent("travel.jsonl")
        let contents = try Data(contentsOf: log)
        let files = FileManager.default
        func checkMissingDetail() {
            let reread = SavedSession(directory: row.id)
            precondition(reread.requestedTravel && reread.travel == nil && reread.canShare)
        }
        try Data().write(to: log, options: .atomic)
        checkMissingDetail()
        try files.removeItem(at: log)
        checkMissingDetail()
        try files.createDirectory(at: log, withIntermediateDirectories: false)
        checkMissingDetail()
        try files.removeItem(at: log)
        try files.createSymbolicLink(at: log, withDestinationURL: summary)
        checkMissingDetail()
        try files.removeItem(at: log)
        try contents.write(to: log, options: .atomic)
        precondition(SavedSession(directory: row.id).travel?.speeds == 1)
        phone.chooseTravel(true)
        phone.start()
        try await waitFor { source.started && access.inputs.count == 2 && access.inputs[1].callback != nil }
        late?(.denied)
        source.emit()
        let next = access.inputs[1]
        next.emit()
        next.callback?(.reducedAccuracy)
        try await waitFor { next.callback == nil && phone.progress?.travel == .reducedAccuracy }
        precondition(phone.phase == .recording)
        source.emit()
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .interrupted && phone.result?.travel == .reducedAccuracy)
        let stopped = SavedSession(directory: phone.result!.directory)
        precondition(!stopped.canShareTravel && stopped.travel?.speeds == 1 && stopped.travel?.status == .reducedAccuracy)
        precondition(!phone.selectedTravel)

        access.travelAccess = .undecided
        let slow = PhoneModel(store: store, travelInput: access, permissionTimeoutNs: 10_000_000) { source }
        slow.setActive(true)
        slow.requestTravel()
        try await waitFor { !slow.checkingAccess }
        precondition(slow.travelTimedOut && access.pending == nil && !slow.selectedTravel)
        slow.requestTravel()
        access.travelAccess = .authorized
        access.pending?()
        precondition(!slow.travelTimedOut && !slow.selectedTravel && slow.travelAccess == .authorized)
        slow.chooseTravel(true)
        slow.start()
        try await waitFor { source.started && access.inputs.count == 3 && access.inputs[2].callback != nil }
        source.emit()
        slow.setActive(false)
        try await waitFor { slow.phase == .idle && access.inputs[2].callback == nil }
        precondition(slow.result?.reason == .interrupted && !slow.selectedTravel)
        print("Verified one-session travel permission, late callbacks, withdrawal, history and foreground stop.")
    }

    private static func checkTravelShare(_ row: SavedSession, _ store: SessionStore) async throws {
        let fm = FileManager.default
        let log = row.id.appendingPathComponent("travel.jsonl")
        let bytes = try Data(contentsOf: log)
        let summary = row.id.appendingPathComponent("travel.json")
        let report = try Data(contentsOf: summary)
        precondition(row.canShareTravel)
        let model = HistoryModel(store: store)
        await model.reload()
        func folders() throws -> Set<String> {
            Set(try fm.contentsOfDirectory(atPath: store.temporary.path).filter { $0.hasPrefix("ski-share-") })
        }
        let before = try folders()
        let view = SavedSessionRow(session: row, busy: false, preparing: false, request: { _ in }, cancel: {},
                                   requestTravel: {}, inspect: {})
        try render(view.padding().background(PhonePalette(.light).background), "travel-sharing", width: 320)
        try render(view.padding().background(PhonePalette(.dark).background), "travel-sharing-large",
                   width: 320, dark: true, size: .accessibility3)
        let standard = try store.export(row)
        let ordinary = try Archive(url: standard.id, accessMode: .read)
        precondition(ordinary["travel.csv"] == nil && ordinary.map(\.path).count == 7)
        precondition((try? store.export(row, travelOnly: true)) == nil)
        standard.discard()
        precondition((try? store.export(row, sensor: .altimeter, travelOnly: true)) == nil)
        precondition((try? store.export(row, recovering: true, travelOnly: true)) == nil)

        model.exportTravel(row)
        precondition(model.preparing?.travelOnly == true && model.busy)
        model.cancel()
        // Release any result that was already in flight on the background worker.
        try await waitFor { SessionUse(store, exclusive: true) != nil && (try? folders()) == before }
        precondition(model.share == nil && !model.busy)
        var fields = try JSONSerialization.jsonObject(with: report) as! [String: Any]
        fields["status"] = "reducedAccuracy"
        try JSONSerialization.data(withJSONObject: fields).write(to: summary)
        let partial = SavedSession(directory: row.id)
        let message = ShareRequest(session: partial, sensor: nil, travelOnly: true)
        precondition(partial.canShareTravel && message.message.contains("停止理由は共有しません"))
        precondition(!message.message.contains(TravelStatus.reducedAccuracy.message))
        fields["status"] = "lowStorage"
        try JSONSerialization.data(withJSONObject: fields).write(to: summary)
        let low = SavedSession(directory: row.id)
        precondition(low.canShareTravel && low.travel?.status == .lowStorage)
        let limited = ShareRequest(session: low, sensor: nil, travelOnly: true)
        precondition(limited.message == message.message && !limited.message.contains("空き容量"))
        let saved = SavedSessionRow(session: low, busy: false, preparing: false, request: { _ in }, cancel: {},
                                    requestTravel: {}, inspect: {})
        try render(saved.padding().background(PhonePalette(.dark).background), "travel-stop-history",
                   width: 320, dark: true, size: .accessibility3)
        let notice = Text(limited.message).foregroundStyle(PhonePalette(.light).ink)
        try render(notice.padding().background(PhonePalette(.light).background), "travel-stop-message",
                   width: 320, size: .accessibility3)
        // A change to another private reason invalidates the selection even
        // when the resulting share prompt would be identical.
        model.exportTravel(partial)
        try await waitFor { model.preparing == nil }
        precondition(model.error != nil && model.share == nil)
        model.exportTravel(row)
        try await waitFor { model.preparing == nil }
        precondition(model.error != nil && model.share == nil)
        fields["status"] = "writeFailed"
        try JSONSerialization.data(withJSONObject: fields).write(to: summary)
        let failed = SavedSession(directory: row.id)
        precondition(!failed.canShareTravel && failed.canShare)
        model.exportTravel(failed)
        precondition(!model.busy)
        try report.write(to: summary, options: .atomic)

        model.exportTravel(row)
        guard let dialog = model.preparing else { preconditionFailure("Missing travel selection") }
        precondition(dialog.title.contains("速度と進行方向だけ") && dialog.message.contains("進行方向は0件"))
        precondition(dialog.message.contains("移動の様子") && dialog.message.contains("無効な値"))
        try await waitFor { model.share != nil || model.error != nil }
        guard let file = model.share else { preconditionFailure("Travel ZIP not available") }
        precondition(file.id.lastPathComponent.hasPrefix("SkiMotion-Travel-") && model.busy)
        precondition(SessionUse(store) == nil)
        let copy = store.temporary.appendingPathComponent("travel-copy.zip")
        try fm.copyItem(at: file.id, to: copy)
        model.closeShare()
        precondition(!fm.fileExists(atPath: file.id.path) && SessionUse(store) != nil)
        try checkNoConditions(copy)
        let archive = try Archive(url: copy, accessMode: .read)
        precondition(archive["travel.csv"] != nil && archive["gravity.csv"] == nil && archive.map(\.path).count == 3)
        let after = try folders()
        let unchanged = try Data(contentsOf: log)
        precondition(unchanged == bytes && before == after)
        print("Verified separate travel share, selection, cancellation, stale summaries and independent copies.")
    }
}
