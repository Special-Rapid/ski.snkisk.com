import Foundation
import SwiftUI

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
        precondition(ordinary.canShare && !ordinary.requestedTravel && ordinary.travel == nil && access.inputs.isEmpty)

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
        precondition(stopped.travel?.speeds == 1 && stopped.travel?.status == .reducedAccuracy)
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
}
