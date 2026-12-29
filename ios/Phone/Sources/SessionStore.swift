import Foundation
import SkiMotionArchive

extension RawSensor {
    var archiveSensor: SessionArchive.Sensor {
        switch self {
        case .accelerometer: .accelerometer
        case .gyroscope: .gyroscope
        case .magnetometer: .magnetometer
        }
    }

    var title: String { archiveSensor.title }
}

typealias ShareSensor = SessionArchive.Sensor

extension ShareSensor {
    var title: String {
        switch self {
        case .accelerometer: "加速度"
        case .gyroscope: "角速度"
        case .magnetometer: "磁場"
        case .altimeter: "相対高度と気圧"
        }
    }
}

struct ShareRequest: Sendable {
    let session: SavedSession
    let sensor: ShareSensor?
    var checkingReports = false
    var travelOnly = false

    var title: String {
        if travelOnly { return "速度と進行方向だけを共有しますか？" }
        return sensor.map { $0.title + "だけのZIPを作成しますか？" } ?? "記録のZIPを作成しますか？"
    }

    var message: String {
        if travelOnly {
            guard let travel = session.travel, let status = travel.exportStatus else {
                return "測位の保存内容を確認できません。"
            }
            let notice = switch status {
            case .finished: ""
            case .interrupted: "測位は途中で終了しました。停止理由は共有しません。\n"
            case .silent, .limitReached: "\(travel.status.message)。\n"
            }
            return "全\(travel.rows)件。速度は\(travel.speeds)件、進行方向は\(travel.courses)件が有効です。"
                + "時刻の保留は\(travel.held)件です。\n"
                + notice
                + "無効な値も含め、経過時間、精度、測位の出所を共有します。移動の様子が推測されることがあります。"
                + "緯度・経度、日時、ほかのセンサー、区間、メモは含みません。"
        }
        let contents = switch sensor {
        case nil: "通常の4種類の動きだけ"
        case .accelerometer: "重力を含む3軸の加速度だけ"
        case .gyroscope: "ジャイロで別に測った3軸の角速度だけ"
        case .magnetometer: "3軸の磁場だけ"
        case .altimeter: "初回を基準にした相対高度と気圧だけ"
        }
        let caution = switch sensor {
        case .magnetometer: "磁場から周囲の環境が推測されることがあります。"
        case .altimeter: "気圧から周囲の環境が推測されることがあります。"
        default: ""
        }
        return contents + "を経過時間とともに共有します。ほかの測定値、区間、日時、メモは含みません。" + caution + "共有先を確認してください。"
    }
}

struct SavedSession: Identifiable, Sendable {
    let id: URL
    let date: Date?
    let rate: Int?
    let placement: Placement?
    let recordingApp: RecordingApp
    let reason: SessionEnd?
    let seconds: Double
    let durationNs: Int64
    let frames: Int
    let warnings: Int
    let timing: FrameTiming?
    let clockShifts: Int?
    let device: DeviceSummary?
    let canRecover: Bool
    let markers: [Int64]?
    let hasIntervalFile: Bool
    let requestedSensors: [RawSensor]
    let summaries: [RawSensor: SensorSummary]
    let requestedTravel: Bool
    let travel: TravelSummary?
    let requestedAltitude: Bool
    let altitude: AltitudeSummary?
    var canShare: Bool { reason != nil && frames > 0 }

    var canShareTravel: Bool {
        canShare && reason?.normal == true && requestedTravel && travel?.canExport == true
            && durationNs <= 10_800_000_000_000 && frames <= 2_000_000
    }

    func canShare(_ sensor: ShareSensor?) -> Bool {
        guard let sensor else { return canShare }
        guard canShare, reason?.normal == true else { return false }
        if sensor == .altimeter {
            guard let altitude, seconds <= 10_800, altitude.status == .finished else { return false }
            return (1...2_000_000).contains(altitude.timing.frames)
                && altitude.timing.beforeStart == 0 && altitude.timing.receiptBeforeStart == 0
                && (altitude.referenceElapsedNs ?? -1) >= 0
        }
        guard let raw = RawSensor.allCases.first(where: { $0.archiveSensor == sensor }),
              let summary = summaries[raw] else { return false }
        return summary.status == .finished && (1...2_000_000).contains(summary.timing.frames)
            && (sensor == .accelerometer || seconds <= 10_800)
    }

    private struct Header: Decodable {
        let schema, requested_hz: Int
        let session_id, source, start_utc: String
    }
    private struct End: Decodable {
        let reason, elapsed_ns: String
        let frames, samples, timing_warnings: Int
    }

    private struct LocalStop: Decodable { let stop_detail: String }

    private struct TravelChoice: Decodable { let record_travel: Bool }

    private struct Conditions: Decodable { let device: DeviceSummary }

    private struct Details: Decodable {
        let timing: FrameTiming
        let timingCheck: String
        let clockShifts: Int
    }

    init(directory: URL) {
        // FileManager can return a different spelling of the temporary-volume prefix.
        id = directory.standardizedFileURL
        hasIntervalFile = FileManager.default.fileExists(atPath: directory.appendingPathComponent(IntervalLog.filename).path)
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
        let choices = data.flatMap { try? JSONDecoder().decode(SessionArchive.SensorChoice.self, from: $0) }
        requestedTravel = data.flatMap { try? JSONDecoder().decode(TravelChoice.self, from: $0) }?.record_travel == true
        requestedAltitude = choices?.includes(.altimeter) == true
        requestedSensors = RawSensor.allCases.filter { choices?.includes($0.archiveSensor) == true }
        placement = Placement(fields: fields?["placement"] as? [String: String])
        recordingApp = RecordingApp(version: fields?["app_version"] as? String, build: fields?["app_build"] as? String)
        let marker = try? read("end.json")
        let end = marker.flatMap { try? JSONDecoder().decode(End.self, from: $0) }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        date = header.flatMap { formatter.date(from: $0.start_utc) }
        rate = header?.requested_hz
        canRecover = marker == nil && date != nil && header?.schema == 1
            && header?.source == "iOS Core Motion" && UUID(uuidString: header?.session_id ?? "") != nil
            && [25, 50, 100].contains(rate ?? 0) && directory.lastPathComponent.hasPrefix("ski-session-")
            && header?.session_id == String(directory.lastPathComponent.dropFirst("ski-session-".count))
            && SessionArchive.canAttemptRecovery(directory)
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
            durationNs = 0
            frames = 0
            warnings = 0
            timing = nil
            clockShifts = nil
            device = nil
            markers = header.map { SessionMarkers.load(in: directory, id: $0.session_id, duration: SessionMarkers.limitNs) } ?? []
            summaries = [:]
            travel = nil
            altitude = nil
            return
        }
        let detail = marker.flatMap { try? JSONDecoder().decode(LocalStop.self, from: $0) }
        reason = status == .interrupted && detail?.stop_detail == SessionEnd.lowStorage.rawValue
            ? .lowStorage : status
        var valid = [RawSensor: SensorSummary]()
        for sensor in requestedSensors {
            guard let bytes = try? read(sensor.summaryName + ".json"),
                  let summary = try? JSONDecoder().decode(SensorSummary.self, from: bytes),
                  summary.schema == 1,
                  summary.sensor == (sensor == .accelerometer ? nil : sensor),
                  summary.unit == (sensor == .accelerometer ? nil : sensor.unit),
                  summary.sessionID == header.session_id, summary.requestedHz == header.requested_hz,
                  summary.status != .waiting, summary.status != .receiving,
                  summary.status != .finished || summary.timing.frames > 0,
                  summary.status != .notStarted || summary.timing.frames == 0,
                  summary.timing.matches(frames: summary.timing.frames, warnings: summary.timing.warnings,
                                         elapsedNs: elapsed) else { continue }
            valid[sensor] = summary
        }
        summaries = valid
        func hasTravelRows() -> Bool {
            let file = directory.appendingPathComponent("travel.jsonl")
            let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
            return info?.isRegularFile == true && info?.isSymbolicLink == false && (info?.fileSize ?? 0) > 0
        }
        if requestedTravel, let bytes = try? read("travel.json"),
           let item = try? JSONDecoder().decode(TravelSummary.self, from: bytes),
           item.consistent(with: header.session_id),
           item.rows == 0 || hasTravelRows() {
            travel = item
        } else {
            travel = nil
        }
        if requestedAltitude, let bytes = try? read("altimeter.json"),
           let item = try? JSONDecoder().decode(AltitudeSummary.self, from: bytes),
           item.accepted(session: header.session_id, elapsed: elapsed) {
            altitude = item
        } else {
            altitude = nil
        }
        markers = SessionMarkers.load(in: directory, id: header.session_id, duration: elapsed)
        durationNs = elapsed
        seconds = Double(elapsed) / 1e9
        frames = end.frames
        warnings = end.timing_warnings
        // Optional details cannot invalidate an otherwise shareable legacy recording.
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let marker, let item = try? decoder.decode(Conditions.self, from: marker).device,
           item.valid(session: header.session_id, elapsed: elapsed) {
            device = item
        } else {
            device = nil
        }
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

private extension AltitudeSummary {
    func accepted(session: String, elapsed: Int64) -> Bool {
        guard schema == 1, sessionID == session, sensor == "altimeter",
              reference == "first_event", units == ["m", "kPa"],
              status != .waiting, status != .receiving,
              timing.matches(frames: timing.frames, warnings: timing.warnings,
                             elapsedNs: elapsed, cadence: .altimeter) else { return false }
        if timing.frames == 0 {
            return status != .finished && referenceElapsedNs == nil && firstRelativeMeters == nil
        }
        guard [.finished, .sensorError, .overloaded, .silent, .lowStorage].contains(status),
              let start = referenceElapsedNs, start <= elapsed,
              (start >= 0 || timing.beforeStart > 0),
              let meters = firstRelativeMeters, meters.isFinite, abs(meters) <= 1e12 else { return false }
        return true
    }
}

struct IntervalSharePlan: Identifiable, Sendable {
    let id = UUID()
    let session: SavedSession
    let log: IntervalLog
    let intervals: [ReportedInterval]
    let use: SessionUse

    init(_ session: SavedSession, log: IntervalLog, use: SessionUse) throws {
        let current = try log.currentReports()
        guard !current.isEmpty else { throw IntervalShareIssue.empty }
        self.session = session
        self.log = log
        self.use = use
        intervals = current
    }
}

enum IntervalShareIssue: Error { case empty }

struct SharedLog: Identifiable, Sendable {
    let id: URL
    let use: SessionUse
    let session: URL
    let recovery: SessionArchive.Recovery?

    func discard() {
        try? FileManager.default.removeItem(at: id.deletingLastPathComponent())
        use.end()
    }
}

enum RecoveryIssue: Error { case busy, unavailable }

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

    func export(_ session: SavedSession, sensor: ShareSensor? = nil, recovering: Bool = false,
                plan: IntervalSharePlan? = nil, travelOnly: Bool = false) throws -> SharedLog {
        try Task.checkCancellation()
        if travelOnly {
            guard sensor == nil, !recovering, plan == nil, session.canShareTravel else {
                throw ArchiveFailure.incompleteSession
            }
        }
        let eligible = recovering ? (sensor == nil && session.canRecover) : session.canShare(sensor)
        guard eligible, session.id.deletingLastPathComponent().standardizedFileURL.path == records.standardizedFileURL.path
        else { throw ArchiveFailure.incompleteSession }
        if let plan {
            let actual = SavedSession(directory: session.id)
            guard plan.use.holdsExclusive(self), !recovering, sensor == nil,
                  session.canReport, plan.session.id == session.id,
                  actual.canReport, actual.frames == plan.session.frames, actual.date == plan.session.date,
                  actual.durationNs == plan.session.durationNs, actual.reason == plan.session.reason
            else { throw ArchiveFailure.inconsistentData }
        }
        guard let use = plan?.use ?? SessionUse(self, exclusive: recovering || travelOnly) else {
            if recovering { throw RecoveryIssue.busy }
            throw ArchiveFailure.incompleteSession
        }
        let folder = temporary.appendingPathComponent("ski-share-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        do {
            let url: URL
            var preview: SessionArchive.Recovery?
            if recovering {
                let attributes = try FileManager.default.attributesOfItem(atPath: session.id.path)
                guard attributes[.type] as? FileAttributeType == .typeDirectory else {
                    throw ArchiveFailure.incompleteSession
                }
                let recovered: SessionArchive.Recovery
                do { recovered = try SessionArchive.recover(session: session.id, in: folder) }
                catch is ArchiveFailure { throw RecoveryIssue.unavailable }
                preview = recovered
                url = recovered.url
            } else if travelOnly {
                let actual = SavedSession(directory: session.id)
                guard actual.canShareTravel, actual.reason == session.reason, actual.date == session.date,
                      actual.frames == session.frames, actual.durationNs == session.durationNs,
                      let confirmed = session.travel, actual.travel == confirmed else {
                    throw ArchiveFailure.inconsistentData
                }
                url = try SessionArchive.writeTravel(session: session.id, in: folder, confirmed: confirmed)
            } else if let plan {
                url = try SessionArchive.writeReported(session: session.id, in: folder, confirmed: plan.log)
            } else if let sensor {
                url = try SessionArchive.writeSensor(sensor, session: session.id, in: folder)
            } else {
                url = try SessionArchive.write(session: session.id, in: folder)
            }
            try Task.checkCancellation()
            return SharedLog(id: url, use: use, session: session.id, recovery: preview)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
    }
}
