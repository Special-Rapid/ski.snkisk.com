import Foundation
import SkiMotionArchive

extension RawSensor {
    var title: String {
        switch self {
        case .accelerometer: "加速度"
        case .gyroscope: "角速度"
        case .magnetometer: "磁場"
        }
    }
}

struct ShareRequest: Sendable {
    let session: SavedSession
    let acceleration: Bool
}

struct SavedSession: Identifiable, Sendable {
    let id: URL
    let date: Date?
    let rate: Int?
    let placement: Placement?
    let recordingApp: RecordingApp
    let reason: SessionEnd?
    let seconds: Double
    let frames: Int
    let warnings: Int
    let timing: FrameTiming?
    let clockShifts: Int?
    let requestedAcceleration: Bool
    let acceleration: SensorSummary?
    var canShareAcceleration: Bool {
        guard canShare, reason?.normal == true, requestedAcceleration, let acceleration else { return false }
        return acceleration.status == .finished && acceleration.timing.frames > 0
    }
    var canShare: Bool { reason != nil && frames > 0 }

    private struct Header: Decodable {
        let schema, requested_hz: Int
        let session_id, source, start_utc: String
    }
    private struct End: Decodable {
        let reason, elapsed_ns: String
        let frames, samples, timing_warnings: Int
    }

    private struct Choice: Decodable { let record_acceleration: Bool }

    private struct LocalStop: Decodable { let stop_detail: String }

    private struct Details: Decodable {
        let timing: FrameTiming
        let timingCheck: String
        let clockShifts: Int
    }

    init(directory: URL) {
        // FileManager can return a different spelling of the temporary-volume prefix.
        id = directory.standardizedFileURL
        func read(_ name: String) throws -> Data {
            let input = try FileHandle(forReadingFrom: directory.appendingPathComponent(name))
            defer { try? input.close() }
            guard let bytes = try input.read(upToCount: 65537), bytes.count <= 65536 else {
                throw CocoaError(.fileReadCorruptFile)
            }
            return bytes
        }
        let data = try? read("metadata.json")
        let header = data.flatMap { try? JSONDecoder().decode(Header.self, from: $0) }
        let fields = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        requestedAcceleration = data.flatMap {
            try? JSONDecoder().decode(Choice.self, from: $0)
        }?.record_acceleration == true
        placement = Placement(fields: fields?["placement"] as? [String: String])
        recordingApp = RecordingApp(version: fields?["app_version"] as? String, build: fields?["app_build"] as? String)
        let marker = try? read("end.json")
        let end = marker.flatMap { try? JSONDecoder().decode(End.self, from: $0) }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        date = header.flatMap { formatter.date(from: $0.start_utc) }
        rate = header?.requested_hz
        guard let header, header.schema == 1, header.source == "iOS Core Motion", date != nil,
              UUID(uuidString: header.session_id) != nil,
              directory.lastPathComponent == "ski-session-" + header.session_id,
              [25, 50, 100].contains(header.requested_hz),
              let end, let status = SessionEnd(rawValue: end.reason), status != .lowStorage,
              let elapsed = Int64(end.elapsed_ns), elapsed > 0,
              (0...(Int.max / 4)).contains(end.frames), end.samples == end.frames * 4,
              end.frames > 0 || (status != .stopped && status != .timeLimit),
              (0...end.frames).contains(end.timing_warnings) else {
            reason = nil
            seconds = 0
            frames = 0
            warnings = 0
            timing = nil
            clockShifts = nil
            acceleration = nil
            return
        }
        let detail = marker.flatMap { try? JSONDecoder().decode(LocalStop.self, from: $0) }
        reason = status == .interrupted && detail?.stop_detail == SessionEnd.lowStorage.rawValue
            ? .lowStorage : status
        if requestedAcceleration, let bytes = try? read("acceleration.json"),
           let summary = try? JSONDecoder().decode(SensorSummary.self, from: bytes),
           summary.schema == 1, summary.sensor == nil, summary.unit == nil,
           summary.sessionID == header.session_id, summary.requestedHz == header.requested_hz,
           summary.status != .waiting, summary.status != .receiving,
           summary.status != .finished || summary.timing.frames > 0,
           summary.status != .notStarted || summary.timing.frames == 0,
           summary.timing.matches(frames: summary.timing.frames, warnings: summary.timing.warnings, elapsedNs: elapsed) {
            acceleration = summary
        } else {
            acceleration = nil
        }
        seconds = Double(elapsed) / 1e9
        frames = end.frames
        warnings = end.timing_warnings
        // Optional details cannot invalidate an otherwise shareable legacy recording.
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let marker, let details = try? decoder.decode(Details.self, from: marker),
           (0...(frames + 1)).contains(details.clockShifts),
           details.timing.matches(frames: frames, warnings: warnings, elapsedNs: elapsed),
           details.timingCheck == details.timing.check(session: header.session_id, elapsedNs: elapsed,
                                                       shifts: details.clockShifts) {
            timing = details.timing
            clockShifts = details.clockShifts
        } else {
            timing = nil
            clockShifts = nil
        }
    }
}

struct SharedLog: Identifiable, Sendable {
    let id: URL
    let use: SessionUse
    func discard() {
        try? FileManager.default.removeItem(at: id.deletingLastPathComponent())
        use.end()
    }
}

struct SessionStore: Sendable {
    let records: URL
    let temporary: URL

    func prepare() throws {
        var directory = records
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try directory.setResourceValues(flags)
    }

    func history() throws -> [SavedSession] {
        try prepare()
        let children = try FileManager.default.contentsOfDirectory(
            at: records, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey]
        )
        return try children.compactMap { file -> SavedSession? in
            guard file.lastPathComponent.hasPrefix("ski-session-") else { return nil }
            let flags = try file.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard flags.isDirectory == true, flags.isSymbolicLink == false else { return nil }
            return SavedSession(directory: file)
        }.sorted { ($0.date ?? .distantPast) > ($1.date ?? .distantPast) }
    }

    func export(_ session: SavedSession, acceleration: Bool = false) throws -> SharedLog {
        try Task.checkCancellation()
        guard let use = SessionUse(self), session.canShare, !acceleration || session.canShareAcceleration,
              session.id.deletingLastPathComponent().standardizedFileURL.path == records.standardizedFileURL.path
        else { throw ArchiveFailure.incompleteSession }
        let folder = temporary.appendingPathComponent("ski-share-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        do {
            let url = acceleration
                ? try SessionArchive.writeAcceleration(session: session.id, in: folder)
                : try SessionArchive.write(session: session.id, in: folder)
            try Task.checkCancellation()
            return SharedLog(id: url, use: use)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
    }
}
