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
    private let input: FileHandle
    private let output: FileHandle
    private var buffer = Data()
    private var pending = Data("session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,status,values_native\n".utf8)
    private var columnCount = 0

    init(_ name: String, session: URL, work: URL) throws {
        channel = name
        input = try FileHandle(forReadingFrom: session.appendingPathComponent(name + ".csv"))
        let target = work.appendingPathComponent(name + ".csv")
        try Data().write(to: target, options: .withoutOverwriting)
        output = try FileHandle(forWritingTo: target)
        guard let header = try line() else { throw ArchiveFailure.incompleteSession }
        let names = header.split(separator: ",", omittingEmptySubsequences: false).map(String.init)
        guard names.starts(with: Self.columns), names.count <= 32 else {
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
    }

    func read(id: String, sequence: Int, start: Int64, duration: Int64) throws -> Row {
        guard let text = try line() else { throw ArchiveFailure.incompleteSession }
        let fields = text.split(separator: ",", omittingEmptySubsequences: false)
        guard fields.count == columnCount, fields[0] == id, fields[1] == channel,
              Int(fields[2]) == sequence,
              let native = Int64(fields[3]), native >= 0,
              let measured = Int64(fields[4]), measured == native - start, measured <= duration,
              let received = Int64(fields[5]), received <= duration,
              !fields[8].isEmpty,
              fields[8].split(separator: "|", omittingEmptySubsequences: false).allSatisfy(Self.flags.contains)
        else { throw ArchiveFailure.inconsistentData }
        let values = fields[9].split(separator: " ")
        guard values.count == (channel == "attitude" ? 4 : 3) else {
            throw ArchiveFailure.inconsistentData
        }
        let numbers = try values.map { field -> String in
            guard let value = Double(field), value.isFinite, abs(value) <= 1e12 else {
                throw ArchiveFailure.inconsistentData
            }
            return String(value)
        }
        return Row(measured: measured, received: received, status: fields[8],
                   values: numbers.joined(separator: " "))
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
        try output.write(contentsOf: pending)
        try output.close()
        try input.close()
    }
}

enum RelativeRows {
    static func convert(session: URL, work: URL, id: String, start: Int64, duration: Int64,
                        frames: Int, check: () throws -> Void) throws -> (id: String, frames: Int) {
        let streams = try SessionArchive.channels.map { try ChannelRows($0, session: session, work: work) }
        let exportID = UUID().uuidString.lowercased()
        var count = 0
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
                    if first.measured < 0 || first.received < 0 { continue }
                    count += 1
                    for (stream, row) in zip(streams, frame) {
                        try stream.append(row, id: exportID, sequence: count)
                    }
                }
            }
        }
        for stream in streams { try stream.finish() }
        return (exportID, count)
    }
}
