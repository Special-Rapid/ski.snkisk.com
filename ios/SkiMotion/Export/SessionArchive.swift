import Foundation
import ZIPFoundation

public enum ArchiveFailure: Error {
    case incompleteSession, inconsistentData, invalidDestination
}

/// Projects a completed, private Core Motion session to elapsed times only.
/// Call off the main thread. The caller owns the returned temporary file.
public enum SessionArchive {
    static let channels = ["attitude", "gravity", "linear-acceleration", "rotation-rate"]
    private static let neutralDate = Date(timeIntervalSince1970: 946_728_000)

    private struct Metadata: Decodable {
        let schema, requested_hz: Int
        let session_id, source, clock, start_ns, attitude_frame, attitude_direction: String
    }

    private struct End: Decodable {
        let reason, elapsed_ns: String
        let frames, samples, timing_warnings: Int
    }

    public static func write(session: URL, in parent: URL,
                             cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        let fm = FileManager.default
        let root = parent.resolvingSymlinksInPath().standardizedFileURL
        let original = session.resolvingSymlinksInPath().standardizedFileURL
        guard root.path != original.path, !root.path.hasPrefix(original.path + "/") else {
            throw ArchiveFailure.invalidDestination
        }
        func check() throws {
            if cancelled() { throw CancellationError() }
        }
        try check()
        let fields = try load(Metadata.self, "metadata", from: original)
        let end = try load(End.self, "end", from: original)
        let capabilities = try load([String: String].self, "sensor-capabilities", from: original)
        guard fields.schema == 1, fields.clock == "systemUptime",
              fields.source == "iOS Core Motion", UUID(uuidString: fields.session_id) != nil,
              original.lastPathComponent == "ski-session-" + fields.session_id,
              let start = Int64(fields.start_ns), start >= 0,
              [25, 50, 100].contains(fields.requested_hz),
              fields.attitude_frame == "xArbitraryZVertical",
              ["device_to_reference", "reference_to_device", "unknown"].contains(fields.attitude_direction),
              channels.allSatisfy({ capabilities[$0] == "active" }),
              ["stopped", "time_limit", "interrupted", "overloaded", "error"].contains(end.reason),
              let duration = Int64(end.elapsed_ns), duration > 0,
              end.frames > 0, end.frames <= Int.max / channels.count,
              end.samples == end.frames * channels.count,
              (0...end.frames).contains(end.timing_warnings) else {
            throw ArchiveFailure.inconsistentData
        }

        let token = UUID().uuidString
        let work = root.appendingPathComponent(".export-" + token, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: work) }
        let staged = work.appendingPathComponent("session.zip")
        let destination = root.appendingPathComponent("SkiMotion-" + token + ".zip")
        let output = try RelativeRows.convert(session: original, work: work, id: fields.session_id,
                                              start: start, duration: duration, frames: end.frames,
                                              check: check)
        guard output.frames > 0 else { throw ArchiveFailure.incompleteSession }
        // A new ID links the four exported streams without linking repeat exports.
        try writeJSON("metadata", in: work, fields: [
            "schema": 2, "source": fields.source, "session_id": output.id,
            "clock": "sessionElapsed", "start_ns": "0", "requested_hz": fields.requested_hz,
            "attitude_frame": fields.attitude_frame, "attitude_direction": fields.attitude_direction
        ])
        try writeJSON("end", in: work, fields: [
            "reason": end.reason, "elapsed_ns": String(duration), "frames": output.frames,
            "samples": output.frames * channels.count, "excluded_before_start": end.frames - output.frames,
            "timing_warnings": end.timing_warnings
        ])
        try writeJSON("sensor-capabilities", in: work,
                      fields: Dictionary(uniqueKeysWithValues: channels.map { ($0, "active") }))

        let members = channels.map { $0 + ".csv" } + ["metadata.json", "end.json", "sensor-capabilities.json"]
        try pack(members: members, in: work, to: staged, check: check)
        try check()
        try fm.moveItem(at: staged, to: destination)
        return destination
    }

    private static func load<T: Decodable>(_ type: T.Type, _ name: String, from dir: URL) throws -> T {
        let file = try FileHandle(forReadingFrom: dir.appendingPathComponent(name + ".json"))
        defer { try? file.close() }
        guard let data = try file.read(upToCount: 65537), data.count <= 65536 else {
            throw ArchiveFailure.incompleteSession
        }
        return try JSONDecoder().decode(type, from: data)
    }

    private static func writeJSON(_ name: String, in dir: URL, fields: [String: Any]) throws {
        let data = try JSONSerialization.data(withJSONObject: fields, options: .sortedKeys)
        try data.write(to: dir.appendingPathComponent(name + ".json"), options: .withoutOverwriting)
    }

    private static func pack(members: [String], in work: URL, to staged: URL,
                             check: () throws -> Void) throws {
        let archive = try Archive(url: staged, accessMode: .create)
        for name in members {
            try check()
            let file = try FileHandle(forReadingFrom: work.appendingPathComponent(name))
            defer { try? file.close() }
            guard let length = Int64(exactly: try file.seekToEnd()), length > 0 else {
                throw ArchiveFailure.inconsistentData
            }
            try archive.addEntry(with: name, type: .file, uncompressedSize: length,
                                 modificationDate: neutralDate, compressionMethod: .deflate,
                                 bufferSize: 65536) { position, size in
                try check()
                return try archivePool {
                    try file.seek(toOffset: UInt64(position))
                    let needed = min(size, Int(length - position))
                    let chunk = try file.read(upToCount: needed) ?? Data()
                    guard chunk.count == needed else { throw ArchiveFailure.incompleteSession }
                    return chunk
                }
            }
        }
    }
}
