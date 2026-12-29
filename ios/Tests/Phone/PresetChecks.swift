import Foundation
import SwiftUI
import ZIPFoundation

extension PhoneTests {
    static func checkPresets(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("preset-fixture", isDirectory: true),
                                 temporary: parent.temporary)
        let url = store.records.appendingPathComponent("motion-preset.json")
        let all = PairedSource(Set(RawSensor.allCases))
        let phone = PhoneModel(store: store) { all }
        let database = PresetStore.shared
        func open(_ phone: PhoneModel) async -> PresetEditor {
            phone.editPreset()
            let editor = phone.preset!
            await editor.load(store)
            return editor
        }
        phone.editPreset()
        precondition(phone.preset == nil)
        phone.setActive(true)
        phone.select(100)
        for sensor in RawSensor.allCases { phone.choose(sensor, enabled: true) }
        let initial = phone.currentSettings
        let first = await open(phone)
        precondition(first.snapshot == .empty && first.message == nil)
        await first.perform(.save, phone: phone)
        precondition(first.stored == initial && first.message != nil)
        let bytes = try Data(contentsOf: url)
        let record = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
        let settings = record["selection"] as! [String: Any]
        precondition(Set(record.keys) == ["schema", "revision", "selection"])
        precondition(Set(settings.keys) == ["hz", "sensors"])
        precondition((settings["sensors"] as! [String]) == RawSensor.allCases.map(\.rawValue))
        let rows = try store.history()
        precondition(rows.isEmpty)
        phone.preset = nil

        let source = PairedSource([.accelerometer])
        let altitude = PhoneAltitudeInput()
        altitude.set(.authorized)
        let access = TravelAccessStub()
        access.travelAccess = .authorized
        let later = PhoneModel(store: store, altitudeInput: altitude, travelInput: access) { source }
        later.setActive(true)
        precondition(later.rate == 50 && later.selectedSensors.isEmpty)
        later.chooseAltitude(true)
        later.chooseTravel(true)
        later.chooseDisplay(true)
        let placement = Placement(position: .chest, topEdge: .down, attachment: .fixed)
        later.place(placement)
        let before = later.estimate
        let current = await open(later)
        precondition(current.excluded == [.gyroscope, .magnetometer])
        precondition(current.applicable == MotionPreset(hz: 100, sensors: [.accelerometer]))
        precondition(later.rate == 50 && later.selectedSensors.isEmpty)
        let view = PresetContents(editor: current, choose: { _ in }, reload: {})
        try render(view.padding(22).background(PhonePalette(.light).background), "preset-recall", width: 320)
        try render(view.padding(22).background(PhonePalette(.dark).background), "preset-recall-large",
                   width: 320, dark: true, size: .accessibility3)
        later.preset = nil
        await current.perform(.recall, phone: later)
        precondition(later.rate == 50 && later.selectedSensors.isEmpty)
        let accepted = await open(later)
        await accepted.perform(.recall, phone: later)
        precondition(later.preset == nil && later.currentSettings == accepted.applicable)
        precondition(later.keepDisplayOn && later.selectedAltitude && later.selectedTravel)
        precondition(altitude.counts == (0, 0, 0) && access.requests == 0 && access.inputs.isEmpty)
        precondition(later.placement == placement && later.estimate.twoHours > before.twoHours)

        let stale = await open(later)
        phone.select(25)
        let changed = await open(phone)
        await changed.perform(.save, phone: phone)
        precondition(changed.stored?.hz == 25)
        await stale.perform(.erase, phone: later)
        precondition(stale.problem != nil && stale.snapshot == nil)
        await stale.load(store)
        precondition(stale.stored == changed.stored)
        phone.select(50)
        let newer = await open(phone)
        await newer.perform(.save, phone: phone)
        await stale.perform(.recall, phone: later)
        precondition(later.rate == 100 && stale.problem != nil)
        later.preset = nil
        let edited = await open(later)
        later.select(25)
        await edited.perform(.recall, phone: later)
        precondition(later.rate == 25 && later.preset == nil)
        let abandoned = await open(later)
        later.setActive(false)
        later.setActive(true)
        await abandoned.perform(.recall, phone: later)
        precondition(later.selectedSensors.isEmpty && !later.keepDisplayOn && !later.selectedTravel)
        let waiting = await open(later)
        later.startTrial()
        later.editPreset()
        precondition(later.testing && later.preset == nil)
        await waiting.perform(.recall, phone: later)
        precondition(later.rate == 25)
        later.stopTrial()
        try await waitFor { !later.testing }
        let old = await open(later)
        later.start()
        later.editPreset()
        precondition(later.phase == .preparing && later.preset == nil)
        await old.perform(.recall, phone: later)
        try await waitFor { later.phase == .recording && source.started }
        source.emit()
        later.stop()
        try await waitFor { later.phase == .idle }
        precondition(later.rate == 25 && later.selectedSensors.isEmpty)
        let saved = try store.history().first!
        let share = try store.export(saved)
        let archive = try Archive(url: share.id, accessMode: .read)
        precondition(archive["motion-preset.json"] == nil && archive.map(\.path).count == 7)
        share.discard()
        let erase = await open(later)
        await erase.perform(.erase, phone: later)
        precondition(erase.snapshot == .empty && later.rate == 25 && !FileManager.default.fileExists(atPath: url.path))
        precondition(FileManager.default.fileExists(atPath: saved.id.path))

        for bad in [Data(), Data("bad".utf8), try JSONSerialization.data(withJSONObject: record.merging(["schema": 2]) { $1 }),
                    try JSONSerialization.data(withJSONObject: record.merging(["selection": ["hz": 77, "sensors": []] as [String: Any]]) { $1 }),
                    try JSONSerialization.data(withJSONObject: record.merging(["selection": ["hz": 50, "sensors": ["magnetometer", "magnetometer"]] as [String: Any]]) { $1 })] {
            try bad.write(to: url)
            await erase.load(store)
            precondition(erase.stored == nil && erase.snapshot == .invalid(bad))
            await erase.perform(.recall, phone: later)
            precondition(later.rate == 25 && later.selectedSensors.isEmpty)
            await erase.perform(.erase, phone: later)
            precondition(erase.snapshot == .empty)
        }
        try Data(repeating: 0, count: 1025).write(to: url)
        await erase.load(store)
        precondition(erase.snapshot == nil && erase.problem != nil)
        try FileManager.default.removeItem(at: url)
        do {
            _ = try await database.change(store, expected: .empty, to: MotionPreset(hz: 0, sensors: []))
            preconditionFailure("Invalid settings persisted")
        } catch PresetStore.Failure.unreadable {}
        print("Verified preset recall, exclusions, permissions, conflicts, interruption, corruption and ZIP contents.")
    }
}
