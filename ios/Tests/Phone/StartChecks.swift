import Foundation
import SwiftUI

extension PhoneTests {
    static func checkBusyStart(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("start-tests", isDirectory: true),
                                 temporary: parent.temporary)
        let source = PairedSource()
        let altitude = PhoneAltitudeInput()
        altitude.set(.authorized)
        let travel = TravelAccessStub()
        travel.travelAccess = .authorized
        var display = [Bool]()
        let phone = PhoneModel(store: store, storage: RecordingStorage { _ in 1024 * 1024 * 1024 },
                               altitudeInput: altitude, travelInput: travel,
                               setIdleTimerDisabled: { display.append($0) }) { source }
        phone.setActive(true)
        phone.choose(.accelerometer, enabled: true)
        phone.start()
        try await waitFor { source.started && source.extraStarts == 1 }
        source.emit()
        source.emitAcceleration()
        phone.addMarker()
        try await waitFor { phone.progress?.markers.count == 1 && phone.progress?.acceleration == .receiving }
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let first = SavedSession(directory: phone.result!.directory)
        precondition(first.reason == .stopped && first.frames == 1 && first.canShare(.accelerometer))
        try await addSkiFields(first, in: store)

        let placement = Placement(position: .chest, topEdge: .down, attachment: .fixed)
        phone.place(placement)
        phone.select(100)
        func rejectStart(after record: SavedSession) throws {
            precondition(phone.result?.directory.standardizedFileURL == record.id)
            let before = try store.history().map(\.id)
            // The history UI can close before its worker relinquishes exclusive access.
            let owner = SessionUse(store, exclusive: true)!
            phone.chooseDisplay(true)
            phone.choose(.accelerometer, enabled: true)
            phone.chooseAltitude(true)
            phone.chooseTravel(true)
            precondition(phone.selectedTravel && phone.selectedAltitude && phone.keepDisplayOn)
            precondition(phone.selectedSensors == [.accelerometer])
            phone.start()
            precondition(phone.phase == .idle && phone.startFailure == .storeInUse)
            precondition(phone.result == nil && phone.progress == nil && !phone.keepDisplayOn)
            precondition(!phone.selectedAltitude && !phone.selectedTravel && phone.selectedSensors.isEmpty)
            precondition(phone.rate == 100 && phone.placement == placement)
            precondition(phone.altitudeAccess == .authorized && phone.travelAccess == .authorized)
            phone.start()
            precondition(phone.startFailure == .storeInUse && owner.holdsExclusive(store))
            owner.end()
            let after = try store.history().map(\.id)
            precondition(Set(before) == Set(after) && !source.started && source.extraStarts == 1)
            precondition(altitude.counts == (0, 0, 0) && travel.inputs.isEmpty && display.isEmpty)
        }
        try rejectStart(after: first)
        await phone.refreshSpace()
        try render(RecorderPanel(model: phone) {}, "start-busy", width: 320)
        try render(RecorderPanel(model: phone) {}, "start-busy-large", width: 320, dark: true, size: .accessibility3)

        // Ordinary sharing still permits a new, independent recording.
        let share = try store.export(first)
        try checkNoConditions(share.id)
        precondition(phone.phase == .idle && phone.startFailure == .storeInUse)
        phone.start()
        phone.start()
        try await waitFor { source.started }
        precondition(phone.startFailure == nil && phone.phase == .recording)
        share.discard()
        source.emit()
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        let second = SavedSession(directory: phone.result!.directory)
        precondition(second.id != first.id && second.reason == .interrupted && second.frames == 1)
        precondition(second.requestedSensors.isEmpty && !second.requestedAltitude && !second.requestedTravel)
        precondition(second.rate == 100 && second.placement == placement && second.markers == [])
        phone.setActive(true)
        try rejectStart(after: second)
        phone.start()
        try await waitFor { source.started }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let third = SavedSession(directory: phone.result!.directory)
        precondition(third.reason == .stopped && third.frames == 1 && phone.startFailure == nil)
        let records = try store.history()
        precondition(records.count == 3 && Set(records.map(\.id)) == [first.id, second.id, third.id])
        precondition(third.requestedSensors.isEmpty && !third.requestedTravel && !third.requestedAltitude)
        precondition(source.extraStarts == 1 && travel.inputs.isEmpty && display.isEmpty)
        let extra = try store.export(first, sensor: .accelerometer)
        try checkNoConditions(extra.id)
        extra.discard()
        precondition(SavedSession(directory: first.id).markers == first.markers)
        print("Verified busy starts, per-session choices, explicit retry, interruption and independent recordings.")
    }
}
