import Foundation

enum IntervalKind: String, CaseIterable, Codable, Sendable {
    case stopped, walking, preparation, skiing, longTurns = "long_turns", shortTurns = "short_turns"
    case lift, transit, handling, unknown
}

enum IntervalConfidence: String, CaseIterable, Codable, Sendable {
    case unknown, low, medium, high
}

struct ReportedInterval: Codable, Equatable, Sendable {
    let startNs, endNs: Int64
    let kind: IntervalKind
    let confidence: IntervalConfidence
    let memo: String

    func valid(duration: Int64) -> Bool {
        startNs >= 0 && startNs < endNs && endNs <= duration && memo.utf16.count <= 256
    }

    /// Elapsed decimal seconds, without rounding or a floating-point conversion.
    static func parse(_ value: String) -> Int64? {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...20).contains(text.utf8.count) else { return nil }
        let parts = text.replacingOccurrences(of: ",", with: ".").split(separator: ".", omittingEmptySubsequences: false)
        guard (1...2).contains(parts.count), (1...10).contains(parts[0].count),
              parts.allSatisfy({ $0.utf8.allSatisfy { (48...57).contains($0) } }) else { return nil }
        let fraction = parts.count == 2 ? String(parts[1]) : ""
        guard parts.count == 1 || (1...9).contains(fraction.count) else { return nil }
        return Int64(String(parts[0]) + fraction + String(repeating: "0", count: 9 - fraction.count))
    }

    static func seconds(_ ns: Int64) -> String {
        let whole = String(ns / 1_000_000_000)
        var fraction = String(format: "%09lld", ns % 1_000_000_000)
        while fraction.last == "0" { fraction.removeLast() }
        return fraction.isEmpty ? whole : whole + "." + fraction
    }
}

struct IntervalLog: Codable, Equatable, Sendable {
    static let filename = "intervals.json"
    static let limit = 512
    enum Action: String, Codable, Sendable { case create, update, delete }
    struct Change: Codable, Equatable, Identifiable, Sendable {
        let revision, intervalID: Int
        let action: Action
        let atMs: Int64
        let value: ReportedInterval?
        var id: Int { revision }
    }

    let schema: Int
    let method: String
    let sessionID: String
    let durationNs: Int64
    private(set) var revision: Int
    private(set) var history: [Change]

    init(sessionID: String, durationNs: Int64) {
        schema = 1
        method = "self_report_after_recording"
        self.sessionID = sessionID
        self.durationNs = durationNs
        history = []
        revision = 0
    }

    // IDs are creation revisions. Replay also validates deleted entries.
    func entries() throws -> [Int: Change] {
        guard schema == 1, method == "self_report_after_recording", durationNs > 0,
              revision == history.count, history.count <= Self.limit else { throw SessionNotes.Failure.unavailable }
        var active: [Int: Change] = [:]
        for (index, event) in history.enumerated() {
            guard event.revision == index + 1, event.atMs >= 0,
                  event.action == .create ? event.intervalID == event.revision : active[event.intervalID] != nil
            else { throw SessionNotes.Failure.unavailable }
            if event.action == .delete {
                guard event.value == nil else { throw SessionNotes.Failure.unavailable }
                active.removeValue(forKey: event.intervalID)
            } else {
                guard event.value?.valid(duration: durationNs) == true else { throw SessionNotes.Failure.unavailable }
                active[event.intervalID] = event
            }
        }
        return active
    }

    func changing(id: Int?, to value: ReportedInterval?, at: Date) throws -> Self {
        guard history.count < Self.limit, id != nil || value != nil else { throw SessionNotes.Failure.unavailable }
        let ms = at.timeIntervalSince1970 * 1000
        guard ms.isFinite, (0..<Double(Int64.max)).contains(ms) else { throw SessionNotes.Failure.unavailable }
        let revision = history.count + 1
        let action: Action = id == nil ? .create : (value == nil ? .delete : .update)
        var next = self
        next.revision = revision
        next.history.append(Change(revision: revision, intervalID: id ?? revision, action: action,
                                   atMs: Int64(ms), value: value))
        _ = try next.entries()
        return next
    }
}

extension SavedSession {
    var canReport: Bool { reason?.normal == true && frames > 0 && (1...10_800_000_000_000).contains(durationNs) }
}

extension SessionNotes {
    private static let maxLogBytes = 1024 * 1024

    func intervals(for session: SavedSession, in store: SessionStore) throws -> IntervalLog {
        let id = String(session.id.lastPathComponent.dropFirst("ski-session-".count))
        guard session.canReport, UUID(uuidString: id)?.uuidString.lowercased() == id,
              session.id.deletingLastPathComponent().standardizedFileURL.path == store.records.standardizedFileURL.path,
              let folder = try attributes(session.id), folder.isSymbolicLink == false, folder.isDirectory == true
        else { throw Failure.unavailable }
        let current = SavedSession(directory: session.id)
        guard current.canReport, current.reason == session.reason, current.date == session.date,
              current.durationNs == session.durationNs, current.frames == session.frames,
              current.markers == session.markers else { throw Failure.changed }
        let url = session.id.appendingPathComponent(IntervalLog.filename)
        guard let info = try attributes(url) else {
            return IntervalLog(sessionID: id, durationNs: session.durationNs)
        }
        guard info.isRegularFile == true, info.isSymbolicLink == false,
              let size = info.fileSize, (1...Self.maxLogBytes).contains(size) else { throw Failure.unavailable }
        let log = try JSONDecoder().decode(IntervalLog.self, from: Data(contentsOf: url))
        guard log.sessionID == id, log.durationNs == session.durationNs, !log.history.isEmpty else {
            throw Failure.unavailable
        }
        _ = try log.entries()
        return log
    }

    func saveInterval(_ value: ReportedInterval?, id: Int?, for session: SavedSession, in store: SessionStore,
                      expected: IntervalLog) throws -> IntervalLog {
        guard try intervals(for: session, in: store) == expected else { throw Failure.changed }
        let next = try expected.changing(id: id, to: value, at: Date())
        let bytes = try JSONEncoder().encode(next)
        guard bytes.count <= Self.maxLogBytes else { throw Failure.unavailable }
        try Task.checkCancellation()
        try bytes.write(to: session.id.appendingPathComponent(IntervalLog.filename), options: .atomic)
        let saved = try intervals(for: session, in: store)
        guard saved == next else { throw Failure.changed }
        return saved
    }
}
