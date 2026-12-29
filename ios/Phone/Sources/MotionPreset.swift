import Foundation

/// Only settings that never require an additional permission are eligible.
struct MotionPreset: Codable, Equatable, Sendable {
    let hz: Int
    let sensors: [RawSensor]

    init(hz: Int, sensors: Set<RawSensor>) {
        self.hz = hz
        self.sensors = RawSensor.allCases.filter(sensors.contains)
    }

    var valid: Bool {
        [25, 50, 100].contains(hz) && Set(sensors).count == sensors.count
    }

    func available(on supported: Set<RawSensor>) -> Self {
        Self(hz: hz, sensors: supported.intersection(sensors))
    }

    var summary: String {
        let names = sensors.map(\.title)
        return "\(hz) Hz　" + (names.isEmpty ? "追加センサーなし" : names.joined(separator: "、"))
    }
}

/// Serialize comparison and replacement across windows, independently of recording and exports.
actor PresetStore {
    static let shared = PresetStore()
    enum Failure: Error { case unreadable, changed }
    struct Entry: Codable, Equatable, Sendable {
        let schema: Int
        let revision: UUID
        let selection: MotionPreset
    }

    enum Snapshot: Equatable, Sendable {
        case empty, saved(Entry), invalid(Data)
    }

    func read(_ store: SessionStore) throws -> Snapshot {
        let url = store.records.appendingPathComponent("motion-preset.json")
        let info: URLResourceValues
        do {
            info = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
            return .empty
        }
        guard info.isRegularFile == true, info.isSymbolicLink == false,
              let size = info.fileSize, (0...1024).contains(size) else { throw Failure.unreadable }
        let bytes = try Data(contentsOf: url)
        guard let entry = try? JSONDecoder().decode(Entry.self, from: bytes),
              entry.schema == 1, entry.selection.valid else { return .invalid(bytes) }
        return .saved(entry)
    }

    func change(_ store: SessionStore, expected: Snapshot, to value: MotionPreset?) throws -> Snapshot {
        try Task.checkCancellation()
        guard try read(store) == expected else { throw Failure.changed }
        let url = store.records.appendingPathComponent("motion-preset.json")
        if let value {
            guard value.valid else { throw Failure.unreadable }
            let entry = Entry(schema: 1, revision: UUID(), selection: value)
            let data = try JSONEncoder().encode(entry)
            try store.prepare()
            try Task.checkCancellation()
            try data.write(to: url, options: .atomic)
            guard try read(store) == .saved(entry) else { throw Failure.changed }
            return .saved(entry)
        }
        try Task.checkCancellation()
        if expected != .empty { try FileManager.default.removeItem(at: url) }
        return .empty
    }
}
