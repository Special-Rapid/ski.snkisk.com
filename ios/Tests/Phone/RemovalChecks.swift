import Foundation
import SwiftUI

extension PhoneTests {
    private static func sample(in store: SessionStore, sensors: Set<RawSensor> = []) throws -> SavedSession {
        let utc = Date(timeIntervalSince1970: 1_800_000_000)
        let writer = try SessionWriter(parent: store.records, uptime: 10, utc: utc,
                                       requestedHz: 50, attitudeDirection: .unknown, sensors: sensors)
        try writer.record(MotionFrame(uptime: 10.1, receivedUptime: 10.11, receivedUTC: utc.addingTimeInterval(0.11),
                                      attitude: [0, 0, 0, 1], rotationRate: [0, 0, 0],
                                      gravity: [0, 0, -1], userAcceleration: [0, 0, 0]))
        try writer.finish(.stopped, uptime: 11, utc: utc.addingTimeInterval(1))
        return SavedSession(directory: writer.directory)
    }

    static func checkRemoval(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("removal-tests", isDirectory: true),
                                 temporary: parent.temporary)
        let manager = FileManager.default
        let notes = SessionNotes.shared
        try store.prepare()
        let keep = try sample(in: store)
        let before = try await notes.previewRemoval(keep, in: store)
        let source = PairedSource()
        let phone = PhoneModel(store: store) { source }
        let history = HistoryModel(store: store, didRemove: phone.didRemove)
        let other = HistoryModel(store: store)
        phone.setActive(true)
        phone.choose(.accelerometer, enabled: true)
        phone.start()
        try await waitFor { source.extraStarts == 1 }
        await history.reload()
        await history.inspect(keep)
        precondition(history.sessions?.contains { $0.id == keep.id } == true)
        precondition(history.removal == nil && history.error != nil)
        source.emit()
        source.emitAcceleration()
        try await waitFor { phone.progress?.acceleration == .receiving }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        await history.reload()
        await other.reload()
        let picked = SavedSession(directory: phone.result!.directory)
        precondition(picked.canShare(.accelerometer) && history.sessions?.count == 2)
        let first = history.notes[picked.id]!
        let changes = NoteText(title: "午前の室内テスト", memo: "記録と一緒に消すメモ")
        precondition(history.beginEditing())
        await other.inspect(picked)
        precondition(other.removal == nil && other.error != nil)
        try await history.saveNote(changes, for: picked, expected: first)
        history.endEditing()
        let saved = history.notes[picked.id]!
        let noteURL = store.records.appendingPathComponent("notes/\(first.sessionID).json")
        let noteBytes = try Data(contentsOf: noteURL)
        await history.inspect(picked)
        let old = history.removal!
        precondition(old.bytes > 0 && old.sensors == [.accelerometer] && old.includesNote && old.title == changes.title)
        let row = SavedSessionRow(session: picked, busy: false, preparing: false, request: { _ in }, cancel: {},
                                  note: saved, editNote: {}, inspect: {})
        try render(row.padding().background(PhonePalette(.light).background), "removal-row", width: 350)
        let details = RemovalDetails(plan: old, removing: false, cancel: {}, confirm: {})
        try render(details, "removal-confirm")
        try render(details, "removal-large", width: 320, dark: true, size: .accessibility3)
        history.cancelRemoval()
        let retained = try Data(contentsOf: noteURL)
        precondition(history.removal == nil && retained == noteBytes && manager.fileExists(atPath: picked.id.path))
        await history.inspect(picked)
        await history.confirmRemoval(old)
        precondition(history.removal != nil && history.removal?.id != old.id)
        let changed = try await notes.save(NoteText(title: "変更後"), for: picked, in: store, expected: saved)
        await history.confirmRemoval(history.removal!)
        precondition(history.error != nil && history.sessions?.count == 2 && history.notes[picked.id] == changed)

        await history.inspect(picked)
        other.export(picked, sensor: .accelerometer)
        try await waitFor { other.share != nil || other.error != nil }
        guard let archive = other.share else { preconditionFailure("Expected a separate archive") }
        let copy = store.temporary.appendingPathComponent("retained-copy.zip")
        try manager.copyItem(at: archive.id, to: copy)
        let original = try Data(contentsOf: copy)
        await history.confirmRemoval(history.removal!)
        precondition(history.error != nil && manager.fileExists(atPath: archive.id.path))
        other.closeShare()
        await history.inspect(picked)
        let plan = history.removal!
        history.export(picked)
        precondition(history.preparing == nil)
        await history.confirmRemoval(plan)
        await history.confirmRemoval(plan)
        precondition(history.sessions?.map(\.id) == [keep.id] && history.notice != nil)
        precondition(history.notes[picked.id] == nil && phone.result == nil)
        let external = try Data(contentsOf: copy)
        precondition(!manager.fileExists(atPath: picked.id.path) && !manager.fileExists(atPath: noteURL.path))
        precondition(external == original && !manager.fileExists(atPath: archive.id.path))
        do {
            _ = try await notes.save(changes, for: picked, in: store, expected: changed)
            preconditionFailure("A stale draft recreated a removed note")
        } catch SessionNotes.Failure.changed {}
        try await checkInterruptedRemoval(store)
        let after = try await notes.previewRemoval(keep, in: store)
        precondition(after.bytes == before.bytes && after.title == before.title)
        print("Verified removal, cancellation, notes, active recording, sharing, stale plans, recovery and outside copies.")
    }

    private static func checkInterruptedRemoval(_ store: SessionStore) async throws {
        let manager = FileManager.default
        let notes = SessionNotes.shared
        let row = try sample(in: store)
        let initial = try await notes.previewRemoval(row, in: store)
        let unrelated = row.id.appendingPathComponent("unrelated")
        try Data("leave this alone".utf8).write(to: unrelated)
        let refused = await notes.remove(initial, in: store)
        precondition(refused == .unchanged && manager.fileExists(atPath: unrelated.path))
        try manager.removeItem(at: unrelated)
        let end = row.id.appendingPathComponent("end.json")
        try manager.removeItem(at: end)
        let incomplete = SavedSession(directory: row.id)
        precondition(incomplete.reason == nil)
        let incompletePlan = try await notes.previewRemoval(incomplete, in: store)
        let result = await notes.remove(incompletePlan, in: store)
        precondition(result == .removed)
        let extra = try sample(in: store)
        let empty = try await notes.read(extra, in: store)
        _ = try await notes.save(NoteText(title: "変更"), for: extra, in: store, expected: empty)
        let broken = store.records.appendingPathComponent("notes/\(empty.sessionID).json")
        try Data("{".utf8).write(to: broken, options: .atomic)
        let brokenPlan = try await notes.previewRemoval(extra, in: store)
        precondition(brokenPlan.title == nil && brokenPlan.includesNote)
        let cleared = await notes.remove(brokenPlan, in: store)
        precondition(cleared == .removed && !manager.fileExists(atPath: broken.path))

        // One stream may have no CSV. An interrupted stream might have only a CSV.
        let partial = try sample(in: store, sensors: [.gyroscope, .magnetometer])
        try Data("{}".utf8).write(to: partial.id.appendingPathComponent("gyroscope.json"))
        try Data("{}".utf8).write(to: partial.id.appendingPathComponent("altimeter.json"))
        try Data("{}".utf8).write(to: partial.id.appendingPathComponent("travel.json"))
        let summaryOnly = try await notes.previewRemoval(partial, in: store)
        precondition(summaryOnly.includesTravel && summaryOnly.contents.contains("速度と進行方向"))
        precondition(summaryOnly.includesAltitude && summaryOnly.contents.contains("相対高度と気圧"))
        precondition(summaryOnly.sensors == [.gyroscope] && summaryOnly.contents.contains("追加の角速度"))
        try Data("partial".utf8).write(to: partial.id.appendingPathComponent("magnetometer.csv"))
        try manager.removeItem(at: partial.id.appendingPathComponent("travel.json"))
        try Data("partial".utf8).write(to: partial.id.appendingPathComponent("travel.jsonl"))
        try manager.removeItem(at: partial.id.appendingPathComponent("altimeter.json"))
        try Data("partial".utf8).write(to: partial.id.appendingPathComponent("altimeter.csv"))
        let stale = await notes.remove(summaryOnly, in: store)
        precondition(stale == .unchanged)
        let both = try await notes.previewRemoval(partial, in: store)
        precondition(both.includesTravel && both.contents.contains("速度と進行方向"))
        precondition(both.includesAltitude && both.contents.contains("相対高度と気圧"))
        precondition(both.sensors == [.gyroscope, .magnetometer] && both.contents.contains("追加の磁場"))
        try render(RemovalDetails(plan: both, removing: false, cancel: {}, confirm: {}),
                   "removal-sensors", width: 320, dark: true, size: .accessibility3)
        let deleted = await notes.remove(both, in: store)
        precondition(deleted == .removed && !manager.fileExists(atPath: partial.id.path))

        var stop = 0
        while true {
            let session = try sample(in: store)
            let empty = try await notes.read(session, in: store)
            let note = try await notes.save(NoteText(title: "試験"), for: session, in: store, expected: empty)
            let noteURL = store.records.appendingPathComponent("notes/\(empty.sessionID).json")
            let plan = try await notes.previewRemoval(session, in: store)
            let pending = store.records.appendingPathComponent(".ski-removing-" + empty.sessionID, isDirectory: true)
            let count = try manager.contentsOfDirectory(atPath: session.id.path).count
            var step = 0
            let faulty = SessionRemoval(store: store) { file, _ in
                if step == stop { throw CocoaError(.fileWriteOutOfSpace) }
                try manager.removeItem(at: file)
                step += 1
            }
            precondition(faulty.remove(plan, note: note) == .pending)
            precondition(!manager.fileExists(atPath: session.id.path) && manager.fileExists(atPath: pending.path))
            let busy = SessionUse(store)!
            let deferred = try await notes.list(store)
            precondition(!deferred.2 && deferred.0.count == 1)
            busy.end()
            let reopened = HistoryModel(store: store)
            await reopened.reload()
            precondition(reopened.error == nil && reopened.sessions?.count == 1)
            precondition(!manager.fileExists(atPath: pending.path) && !manager.fileExists(atPath: noteURL.path))
            if stop == count + 1 { break } // The note and all files, just before removing the directory.
            stop += 1
        }
    }
}
