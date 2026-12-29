import SkiMotionArchive
import Darwin
import Foundation

/// A recording or share keeps the store in use even if its view goes away.
/// Nothing on the main actor waits for file I/O.
final class SessionUse: Sendable {
    private final class Gate: @unchecked Sendable {
        private let lock = NSLock()
        private var active = [String: Set<UUID>]()
        private var removing = Set<String>()

        func enter(_ key: String, id: UUID, exclusive: Bool) -> Bool {
            lock.withLock {
                guard !removing.contains(key) else { return false }
                if exclusive {
                    guard active[key] == nil else { return false }
                    removing.insert(key)
                }
                active[key, default: []].insert(id)
                return true
            }
        }

        func holdsExclusive(_ key: String, id: UUID) -> Bool {
            lock.withLock { removing.contains(key) && active[key]?.contains(id) == true }
        }

        func leave(_ key: String, id: UUID) {
            lock.withLock {
                guard active[key]?.remove(id) != nil else { return }
                if active[key]?.isEmpty == true {
                    active[key] = nil
                    removing.remove(key)
                }
            }
        }
    }

    private static let gate = Gate()
    private let id = UUID()
    private let key: String

    init?(_ store: SessionStore, exclusive: Bool = false) {
        key = store.records.standardizedFileURL.path
        guard Self.gate.enter(key, id: id, exclusive: exclusive) else { return nil }
    }

    func holdsExclusive(_ store: SessionStore) -> Bool {
        key == store.records.standardizedFileURL.path && Self.gate.holdsExclusive(key, id: id)
    }

    func end() { Self.gate.leave(key, id: id) }
    deinit { end() }
}

struct RemovalPlan: Identifiable, Sendable {
    let session: SavedSession
    let title: String?
    let bytes: UInt64
    let sensors: [RawSensor]
    let includesAltitude: Bool
    let includesTravel: Bool
    let includesMarkers: Bool
    let includesIntervals: Bool
    let includesNote: Bool
    let includesConditions: Bool
    let unreadableNote: Bool
    fileprivate let items: [SessionRemoval.Item]

    let id = UUID()

    var size: String {
        bytes < 1_048_576 ? "1 MiB未満" : String(format: "約%.1f MiB", Double(bytes) / 1_048_576)
    }

    var contents: String {
        var labels = ["センサー記録"]
        labels += sensors.map { "追加の" + $0.title }
        if includesTravel { labels.append("速度と進行方向") }
        if includesAltitude { labels.append("相対高度と気圧") }
        if includesMarkers { labels.append("時刻の目印") }
        if includesIntervals { labels.append("区間とその変更履歴") }
        if unreadableNote { labels.append("読み込めないメモ・滑走条件") }
        else if includesNote { labels.append("タイトルとメモ") }
        if includesConditions { labels.append("滑走条件") }
        return labels.joined(separator: "、")
    }
}

/// All file inspection and cleanup is serialized with note writes on SessionNotes.
struct SessionRemoval {
    enum Outcome { case unchanged, pending, removed }
    private enum Failure: Error { case changed }

    struct Item: Equatable, Sendable {
        let file: URL
        let number: UInt64
        let size: UInt64

        init(_ file: URL, directory: Bool = false) throws {
            self.file = file
            let values = try FileManager.default.attributesOfItem(atPath: file.path)
            guard values[.type] as? FileAttributeType == (directory ? .typeDirectory : .typeRegular),
                  let number = values[.systemFileNumber] as? NSNumber,
                  let bytes = values[.size] as? NSNumber else { throw Failure.changed }
            self.number = number.uint64Value
            size = directory ? 0 : bytes.uint64Value
        }
    }

    private static let pending = ".ski-removing-"
    private static let members = Set([
        "metadata.json", "sensor-capabilities.json", "time-anchors.csv", "end.json",
        "gravity.csv", "attitude.csv", "rotation-rate.csv", "linear-acceleration.csv",
        "altimeter.csv", "altimeter.json", "travel.json", "travel.jsonl", SessionMarkers.filename, IntervalLog.filename
    ]).union(RawSensor.allCases.flatMap { [$0.rawValue + ".csv", $0.summaryName + ".json"] })

    let store: SessionStore
    private let erase: (URL, Bool) throws -> Void

    init(store: SessionStore, erase: @escaping (URL, Bool) throws -> Void = { file, directory in
        // Never recursively remove a directory that has acquired new contents.
        let status = directory ? rmdir(file.path) : unlink(file.path)
        guard status == 0 else { throw Failure.changed }
    }) {
        self.store = store
        self.erase = erase
    }

    private static func key(_ directory: URL, prefix: String) throws -> String {
        let name = directory.lastPathComponent
        let id = String(name.dropFirst(prefix.count))
        guard name.hasPrefix(prefix), UUID(uuidString: id)?.uuidString.lowercased() == id
        else { throw Failure.changed }
        return id
    }

    private func absent(_ file: URL) throws -> Bool {
        do {
            _ = try FileManager.default.attributesOfItem(atPath: file.path)
            return false
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
            return true
        }
    }

    private func noteFile(_ id: String) throws -> Item? {
        let directory = store.records.appendingPathComponent("notes", isDirectory: true)
        if try absent(directory) { return nil }
        _ = try Item(directory, directory: true)
        let note = directory.appendingPathComponent(id + ".json")
        return try absent(note) ? nil : Item(note)
    }

    private struct Header: Decodable {
        let schema: Int
        let source, session_id: String
    }

    private func files(_ directory: URL, id: String, pending: Bool) throws -> [Item] {
        _ = try Item(store.records, directory: true)
        let folder = try Item(directory, directory: true)
        var entries = [Item]()
        if let note = try noteFile(id) { entries.append(note) }
        var header: Item?
        for file in try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
            .sorted(by: { $0.path < $1.path }) {
            guard Self.members.contains(file.lastPathComponent) else { throw Failure.changed }
            let item = try Item(file)
            if file.lastPathComponent == "metadata.json" { header = item }
            else { entries.append(item) }
        }
        guard let header else {
            guard pending, entries.isEmpty else { throw Failure.changed }
            return [folder]
        }
        guard (1...65536).contains(header.size) else { throw Failure.changed }
        let data = try JSONDecoder().decode(Header.self, from: Data(contentsOf: header.file))
        guard data.schema == 1, data.source == "iOS Core Motion", data.session_id == id
        else { throw Failure.changed }
        return entries + [header, folder]
    }

    func preview(_ session: SavedSession, note: SessionNote?) throws -> RemovalPlan {
        let id = try Self.key(session.id, prefix: "ski-session-")
        guard session.id.deletingLastPathComponent().standardizedFileURL.path == store.records.standardizedFileURL.path,
              session.date != nil else { throw Failure.changed }
        let items = try files(session.id, id: id, pending: false)
        let fresh = SavedSession(directory: session.id)
        guard fresh.date == session.date, fresh.reason == session.reason, fresh.frames == session.frames,
              fresh.seconds == session.seconds, fresh.rate == session.rate,
              fresh.requestedSensors == session.requestedSensors,
              fresh.requestedAltitude == session.requestedAltitude else { throw Failure.changed }
        var total: UInt64 = 0
        for item in items {
            let (next, overflow) = total.addingReportingOverflow(item.size)
            guard !overflow else { throw Failure.changed }
            total = next
        }
        let names = Set(items.map { $0.file.lastPathComponent })
        // Include every on-disk sensor, even if a damaged summary cannot be displayed or shared.
        let sensors = RawSensor.allCases.filter {
            names.contains($0.rawValue + ".csv") || names.contains($0.summaryName + ".json")
        }
        let title = note?.text.title
        let hasFile = names.contains(id + ".json")
        let hasText = title?.isEmpty == false || note?.text.memo.isEmpty == false
        return RemovalPlan(session: session, title: title?.isEmpty == false ? title : nil, bytes: total,
                           sensors: sensors,
                           includesAltitude: names.contains("altimeter.csv") || names.contains("altimeter.json"),
                           includesTravel: names.contains("travel.json") || names.contains("travel.jsonl"),
                           includesMarkers: names.contains(SessionMarkers.filename),
                           includesIntervals: names.contains(IntervalLog.filename),
                           includesNote: hasFile && (hasText || note == nil),
                           includesConditions: hasFile && note?.text.conditions != nil,
                           unreadableNote: hasFile && note == nil, items: items)
    }

    func remove(_ confirmed: RemovalPlan, note: SessionNote?) -> Outcome {
        guard let use = SessionUse(store, exclusive: true) else { return .unchanged }
        defer { use.end() }
        do {
            let id = try Self.key(confirmed.session.id, prefix: "ski-session-")
            let pending = store.records.appendingPathComponent(Self.pending + id, isDirectory: true)
            let current = try preview(confirmed.session, note: note)
            guard confirmed.items == current.items, confirmed.title == current.title,
                  confirmed.includesNote == current.includesNote,
                  confirmed.includesConditions == current.includesConditions,
                  confirmed.unreadableNote == current.unreadableNote, try absent(pending),
                  renamex_np(confirmed.session.id.path, pending.path, UInt32(RENAME_EXCL)) == 0 else { return .unchanged }
            do {
                try cleanup(pending)
                return .removed
            } catch { return .pending }
        } catch { return .unchanged }
    }

    private func cleanup(_ directory: URL) throws {
        let id = try Self.key(directory, prefix: Self.pending)
        guard try absent(store.records.appendingPathComponent("ski-session-" + id))
        else { throw Failure.changed }
        // Keep the identifying header until the note and all streams are gone.
        let items = try files(directory, id: id, pending: true)
        for item in items.dropLast() { try erase(item.file, false) }
        guard try noteFile(id) == nil else { throw Failure.changed }
        try erase(directory, true)
        guard try absent(directory) else { throw Failure.changed }
    }

    func retry() throws -> Bool {
        let targets = try FileManager.default.contentsOfDirectory(at: store.records, includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent.hasPrefix(Self.pending) }
        guard !targets.isEmpty else { return true }
        guard let use = SessionUse(store, exclusive: true) else { return false }
        defer { use.end() }
        var complete = true
        for target in targets {
            do { try cleanup(target) }
            catch { complete = false }
        }
        return complete
    }
}
