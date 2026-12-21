import Foundation

struct MarkerProgress: Equatable, Sendable {
    var count = 0
    var latestNs: Int64?
    var pending = false
    var failed = false
    var available: Bool { !pending && count < SessionMarkers.limit }

    /// Keep an accidental second tap out even if the first write already finished.
    func acceptsTap(at offset: Int64) -> Bool {
        guard available, (0..<SessionMarkers.limitNs).contains(offset) else { return false }
        guard let latestNs else { return true }
        return offset - latestNs >= 300_000_000
    }
}

/// The marker file is independent of sensor files and never an archive member.
struct SessionMarkers: Codable {
    static let limit = 128
    static let limitNs: Int64 = 7_200_000_000_000
    static let filename = "markers.json"

    private let schema: Int
    private let session_id: String
    private let elapsed_ns: [String]

    private static func read(_ url: URL, id: String, duration: Int64) throws -> [Int64] {
        let manager = FileManager.default
        do {
            let file = try manager.attributesOfItem(atPath: url.path)
            guard file[.type] as? FileAttributeType == .typeRegular,
                  let size = (file[.size] as? NSNumber)?.intValue, (1...4096).contains(size) else {
                throw CocoaError(.fileReadCorruptFile)
            }
        } catch let error as CocoaError where error.code == .fileNoSuchFile || error.code == .fileReadNoSuchFile {
            return []
        }
        let data = try Data(contentsOf: url)
        let saved = try JSONDecoder().decode(Self.self, from: data)
        guard saved.schema == 1, saved.session_id == id, (1...limit).contains(saved.elapsed_ns.count) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        var times = [Int64]()
        for text in saved.elapsed_ns {
            guard let t = Int64(text), String(t) == text, t > (times.last ?? -1), t <= duration, t < limitNs else {
                throw CocoaError(.fileReadCorruptFile)
            }
            times.append(t)
        }
        return times
    }

    static func load(in directory: URL, id: String, duration: Int64) -> [Int64]? {
        guard directory.lastPathComponent == "ski-session-" + id, UUID(uuidString: id) != nil else { return nil }
        return try? read(directory.appendingPathComponent(filename), id: id, duration: duration)
    }

    // One writer per live recording. An unreadable or unexpected list must not be replaced.
    static func append(in directory: URL, id: String, expected: MarkerProgress, offset: Int64) -> Bool {
        guard (0..<limitNs).contains(offset), expected.available,
              let current = load(in: directory, id: id, duration: offset), current.count == expected.count,
              current.last == expected.latestNs, offset > (current.last ?? -1) else { return false }
        let updated = Self(schema: 1, session_id: id, elapsed_ns: (current + [offset]).map { String($0) })
        do {
            let data = try JSONEncoder().encode(updated)
            guard data.count <= 4096 else { return false }
            try data.write(to: directory.appendingPathComponent(filename), options: .atomic)
            return true
        } catch {
            return false
        }
    }
}
