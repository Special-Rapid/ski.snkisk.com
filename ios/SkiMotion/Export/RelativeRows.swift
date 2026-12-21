import Foundation

// Foundation may keep autoreleased buffers alive until the caller returns.
// A long export must drain those objects in bounded batches on Apple platforms.
func archivePool<T>(_ work: () throws -> T) rethrows -> T {
    #if canImport(ObjectiveC)
    return try autoreleasepool(invoking: work)
    #else
    return try work()
    #endif
}

/// Source rows are emitted by SessionWriter with numeric values and no quoting.
/// Keep one row per stream in flight and only project explicitly supported columns.
private final class ChannelRows {
    private static let columns = ["session_id", "stream_id", "sequence", "native_timestamp_ns",
                                  "session_elapsed_ns", "received_elapsed_ns", "received_utc",
                                  "accuracy", "status", "values_native", "native_time_s"]
    private static let flags: Set<Substring> = [
        "ok", "before_start", "receipt_before_start", "early_receipt", "reversed",
        "duplicate", "receipt_reversed", "gap"
    ]
    private let channel: String
    private let recovering: Bool
    private let input: FileHandle
    private let output: FileHandle
    private var buffer = Data()
    private var pending = Data("session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,status,values_native\n".utf8)
    private var columnCount = 0
    private var previous: (measured: Int64, received: Int64)?

    init(_ name: String, session: URL, work: URL, recovering: Bool = false) throws {
        self.recovering = recovering
        channel = name
        input = try FileHandle(forReadingFrom: session.appendingPathComponent(name + ".csv"))
        let target = work.appendingPathComponent(name + ".csv")
        try Data().write(to: target, options: .withoutOverwriting)
        output = try FileHandle(forWritingTo: target)
        guard let header = try line() else { throw ArchiveFailure.incompleteSession }
        let names = header.split(separator: ",", omittingEmptySubsequences: false).map(String.init)
        guard names.starts(with: Self.columns), names.count <= 32,
              !recovering || names == Self.columns else {
            throw ArchiveFailure.inconsistentData
        }
        columnCount = names.count
    }

    private func line() throws -> String? {
        while true {
            if let newline = buffer.firstIndex(of: 10) {
                let row = buffer[..<newline]
                guard row.count <= 8192, let text = String(data: row, encoding: .utf8) else {
                    throw ArchiveFailure.inconsistentData
                }
                buffer.removeSubrange(...newline)
                return text
            }
            guard buffer.count <= 8192 else { throw ArchiveFailure.inconsistentData }
            guard let data = try input.read(upToCount: 65536), !data.isEmpty else {
                guard buffer.isEmpty else { throw ArchiveFailure.incompleteSession }
                return nil
            }
            buffer.append(data)
        }
    }

    struct Row {
        let measured: Int64
        let received: Int64
        let status: Substring
        let values: String
        let utc: Substring
    }

    func read(id: String, sequence: Int, start: Int64, duration: Int64) throws -> Row {
        guard let row = try next(id: id, sequence: sequence, start: start, duration: duration) else {
            throw ArchiveFailure.incompleteSession
        }
        return row
    }

    func next(id: String, sequence: Int, start: Int64, duration: Int64) throws -> Row? {
        guard let text = try line() else { return nil }
        let fields = text.split(separator: ",", omittingEmptySubsequences: false)
        guard fields.count == columnCount, fields[0] == id, fields[1] == channel,
              Int(fields[2]) == sequence,
              let native = Int64(fields[3]), native >= 0,
              let measured = Int64(fields[4]), measured == native - start, measured <= duration,
              let received = Int64(fields[5]), received <= duration,
              !fields[8].isEmpty,
              fields[8].split(separator: "|", omittingEmptySubsequences: false).allSatisfy(Self.flags.contains)
        else { throw ArchiveFailure.inconsistentData }
        if recovering {
            guard fields[2] == String(sequence), fields[3] == String(native),
                  fields[4] == String(measured), fields[5] == String(received),
                  fields[6].utf8.count == 24, fields[6].last == "Z", fields[7].isEmpty,
                  let seconds = Double(fields[10]), seconds.isFinite, seconds >= 0,
                  Int64(exactly: (seconds * 1e9).rounded()) == native else {
                throw ArchiveFailure.inconsistentData
            }
        }
        // Flags refer to the original sequence, including pre-start rows.
        let altitude = channel == "altimeter"
        if altitude && (measured < 0 || received < 0) {
            // Never drop the event that defined the device's relative zero.
            throw ArchiveFailure.inconsistentData
        }
        if recovering || SessionArchive.Sensor(rawValue: channel) != nil {
            guard (-start...Int64.max - start).contains(received) else {
                throw ArchiveFailure.inconsistentData
            }
            var flags = [String]()
            if measured < 0 { flags.append("before_start") }
            if received < 0 { flags.append("receipt_before_start") }
            if received < measured { flags.append("early_receipt") }
            if let last = previous {
                let interval = measured - last.measured
                if interval < 0 { flags.append("reversed") }
                if interval == 0 { flags.append("duplicate") }
                if received < last.received { flags.append("receipt_reversed") }
                if interval > (altitude ? 10_000_000_000 : 250_000_000) { flags.append("gap") }
            }
            let expected = flags.isEmpty ? "ok" : flags.joined(separator: "|")
            guard fields[8] == expected else { throw ArchiveFailure.inconsistentData }
            previous = (measured, received)
        }
        let values = fields[9].split(separator: " ")
        let width = altitude ? 2 : (channel == "attitude" ? 4 : 3)
        guard values.count == width else {
            throw ArchiveFailure.inconsistentData
        }
        let numbers = try values.map { field -> String in
            guard let value = Double(field), value.isFinite, abs(value) <= 1e12 else {
                throw ArchiveFailure.inconsistentData
            }
            return String(value)
        }
        if altitude {
            guard let kPa = Double(numbers[1]), kPa > 0 else { throw ArchiveFailure.inconsistentData }
        }
        let canonical = numbers.joined(separator: " ")
        if recovering {
            guard fields[9] == canonical else { throw ArchiveFailure.inconsistentData }
            if channel == "attitude" {
                let norm = sqrt(values.compactMap { Double($0) }.reduce(0) { $0 + $1 * $1 })
                guard abs(norm - 1) <= 0.001 else { throw ArchiveFailure.inconsistentData }
            }
        }
        return Row(measured: measured, received: received, status: fields[8],
                   values: canonical, utc: fields[6])
    }

    func append(_ row: Row, id: String, sequence: Int) throws {
        let text = "\(id),\(channel),\(sequence),\(row.measured),\(row.received),\(row.status),\(row.values)\n"
        pending.append(contentsOf: text.utf8)
        if pending.count >= 65536 {
            try output.write(contentsOf: pending)
            pending.removeAll(keepingCapacity: true)
        }
    }

    func finish() throws {
        guard try line() == nil else { throw ArchiveFailure.inconsistentData }
        try finishPrefix()
    }

    func finishPrefix() throws {
        try output.write(contentsOf: pending)
        try output.close()
        try input.close()
    }
}

enum RelativeRows {
    struct Prefix {
        let id = UUID().uuidString.lowercased()
        var frames = 0
        var excluded = 0
        var lastNs: Int64 = 0
        var warnings = 0
        var boundary = SessionArchive.RecoveryBoundary.availableEnd
    }

    /// Commit a frame to the temporary projection only after checking all four
    /// streams. Read errors and output errors abort the job, never shorten it.
    static func recover(session: URL, work: URL, id: String, start: Int64,
                        check: () throws -> Void) throws -> Prefix {
        let streams = try SessionArchive.channels.map {
            try ChannelRows($0, session: session, work: work, recovering: true)
        }
        var prefix = Prefix()
        let stamp = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
        var finished = false
        while !finished {
            try check()
            try archivePool {
                for _ in 0..<128 {
                    let index = prefix.frames + prefix.excluded + 1
                    let frame: [ChannelRows.Row]
                    do {
                        frame = try streams.compactMap {
                            try $0.next(id: id, sequence: index, start: start, duration: 10_800_000_000_000)
                        }
                    } catch ArchiveFailure.incompleteSession {
                        prefix.boundary = .partialRow
                        finished = true
                        break
                    } catch ArchiveFailure.inconsistentData {
                        prefix.boundary = .inconsistentRow
                        finished = true
                        break
                    }
                    guard let first = frame.first else {
                        finished = true
                        break
                    }
                    guard frame.count == streams.count else {
                        prefix.boundary = .unequalLengths
                        finished = true
                        break
                    }
                    guard (try? stamp.parse(String(first.utc))) != nil, frame.allSatisfy({
                        $0.measured == first.measured && $0.received == first.received
                            && $0.status == first.status && $0.utc == first.utc
                    }), prefix.frames == 0 || min(first.measured, first.received) >= 0 else {
                        prefix.boundary = .inconsistentRow
                        finished = true
                        break
                    }
                    guard index <= 2_000_000 else { throw ArchiveFailure.inconsistentData }
                    if min(first.measured, first.received) < 0 {
                        prefix.excluded += 1
                        continue
                    }
                    prefix.frames += 1
                    prefix.lastNs = max(prefix.lastNs, first.measured, first.received)
                    if first.status != "ok" { prefix.warnings += 1 }
                    for (stream, row) in zip(streams, frame) {
                        try stream.append(row, id: prefix.id, sequence: prefix.frames)
                    }
                }
            }
        }
        guard prefix.frames > 0 else { throw ArchiveFailure.incompleteSession }
        for stream in streams { try stream.finishPrefix() }
        return prefix
    }

    struct AltitudeReference {
        let elapsed: Int64
        let meters: Double
    }

    static func convert(session: URL, work: URL, id: String, start: Int64, duration: Int64,
                        frames: Int, channels: [String], reference: AltitudeReference?,
                        check: () throws -> Void) throws -> (id: String, frames: Int, warnings: Int) {
        let streams = try channels.map { try ChannelRows($0, session: session, work: work) }
        let exportID = UUID().uuidString.lowercased()
        var count = 0
        var warnings = 0
        for firstIndex in stride(from: 0, to: frames, by: 128) {
            try check()
            try archivePool {
                for index in firstIndex..<min(firstIndex + 128, frames) {
                    let frame = try streams.map {
                        try $0.read(id: id, sequence: index + 1, start: start, duration: duration)
                    }
                    guard let first = frame.first, frame.allSatisfy({
                        $0.measured == first.measured && $0.received == first.received && $0.status == first.status
                    }) else { throw ArchiveFailure.inconsistentData }
                    if index == 0, let reference {
                        guard first.measured == reference.elapsed,
                              let meters = first.values.split(separator: " ").first,
                              Double(meters) == reference.meters else { throw ArchiveFailure.inconsistentData }
                    }
                    if first.status != "ok" { warnings += 1 }
                    if first.measured < 0 || first.received < 0 { continue }
                    count += 1
                    for (stream, row) in zip(streams, frame) {
                        try stream.append(row, id: exportID, sequence: count)
                    }
                }
            }
        }
        for stream in streams { try stream.finish() }
        return (exportID, count, warnings)
    }
}
