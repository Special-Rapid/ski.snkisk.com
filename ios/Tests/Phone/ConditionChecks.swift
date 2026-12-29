import Foundation
import SwiftUI
import ZIPFoundation

extension PhoneTests {
    private static var skiFields: SkiConditions {
        SkiConditions(area: "TestHill", course: "RunNorth", skis: "TestSki", grade: .intermediate,
                      snow: .groomed, weather: .rain, crowding: .moderate)
    }

    static func addSkiFields(_ row: SavedSession, in store: SessionStore) async throws {
        let notes = SessionNotes.shared
        let current = try await notes.read(row, in: store)
        var draft = current.text
        draft.conditions = skiFields
        _ = try await notes.save(draft, for: row, in: store, expected: current)
    }

    static func checkNoConditions(_ url: URL) throws {
        let zip = try Archive(url: url, accessMode: .read)
        for member in zip {
            var data = Data()
            _ = try zip.extract(member) { data.append($0) }
            let text = String(decoding: data, as: UTF8.self)
            for name in ["TestHill", "RunNorth", "TestSki", "GROOMED", "crowding"] {
                precondition(!member.path.contains(name) && !url.lastPathComponent.contains(name))
                precondition(!text.contains(name))
            }
        }
    }

    static func checkConditions(_ row: SavedSession, store: SessionStore, initial: SessionNote) async throws {
        let notes = SessionNotes.shared
        let path = store.records.appendingPathComponent("notes/\(initial.sessionID).json")
        let previous = try Data(contentsOf: path)
        precondition(initial.schema == 1 && !String(decoding: previous, as: UTF8.self).contains("conditions"))
        var fields = skiFields
        fields.area = " TestHill "
        var draft = initial.text
        draft.fields = fields
        let first = try await notes.save(draft, for: row, in: store, expected: initial)
        let again = try await notes.read(row, in: store)
        precondition(first == again && first.schema == 2 && first.text.conditions == skiFields)
        precondition(first.text.title == initial.text.title && first.text.memo == initial.text.memo)
        let bytes = try Data(contentsOf: path)
        let json = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
        let saved = (json["text"] as! [String: Any])["conditions"] as! [String: String]
        precondition(saved == ["area": "TestHill", "course": "RunNorth", "skis": "TestSki", "grade": "INTERMEDIATE",
                               "snow": "GROOMED", "weather": "RAIN", "crowding": "MODERATE"])
        let oldPlan = try await notes.previewRemoval(row, in: store)
        precondition(oldPlan.includesNote && oldPlan.includesConditions)
        let file = try store.export(row)
        try checkNoConditions(file.id)
        file.discard()
        try renderNativeFields(ConditionFields(conditions: .constant(skiFields), expanded: true),
                               "ski-options", width: 320)
        try renderNativeFields(ConditionFields(conditions: .constant(skiFields), expanded: true),
                               "ski-options-large", width: 320, dark: true)

        for variant in ["missing", "schema", "future", "empty", "extra", "null"] {
            var copy = json
            var text = copy["text"] as! [String: Any]
            var values = saved
            switch variant {
            case "missing": values.removeValue(forKey: "skis")
            case "schema": copy["schema"] = 1
            case "future": values["grade"] = "UNKNOWN"
            case "empty":
                values = try JSONSerialization.jsonObject(with: JSONEncoder().encode(SkiConditions())) as! [String: String]
            case "extra": values["other"] = "future"
            default: break
            }
            text["conditions"] = values
            if variant == "null" { text["conditions"] = NSNull() }
            copy["text"] = text
            let bad = try JSONSerialization.data(withJSONObject: copy)
            try bad.write(to: path)
            do {
                _ = try await notes.save(NoteText(), for: row, in: store, expected: first)
                preconditionFailure("Replaced an unsupported conditions file")
            } catch {}
            let retained = try Data(contentsOf: path)
            precondition(retained == bad)
        }
        try bytes.write(to: path, options: .atomic)
        let empty = NoteText(conditions: SkiConditions(course: "   ")).trimmed
        precondition(empty == NoteText())
        for invalid in [SkiConditions(area: "a\nb"), SkiConditions(course: String(repeating: "◆", count: 61)),
                        SkiConditions(skis: String(repeating: "🎿", count: 31))] {
            let input = NoteText(conditions: invalid)
            precondition(input.issue != nil)
            do {
                _ = try await notes.save(input, for: row, in: store, expected: first)
                preconditionFailure("Accepted an invalid field")
            } catch {}
        }
        let oldText = try await notes.save(initial.text, for: row, in: store, expected: first)
        precondition(oldText.text == initial.text && oldText.schema == 1 && oldText.revision == first.revision + 1)
        let result = await notes.remove(oldPlan, in: store)
        precondition(result == .unchanged)
        let full = String(repeating: "\u{1}", count: 60)
        let limits = NoteText(title: full, memo: String(repeating: "\u{2}", count: 1500),
                              conditions: SkiConditions(area: full, course: full, skis: full))
        let maximum = try await notes.save(limits, for: row, in: store, expected: oldText)
        let size = try Data(contentsOf: path).count
        precondition(maximum.text == limits && (10_000...16_384).contains(size))
        let only = try await notes.save(NoteText(conditions: skiFields), for: row, in: store, expected: maximum)
        let plan = try await notes.previewRemoval(row, in: store)
        precondition(!plan.includesNote && plan.includesConditions && plan.contents.contains("滑走条件"))
        precondition(plan.title == nil && !plan.contents.contains("TestHill"))
        try render(RemovalDetails(plan: plan, removing: false, cancel: {}, confirm: {}),
                   "ski-removal", width: 320, dark: true, size: .accessibility3)
        try render(SavedSessionRow(session: row, busy: false, preparing: false, request: { _ in }, cancel: {},
                                   note: only, editNote: {}).padding().background(PhonePalette(.light).background),
                   "ski-history", width: 320)
        do {
            _ = try await notes.save(NoteText(), for: row, in: store, expected: first)
            preconditionFailure("Cleared newer conditions from an old draft")
        } catch SessionNotes.Failure.changed {}
        let cleared = try await notes.save(NoteText(), for: row, in: store, expected: only)
        precondition(cleared.schema == 1 && cleared.text == NoteText())
        try await addSkiFields(row, in: store)
        let last = try await notes.previewRemoval(row, in: store)
        let removed = await notes.remove(last, in: store)
        precondition(removed == .removed && !FileManager.default.fileExists(atPath: path.path))
        print("Verified private ski conditions, legacy notes, stale edits, limits, removal and disclosure.")
    }
}
