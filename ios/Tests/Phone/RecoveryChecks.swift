import Foundation
import SwiftUI

extension PhoneTests {
    static func checkRecovery(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("recovery-fixture", isDirectory: true),
                                 temporary: parent.temporary.appendingPathComponent("recovery-tmp", isDirectory: true))
        let fm = FileManager.default
        try store.prepare()
        try fm.createDirectory(at: store.temporary, withIntermediateDirectories: false)
        let date = Date(timeIntervalSince1970: 1_700_000_000)
        func seed(_ count: Int) throws -> SavedSession {
            let writer = try SessionWriter(parent: store.records, uptime: 5, utc: date, requestedHz: 50,
                                           attitudeDirection: .unknown)
            for index in 0..<count {
                let t = Double(index) / 50
                try writer.record(MotionFrame(uptime: 5 + t, receivedUptime: 5.002 + t,
                                              receivedUTC: date.addingTimeInterval(t + 0.002),
                                              attitude: [0, 0, 0, 1], rotationRate: [1, 0, 0],
                                              gravity: [0, 0, -1], userAcceleration: [0, 0, 0]))
            }
            return SavedSession(directory: writer.directory)
        }
        let record = try seed(128)
        // A note can outlive the end marker when restoring an incomplete copy.
        let key = String(record.id.lastPathComponent.dropFirst("ski-session-".count))
        let notes = store.records.appendingPathComponent("notes", isDirectory: true)
        try fm.createDirectory(at: notes, withIntermediateDirectories: true)
        let note = SessionNote(schema: 2, sessionID: key, revision: 1,
                               text: NoteText(conditions: SkiConditions(area: "TestHill")))
        try JSONEncoder().encode(note).write(to: notes.appendingPathComponent(key + ".json"))
        let empty = try seed(0)
        let marker = record.id.appendingPathComponent("end.json")
        precondition(record.canRecover && !record.canShare && record.reason == nil && record.date != nil)
        precondition(!record.canShare(.gyroscope) && !record.canEditNote)
        let path = record.id.appendingPathComponent("rotation-rate.csv")
        var bytes = try Data(contentsOf: path)
        bytes.append(contentsOf: "partial".utf8)
        try bytes.write(to: path)
        let history = HistoryModel(store: store)
        await history.reload()
        precondition(history.sessions?.count == 2)
        history.export(record)
        precondition(!history.busy && history.share == nil)
        history.recover(empty)
        try await waitFor { !history.busy }
        precondition(history.error?.contains("4種類") == true)

        // Busy on another screen, then the end marker appears after history loaded.
        let other = SessionUse(store)!
        history.recover(record)
        try await waitFor { !history.busy }
        precondition(history.error?.contains("ほかの操作") == true)
        other.end()
        try Data("{".utf8).write(to: marker)
        precondition(!SavedSession(directory: record.id).canRecover)
        history.recover(record)
        try await waitFor { !history.busy }
        precondition(history.error != nil && history.recovered == nil && history.share == nil)
        try fm.removeItem(at: marker)
        history.recover(record)
        history.cancel()
        try await waitFor {
            guard let use = SessionUse(store, exclusive: true) else { return false }
            use.end()
            return (try? fm.contentsOfDirectory(atPath: store.temporary.path).isEmpty) == true
        }
        precondition(!history.busy && history.recovered == nil && history.share == nil)
        try render(SavedSessionRow(session: record, busy: false, preparing: false, request: { _ in },
                                   cancel: {}, inspect: {}, recover: {}).padding().background(Color.white),
                   "recover-row", width: 320)

        func preview() async throws -> SharedLog {
            history.recover(record)
            try await waitFor { history.recovered != nil || history.error != nil }
            guard let file = history.recovered, let result = file.recovery else {
                preconditionFailure("Expected an unshared recovery")
            }
            try checkNoConditions(file.id)
            precondition(file.id == result.url && file.session == record.id && file.use === history.recovered?.use)
            precondition(result.boundary == .partialRow && result.frames == 128 && result.warnings == 0)
            precondition(fm.fileExists(atPath: file.id.path) && history.share == nil && history.busy)
            precondition(!history.beginEditing() && SessionUse(store) == nil)
            await history.inspect(record)
            precondition(history.removal == nil && history.inspecting == nil)
            history.shareRecovery(record.id)
            precondition(history.share == nil)
            return file
        }
        let first = try await preview()
        try render(SavedSessionRow(session: record, busy: true, preparing: false, request: { _ in },
                                   cancel: {}, inspect: {}, recover: {}, recovery: first.recovery, shareRecovery: { _ in })
            .padding().background(PhonePalette(.dark).background), "recover-preview", width: 320,
                   dark: true, size: .accessibility3)
        history.cancel()
        precondition(!history.busy && !fm.fileExists(atPath: first.id.path))
        // Retry immediately, even when the cancelled export has not released the store yet.
        for _ in 0..<3 {
            history.recover(record)
            precondition(history.preparing != nil && history.error == nil)
            history.cancel()
            precondition(!history.busy && history.recovered == nil && history.share == nil)
        }
        let second = try await preview()
        let folders = try fm.contentsOfDirectory(atPath: store.temporary.path)
        precondition(folders == [second.id.deletingLastPathComponent().lastPathComponent])
        history.shareRecovery(first.id)
        precondition(history.share == nil && second.id != first.id)
        history.shareRecovery(second.id)
        precondition(history.share?.id == second.id && history.recovered == nil && SessionUse(store) == nil)
        history.closeShare()
        precondition(!fm.fileExists(atPath: second.id.path) && !history.busy)
        let leftovers = try fm.contentsOfDirectory(atPath: store.temporary.path)
        precondition(leftovers.isEmpty)
        let after = try Data(contentsOf: path)
        precondition(bytes == after && !fm.fileExists(atPath: marker.path))
        await history.inspect(record)
        precondition(history.removal?.session.id == record.id)
        history.cancelRemoval()
        print("Verified interrupted-session preview, exclusion, stale sharing, cancellation and original preservation.")
    }
}
