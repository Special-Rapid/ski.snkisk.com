import Foundation

/// Rebuild the exported rows from a closed, private travel log. The caller holds
/// the recording exclusively until the temporary ZIP has left the share sheet.
enum TravelProjection {
    private static let columns = [
        "session_id", "sequence", "estimated_elapsed_ns", "received_elapsed_ns", "timing",
        "speed_mps", "speed_accuracy_mps", "speed_valid", "course_deg", "course_accuracy_deg",
        "course_valid", "horizontal_accuracy_m", "simulated", "accessory"
    ]

    private static func csv(_ row: TravelSample, id: String) -> String {
        let values = [id, String(row.sequence), row.estimatedNs.map(String.init) ?? "",
                      String(row.receivedNs), row.timing.rawValue,
                      String(row.speed), String(row.speedAccuracy), String(row.speedValid),
                      String(row.course), String(row.courseAccuracy), String(row.courseValid),
                      String(row.horizontalAccuracy), row.simulated?.description ?? "unknown",
                      row.accessory?.description ?? "unknown"]
        return values.joined(separator: ",") + "\n"
    }

    static func convert(session: URL, work: URL, summary: TravelSummary, id: String,
                        startUTC: Double, duration: Int64, check: () throws -> Void) throws {
        let input = try FileHandle(forReadingFrom: session.appendingPathComponent("travel.jsonl"))
        defer { try? input.close() }
        let destination = work.appendingPathComponent("travel.csv")
        try Data().write(to: destination, options: .withoutOverwriting)
        let output = try FileHandle(forWritingTo: destination)
        defer { try? output.close() }
        let decoder = JSONDecoder()
        var pending = Data((columns.joined(separator: ",") + "\n").utf8)
        var timeline = TravelTimeline()
        var receipt: Int64 = 0
        var rows = 0, held = 0, speeds = 0, courses = 0
        var buffer = Data()
        while let chunk = try input.read(upToCount: 65536), !chunk.isEmpty {
            try check()
            buffer.append(chunk)
            try archivePool {
                while let newline = buffer.firstIndex(of: 10) {
                    let bytes = buffer[..<newline]
                    guard bytes.count <= 2048, rows < summary.rows else { throw ArchiveFailure.inconsistentData }
                    let row = try decoder.decode(TravelSample.self, from: bytes)
                    buffer.removeSubrange(...newline)
                    // The private header rounds the start date to milliseconds.
                    guard (receipt...duration).contains(row.receivedNs),
                          row.measuredUTC >= startUTC - 0.001,
                          abs(row.receivedUTC - startUTC - Double(row.receivedNs) / 1e9) <= 0.251,
                          row == timeline.sample(session: summary.sessionID, sequence: rows + 1,
                                                 measured: row.measuredUTC, received: row.receivedUTC,
                                                 offset: row.receivedNs, speed: row.speed,
                                                 speedAccuracy: row.speedAccuracy, course: row.course,
                                                 courseAccuracy: row.courseAccuracy,
                                                 horizontalAccuracy: row.horizontalAccuracy,
                                                 simulated: row.simulated, accessory: row.accessory) else {
                        throw ArchiveFailure.inconsistentData
                    }
                    receipt = row.receivedNs
                    rows += 1
                    if row.estimatedNs == nil { held += 1 }
                    if row.speedValid { speeds += 1 }
                    if row.courseValid { courses += 1 }
                    pending.append(contentsOf: csv(row, id: id).utf8)
                }
            }
            guard buffer.count <= 2048 else { throw ArchiveFailure.inconsistentData }
            if pending.count >= 65536 {
                try output.write(contentsOf: pending)
                pending.removeAll(keepingCapacity: true)
            }
        }
        guard buffer.isEmpty, rows == summary.rows, held == summary.held,
              speeds == summary.speeds, courses == summary.courses else {
            throw ArchiveFailure.inconsistentData
        }
        if !pending.isEmpty { try output.write(contentsOf: pending) }
        try output.synchronize()
    }
}
