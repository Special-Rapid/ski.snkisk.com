import Foundation

public enum IntervalKind: String, CaseIterable, Codable, Sendable {
    case stopped, walking, preparation, skiing, longTurns = "long_turns", mediumTurns = "medium_turns", shortTurns = "short_turns"
    case lift, transit, handling, unknown
}

public enum IntervalConfidence: String, CaseIterable, Codable, Sendable {
    case unknown, low, medium, high
}

public struct ReportedInterval: Codable, Equatable, Sendable {
    public let startNs, endNs: Int64
    public let kind: IntervalKind
    public let confidence: IntervalConfidence
    public let memo: String

    public init(startNs: Int64, endNs: Int64, kind: IntervalKind, confidence: IntervalConfidence, memo: String) {
        self.startNs = startNs
        self.endNs = endNs
        self.kind = kind
        self.confidence = confidence
        self.memo = memo
    }

    func valid(duration: Int64) -> Bool {
        startNs >= 0 && startNs < endNs && endNs <= duration && memo.utf16.count <= 256
    }

    /// Elapsed decimal seconds, without rounding or a floating-point conversion.
    public static func parse(_ value: String) -> Int64? {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...20).contains(text.utf8.count) else { return nil }
        let parts = text.replacingOccurrences(of: ",", with: ".").split(separator: ".", omittingEmptySubsequences: false)
        guard (1...2).contains(parts.count), (1...10).contains(parts[0].count),
              parts.allSatisfy({ $0.utf8.allSatisfy { (48...57).contains($0) } }) else { return nil }
        let fraction = parts.count == 2 ? String(parts[1]) : ""
        guard parts.count == 1 || (1...9).contains(fraction.count) else { return nil }
        return Int64(String(parts[0]) + fraction + String(repeating: "0", count: 9 - fraction.count))
    }

    public static func seconds(_ ns: Int64) -> String {
        let whole = String(ns / 1_000_000_000)
        var fraction = String(format: "%09lld", ns % 1_000_000_000)
        while fraction.last == "0" { fraction.removeLast() }
        return fraction.isEmpty ? whole : whole + "." + fraction
    }
}

public struct IntervalLog: Codable, Equatable, Sendable {
    public static let filename = "intervals.json"
    public static let limit = 512
    public enum Action: String, Codable, Sendable { case create, update, delete }
    public struct Change: Codable, Equatable, Identifiable, Sendable {
        public let revision, intervalID: Int
        public let action: Action
        public let atMs: Int64
        public let value: ReportedInterval?
        public var id: Int { revision }
    }

    public let schema: Int
    public let method: String
    public let sessionID: String
    public let durationNs: Int64
    public private(set) var revision: Int
    public private(set) var history: [Change]

    public init(sessionID: String, durationNs: Int64) {
        schema = 1
        method = "self_report_after_recording"
        self.sessionID = sessionID
        self.durationNs = durationNs
        history = []
        revision = 0
    }

    // IDs are creation revisions. Replay also validates deleted entries.
    public func entries() throws -> [Int: Change] {
        guard schema == 1, method == "self_report_after_recording", durationNs > 0,
              revision == history.count, history.count <= Self.limit else { throw ArchiveFailure.inconsistentData }
        var active: [Int: Change] = [:]
        for (index, event) in history.enumerated() {
            guard event.revision == index + 1, event.atMs >= 0,
                  event.action == .create ? event.intervalID == event.revision : active[event.intervalID] != nil
            else { throw ArchiveFailure.inconsistentData }
            if event.action == .delete {
                guard event.value == nil else { throw ArchiveFailure.inconsistentData }
                active.removeValue(forKey: event.intervalID)
            } else {
                guard event.value?.valid(duration: durationNs) == true else { throw ArchiveFailure.inconsistentData }
                active[event.intervalID] = event
            }
        }
        return active
    }

    public func changing(id: Int?, to value: ReportedInterval?, at: Date) throws -> Self {
        guard history.count < Self.limit, id != nil || value != nil else { throw ArchiveFailure.inconsistentData }
        let ms = at.timeIntervalSince1970 * 1000
        guard ms.isFinite, (0..<Double(Int64.max)).contains(ms) else { throw ArchiveFailure.inconsistentData }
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

extension IntervalLog {
    public static let maxBytes = 1024 * 1024

    /// Read one closed recording's private log. A missing log cannot authorize an export.
    public static func read(in session: URL) throws -> Self {
        let file = session.appendingPathComponent(filename)
        let info = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard info.isRegularFile == true, info.isSymbolicLink == false,
              let size = info.fileSize, (1...maxBytes).contains(size) else {
            throw ArchiveFailure.inconsistentData
        }
        let input = try FileHandle(forReadingFrom: file)
        defer { try? input.close() }
        guard let bytes = try input.read(upToCount: maxBytes + 1), bytes.count == size else {
            throw ArchiveFailure.inconsistentData
        }
        let log = try JSONDecoder().decode(Self.self, from: bytes)
        guard !log.history.isEmpty, UUID(uuidString: log.sessionID)?.uuidString.lowercased() == log.sessionID,
              session.lastPathComponent == "ski-session-" + log.sessionID else {
            throw ArchiveFailure.inconsistentData
        }
        _ = try log.entries()
        return log
    }

    /// Keep the confirmation order identical to the emitted rows.
    public func currentReports() throws -> [ReportedInterval] {
        try entries().values.compactMap { $0.value }.sorted {
            ($0.startNs, $0.endNs, $0.kind.rawValue, $0.confidence.rawValue) <
                ($1.startNs, $1.endNs, $1.kind.rawValue, $1.confidence.rawValue)
        }
    }

    /// Include no revision identifier, edits, free text or edit timestamps.
    func projection(id: String) throws -> [String: Any] {
        let values = try currentReports()
        guard !values.isEmpty else { throw ArchiveFailure.incompleteSession }
        let rows = values.map { ["start_ns": String($0.startNs), "end_ns": String($0.endNs),
                                 "kind": $0.kind.rawValue, "confidence": $0.confidence.rawValue] }
        return ["schema": 1, "session_id": id, "duration_ns": String(durationNs),
                "method": method, "current": rows]
    }
}
