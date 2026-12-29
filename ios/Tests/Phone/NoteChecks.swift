import AppKit
import Foundation
import SwiftUI
import ZIPFoundation

extension PhoneTests {
    static func renderFields(_ text: NoteText, _ name: String, width: CGFloat = 390, dark: Bool = false) throws {
        try renderNativeFields(NoteFields(draft: .constant(text)), name, width: width, dark: dark)
    }

    static func renderNativeFields(_ fields: some View, _ name: String, width: CGFloat, dark: Bool = false) throws {
        guard CommandLine.arguments.count == 2 else { return }
        // ImageRenderer cannot draw the native text controls embedded by TextField.
        let content = fields.padding(22)
            .background(PhonePalette(dark ? .dark : .light).background)
            .environment(\.colorScheme, dark ? .dark : .light)
            .environment(\.locale, Locale(identifier: "ja_JP"))
            .environment(\.dynamicTypeSize, dark ? .accessibility3 : .large)
            .frame(width: width).fixedSize(horizontal: false, vertical: true)
        let host = NSHostingView(rootView: content)
        host.setFrameSize(host.fittingSize)
        host.layoutSubtreeIfNeeded()
        guard let bitmap = host.bitmapImageRepForCachingDisplay(in: host.bounds) else {
            preconditionFailure("Missing text controls")
        }
        host.cacheDisplay(in: host.bounds, to: bitmap)
        let png = bitmap.representation(using: .png, properties: [:])!
        try png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent(name + ".png"))
    }

    static func checkNotes(_ store: SessionStore, clean: SavedSession, partial: SavedSession) async throws {
        let manager = FileManager.default
        let notes = SessionNotes.shared
        let folder = store.records.appendingPathComponent("notes", isDirectory: true)
        let history = HistoryModel(store: store)
        await history.reload()
        guard let initial = history.notes[clean.id] else { preconditionFailure("Legacy note missing") }
        precondition(initial.revision == 0 && initial.text == NoteText() && history.notes[partial.id] == nil)
        let path = folder.appendingPathComponent(initial.sessionID + ".json")
        let draft = NoteText(title: "  午前の1本目  ", memo: "固定を確認\n試行メモ")
        let draftText = draft.trimmed
        let raw = try manager.contentsOfDirectory(at: clean.id, includingPropertiesForKeys: nil)
        let before = try raw.map { try Data(contentsOf: $0) }
        let tooLong = NoteText(memo: String(repeating: "⛷", count: 1501))
        precondition(NoteText(title: "改\n行").issue != nil && tooLong.issue != nil)
        precondition(NoteText(title: String(repeating: "😀", count: 31)).issue != nil)
        precondition(NoteText(title: String(repeating: "山", count: 60),
                              memo: String(repeating: "雪", count: 1500)).issue == nil)
        func rejected(_ draft: NoteText, _ entry: SavedSession, _ expected: SessionNote) async {
            do {
                try await history.saveNote(draft, for: entry, expected: expected)
                preconditionFailure("Accepted invalid change")
            } catch {}
        }

        await rejected(draft, partial, initial)
        await rejected(tooLong, clean, initial)
        try Data([1]).write(to: folder)
        await rejected(draft, clean, initial)
        precondition(history.notes[clean.id] == initial)
        try manager.removeItem(at: folder)
        try await history.saveNote(draft, for: clean, expected: initial)
        guard let saved = history.notes[clean.id] else { preconditionFailure("Save missing") }
        precondition(saved.revision == 1 && saved.text == draftText)
        await rejected(NoteText(), clean, initial)
        let independent = HistoryModel(store: store)
        await independent.reload()
        precondition(independent.notes[clean.id] == saved)
        try renderFields(draftText, "note-fields")
        try renderFields(NoteText(title: "夕方の試行", memo: "靴を替えた"), "note-fields-large", width: 320, dark: true)
        try render(SavedSessionRow(session: clean, busy: false, preparing: false, request: { _ in }, cancel: {},
                                   note: saved, editNote: {}).padding().background(PhonePalette(.light).background),
                   "note-history", width: 320)
        try checkNoteExport(store, clean, draftText)
        let after = try raw.map { try Data(contentsOf: $0) }
        precondition(before == after)

        let start = Date(timeIntervalSince1970: 1_704_067_200)
        let run = try SessionWriter(parent: store.records, uptime: 1, utc: start,
                                    requestedHz: 50, attitudeDirection: .unknown)
        try run.record(MotionFrame(uptime: 2, receivedUptime: 2, receivedUTC: start.addingTimeInterval(1),
                                   attitude: [0, 0, 0, 1], rotationRate: [0, 0, 0], gravity: [0, 0, -1],
                                   userAcceleration: [0, 0, 0]))
        try run.finish(.timeLimit, uptime: 7201, utc: start.addingTimeInterval(7200))
        guard let second = try store.history().first(where: {
            $0.id.standardizedFileURL.path == run.directory.standardizedFileURL.path
        }) else { preconditionFailure("Missing second recording") }
        precondition(second.canEditNote && second.id != clean.id)
        await rejected(draft, second, initial)
        let none = try await notes.read(second, in: store)
        try await history.saveNote(NoteText(title: "別の記録"), for: second, expected: none)
        guard let secondNote = history.notes[second.id] else { preconditionFailure("Missing second note") }
        let end = second.id.appendingPathComponent("end.json")
        let endData = try Data(contentsOf: end)
        try Data().write(to: end)
        await rejected(draft, second, secondNote)
        try endData.write(to: end)
        let flags = try store.records.resourceValues(forKeys: [.isExcludedFromBackupKey])
        precondition(flags.isExcludedFromBackup == true)
        let bytes = try Data(contentsOf: path)
        let other = SessionNote(schema: 1, sessionID: UUID().uuidString, revision: 1, text: draftText)
        for invalid in [Data([0]), Data(repeating: 32, count: 16_385), try JSONEncoder().encode(other)] {
            try invalid.write(to: path)
            await history.reload()
            precondition(history.notes[second.id] == secondNote)
            precondition(history.notes[clean.id] == nil && history.sessions?.contains(where: { $0.id == clean.id }) == true)
            await rejected(draft, clean, saved)
            let unchanged = try Data(contentsOf: path)
            precondition(unchanged == invalid)
            try checkNoteExport(store, clean, draftText)
        }
        try bytes.write(to: path)
        try await history.saveNote(NoteText(memo: "2回目"), for: clean, expected: saved)
        guard let updated = history.notes[clean.id] else { preconditionFailure("Edit missing") }
        precondition(updated.text.title.isEmpty && updated.text.memo == "2回目")
        try await history.saveNote(NoteText(), for: clean, expected: updated)
        await rejected(draft, clean, saved)
        await rejected(draft, clean, initial)
        await independent.reload()
        precondition(independent.notes[clean.id]?.revision == 3 && independent.notes[clean.id]?.text == NoteText())
        let cleared = try await notes.read(clean, in: store)
        precondition(cleared.revision == 3 && cleared.text == NoteText())
        try await checkConditions(second, store: store, initial: secondNote)
        print("Verified local notes, failed writes, reload, stale edits, clearing and ZIP exclusion.")
    }

    private static func checkNoteExport(_ store: SessionStore, _ session: SavedSession, _ text: NoteText) throws {
        let file = try store.export(session)
        defer { file.discard() }
        let archive = try Archive(url: file.id, accessMode: .read)
        let expected: Set<String> = ["attitude.csv", "gravity.csv", "linear-acceleration.csv", "rotation-rate.csv",
                                     "metadata.json", "sensor-capabilities.json", "end.json"]
        precondition(Set(archive.map(\.path)) == expected && archive.map(\.path).count == expected.count)
        for entry in archive {
            var data = Data()
            _ = try archive.extract(entry) { data.append($0) }
            let contents = String(decoding: data, as: UTF8.self)
            for token in [text.title, "試行メモ", "固定を確認"] {
                precondition(!contents.contains(token) && !file.id.lastPathComponent.contains(token))
            }
        }
    }
}
