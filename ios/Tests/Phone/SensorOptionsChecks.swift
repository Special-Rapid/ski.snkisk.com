import Foundation
import SwiftUI

extension PhoneTests {
    static func checkSensorOptions(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("options", isDirectory: true),
                                 temporary: parent.temporary)
        let all = RawSensor.allCases
        let source = PairedSource(Set(all))
        let phone = PhoneModel(store: store) { source }
        phone.setActive(true)
        precondition(phone.selectedSensors.isEmpty && phone.supportedSensors == Set(all))
        try render(RecorderPanel(model: phone) {}, "options-default")
        for sensor in all { phone.choose(sensor, enabled: true) }
        phone.choose(.gyroscope, enabled: false)
        precondition(phone.selectedSensors == [.accelerometer, .magnetometer])
        phone.choose(.gyroscope, enabled: true)
        try render(RecorderPanel(model: phone) {}, "options-enabled", width: 320)
        try render(RecorderPanel(model: phone) {}, "options-large", width: 320, dark: true, size: .accessibility3)
        phone.setActive(false)
        precondition(phone.selectedSensors.isEmpty)
        phone.setActive(true)

        for failing in [false, true] {
            let starts = source.extraStarts
            for sensor in all { phone.choose(sensor, enabled: true) }
            phone.start()
            for sensor in all { phone.choose(sensor, enabled: false) }
            precondition(phone.selectedSensors == Set(all))
            try await waitFor { source.extraStarts == starts + all.count }
            for i in 0..<5 {
                source.emit()
                for (index, sensor) in all.enumerated() where i < 3 + index {
                    source.emit(sensor, failed: failing && sensor == .gyroscope)
                }
                try await Task.sleep(nanoseconds: 12_000_000)
            }
            let gyro: SensorStatus = failing ? .sensorError : .receiving
            try await waitFor {
                phone.progress?.sensors == [.accelerometer: .receiving, .gyroscope: gyro, .magnetometer: .receiving]
            }
            let suffix = failing ? "-failure" : ""
            try render(RecorderPanel(model: phone) {}, "options-live" + suffix, width: 320, dark: true)
            source.emit()
            phone.stop()
            try await waitFor { phone.phase == .idle }
            precondition(phone.selectedSensors.isEmpty && phone.result?.frames == 6)
            try render(RecorderPanel(model: phone) {}, "options-end" + suffix)
            let history = HistoryModel(store: store)
            await history.reload()
            let row = history.sessions!.first { $0.id == phone.result!.directory.standardizedFileURL }!
            precondition(row.requestedSensors == all && row.canShare && row.summaries.count == all.count)
            for (index, sensor) in all.enumerated() {
                if failing && sensor == .gyroscope {
                    precondition(row.summaries[sensor]?.status == .sensorError && !row.canShare(sensor.archiveSensor))
                    history.export(row, sensor: sensor.archiveSensor)
                    precondition(history.preparing == nil)
                } else {
                    precondition(row.canShare(sensor.archiveSensor) && row.summaries[sensor]?.timing.frames == 3 + index)
                    precondition((row.summaries[sensor]?.timing.measuredHz ?? 0) > 0)
                }
            }
            let view = SavedSessionRow(session: row, busy: false, preparing: false, request: { _ in }, cancel: {},
                                       note: history.notes[row.id], editNote: {}, inspect: {})
            try render(view.padding().background(PhonePalette(.light).background),
                       "options-history" + suffix, width: 320)
            try render(view.padding().background(PhonePalette(.dark).background),
                       "options-history-large" + suffix, width: 320, dark: true, size: .accessibility3)
            if !failing {
                try await addSkiFields(row, in: store)
                try await checkSensorSharing(row, history: history, store: store)
                try await checkSensorRemoval(row, history: history, store: store)
            }
        }
        // A fresh recording starts with no extra feeds.
        let starts = source.extraStarts
        phone.start()
        try await waitFor { source.started }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let standard = SavedSession(directory: phone.result!.directory)
        precondition(standard.canShare && standard.requestedSensors.isEmpty && source.extraStarts == starts)
        print("Verified one-shot sensor choices, simultaneous recording, partial failure, separate shares and removal.")
    }

    private static func checkSensorSharing(_ row: SavedSession, history: HistoryModel, store: SessionStore) async throws {
        let manager = FileManager.default
        history.export(row, sensor: .magnetometer)
        precondition(history.preparing?.sensor == .magnetometer)
        history.export(row, sensor: .gyroscope)
        precondition(history.preparing?.sensor == .magnetometer)
        history.cancel()
        for sensor in [RawSensor.gyroscope, .magnetometer, .accelerometer] {
            history.export(row, sensor: sensor.archiveSensor)
            let pending = history.preparing!
            precondition(pending.session.id == row.id && pending.sensor == sensor.archiveSensor)
            precondition(pending.title.contains(sensor.title) && pending.message.contains(sensor.title))
            precondition(pending.message.contains("周囲の環境") == (sensor == .magnetometer))
            try await waitFor { history.share != nil || history.error != nil }
            let archive = history.share!.id
            try checkNoConditions(archive)
            precondition(archive.lastPathComponent.hasPrefix("SkiMotion-" + sensor.summaryName.capitalized + "-"))
            precondition(manager.fileExists(atPath: archive.path))
            history.closeShare()
            precondition(!manager.fileExists(atPath: archive.path))
        }
        try await waitFor { (try? manager.contentsOfDirectory(atPath: store.temporary.path).isEmpty) == true }
        let gyro = row.id.appendingPathComponent("gyroscope.json")
        let original = try Data(contentsOf: gyro)
        for (name, value) in [("unit", "g"), ("sensor", "magnetometer"), ("sessionID", UUID().uuidString)] {
            var fields = try JSONSerialization.jsonObject(with: original) as! [String: Any]
            fields[name] = value
            try JSONSerialization.data(withJSONObject: fields).write(to: gyro)
            let loaded = SavedSession(directory: row.id)
            precondition(!loaded.canShare(.gyroscope) && loaded.summaries[.gyroscope] == nil)
            precondition(loaded.canShare(.magnetometer) && loaded.canShare(.accelerometer) && loaded.canShare)
            let good = try store.export(loaded, sensor: .magnetometer)
            good.discard()
        }
        try original.write(to: gyro)
    }

    private static func checkSensorRemoval(_ row: SavedSession, history: HistoryModel, store: SessionStore) async throws {
        let manager = FileManager.default
        await history.inspect(row)
        let plan = history.removal!
        precondition(plan.sensors == RawSensor.allCases && plan.contents.contains("追加の磁場"))
        try render(RemovalDetails(plan: plan, removing: false, cancel: {}, confirm: {}),
                   "options-removal", width: 320, dark: true, size: .accessibility3)
        history.cancelRemoval()
        precondition(history.removal == nil && manager.fileExists(atPath: row.id.path))
        await history.inspect(row)
        // Changing the selection in place must invalidate the previous confirmation.
        let header = row.id.appendingPathComponent("metadata.json")
        let original = try Data(contentsOf: header)
        var fields = try JSONSerialization.jsonObject(with: original) as! [String: Any]
        fields["record_magnetometer"] = 1
        try JSONSerialization.data(withJSONObject: fields).write(to: header)
        await history.confirmRemoval(history.removal!)
        precondition(history.error != nil && manager.fileExists(atPath: row.id.path))
        let changed = SavedSession(directory: row.id)
        precondition(!changed.canShare(.magnetometer) && changed.canShare(.gyroscope))
        try manager.removeItem(at: row.id.appendingPathComponent("magnetometer.json"))
        try manager.removeItem(at: row.id.appendingPathComponent("gyroscope.csv"))
        let remaining = try await SessionNotes.shared.previewRemoval(changed, in: store)
        precondition(remaining.sensors == RawSensor.allCases)
        let interrupted = SessionRemoval(store: store) { file, _ in
            if file.lastPathComponent == "magnetometer.csv" { throw CocoaError(.fileWriteUnknown) }
            try manager.removeItem(at: file)
        }
        precondition(remaining.includesConditions)
        precondition(interrupted.remove(remaining, note: nil) == .unchanged)
        let actual = try await SessionNotes.shared.read(changed, in: store)
        precondition(interrupted.remove(remaining, note: actual) == .pending)
        await history.reload()
        precondition(history.error == nil && history.sessions?.isEmpty == true)
        let children = try manager.contentsOfDirectory(atPath: store.records.path)
        precondition(!children.contains { $0.hasPrefix(".ski-removing-") })
    }
}
