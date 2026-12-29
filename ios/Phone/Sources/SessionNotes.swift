import Foundation

struct NoteText: Equatable, Codable, Sendable {
    var title = ""
    var memo = ""
    var conditions: SkiConditions?

    var fields: SkiConditions {
        get { conditions ?? SkiConditions() }
        set { conditions = newValue == SkiConditions() ? nil : newValue }
    }

    var trimmed: Self {
        var value = Self(title: title.trimmingCharacters(in: .whitespacesAndNewlines),
                         memo: memo.trimmingCharacters(in: .whitespacesAndNewlines))
        value.fields = fields.trimmed
        return value
    }

    var issue: String? {
        if title.contains(where: \.isNewline) { return "タイトルは1行にしてください。" }
        if title.utf16.count > 60 { return "タイトルは60文字以内にしてください。" }
        if memo.utf16.count > 1500 { return "メモは1,500文字以内にしてください。" }
        return conditions?.issue
    }
}

struct SessionNote: Codable, Equatable, Sendable {
    let schema: Int
    let sessionID: String
    let revision: Int
    let text: NoteText
}

extension SavedSession {
    var canEditNote: Bool { reason == .stopped || reason == .timeLimit }
}

/// All history windows use one serial reader/writer. Cleared entries retain their revision.
actor SessionNotes {
    static let shared = SessionNotes()
    private init() {}

    enum Failure: Error { case changed, unavailable }

    private func file(_ session: SavedSession, in store: SessionStore) throws -> (URL, String) {
        let name = session.id.lastPathComponent
        let key = String(name.dropFirst("ski-session-".count))
        guard session.canEditNote,
              UUID(uuidString: key)?.uuidString.lowercased() == key,
              session.id.deletingLastPathComponent().standardizedFileURL.path == store.records.standardizedFileURL.path
        else { throw Failure.unavailable }
        let directory = store.records.appendingPathComponent("notes", isDirectory: true)
        if let info = try attributes(directory), info.isDirectory != true || info.isSymbolicLink != false {
            throw Failure.unavailable
        }
        return (directory.appendingPathComponent(key + ".json"), key)
    }

    func attributes(_ url: URL) throws -> URLResourceValues? {
        do {
            return try url.resourceValues(forKeys: [.isDirectoryKey, .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
            return nil
        }
    }

    func read(_ session: SavedSession, in store: SessionStore) throws -> SessionNote {
        let (url, key) = try file(session, in: store)
        guard let info = try attributes(url) else {
            return SessionNote(schema: 1, sessionID: key, revision: 0, text: NoteText())
        }
        guard info.isRegularFile == true, info.isSymbolicLink == false,
              let size = info.fileSize, (1...16384).contains(size) else { throw Failure.unavailable }
        let data = try Data(contentsOf: url)
        let note = try JSONDecoder().decode(SessionNote.self, from: data)
        guard note.sessionID == key, note.revision > 0, note.text.issue == nil,
              let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let text = object["text"] as? [String: Any] else { throw Failure.unavailable }
        if let conditions = note.text.conditions {
            guard note.schema == 2, conditions.trimmed != SkiConditions(),
                  let fields = text["conditions"] as? [String: Any], fields.count == 7
            else { throw Failure.unavailable }
        } else {
            guard note.schema == 1, text["conditions"] == nil else { throw Failure.unavailable }
        }
        return note
    }

    func load(_ sessions: [SavedSession], in store: SessionStore) -> [URL: SessionNote] {
        var result = [URL: SessionNote]()
        for session in sessions where session.canEditNote {
            result[session.id] = try? read(session, in: store)
        }
        return result
    }

    func save(_ draft: NoteText, for session: SavedSession, in store: SessionStore,
              expected: SessionNote) throws -> SessionNote {
        let (url, key) = try file(session, in: store)
        let current = SavedSession(directory: session.id)
        guard current.canEditNote, current.date == session.date, current.reason == session.reason,
              current.frames == session.frames, current.seconds == session.seconds,
              try read(session, in: store) == expected else { throw Failure.changed }
        guard draft.issue == nil, expected.revision < Int.max else { throw Failure.unavailable }
        let text = draft.trimmed
        let next = SessionNote(schema: text.conditions == nil ? 1 : 2, sessionID: key,
                               revision: expected.revision + 1, text: text)
        let data = try JSONEncoder().encode(next)
        guard data.count <= 16384 else { throw Failure.unavailable }
        try store.prepare()
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try data.write(to: url, options: .atomic)
        let written = try read(session, in: store)
        guard written == next else { throw Failure.changed }
        return written
    }
}

extension SessionNotes {
    func list(_ store: SessionStore) throws -> ([SavedSession], [URL: SessionNote], Bool) {
        try store.prepare()
        let cleaned = try SessionRemoval(store: store).retry()
        let sessions = try store.history()
        return (sessions, load(sessions, in: store), cleaned)
    }

    func previewRemoval(_ session: SavedSession, in store: SessionStore) throws -> RemovalPlan {
        guard let use = SessionUse(store, exclusive: true) else { throw Failure.unavailable }
        defer { use.end() }
        return try SessionRemoval(store: store).preview(session, note: try? read(session, in: store))
    }

    func remove(_ plan: RemovalPlan, in store: SessionStore) -> SessionRemoval.Outcome {
        SessionRemoval(store: store).remove(plan, note: try? read(plan.session, in: store))
    }
}
