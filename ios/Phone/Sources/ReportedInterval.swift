import Foundation
import SkiMotionArchive

extension SavedSession {
    var canReport: Bool { reason?.normal == true && frames > 0 && (1...10_800_000_000_000).contains(durationNs) }
}

extension SessionNotes {
    func intervals(for session: SavedSession, in store: SessionStore) throws -> IntervalLog {
        let id = String(session.id.lastPathComponent.dropFirst("ski-session-".count))
        guard session.canReport, UUID(uuidString: id)?.uuidString.lowercased() == id,
              session.id.deletingLastPathComponent().standardizedFileURL.path == store.records.standardizedFileURL.path,
              let folder = try attributes(session.id), folder.isSymbolicLink == false, folder.isDirectory == true
        else { throw Failure.unavailable }
        let current = SavedSession(directory: session.id)
        guard current.canReport, current.reason == session.reason, current.date == session.date,
              current.durationNs == session.durationNs, current.frames == session.frames,
              current.markers == session.markers else { throw Failure.changed }
        let url = session.id.appendingPathComponent(IntervalLog.filename)
        guard try attributes(url) != nil else {
            return IntervalLog(sessionID: id, durationNs: session.durationNs)
        }
        let log = try IntervalLog.read(in: session.id)
        guard log.durationNs == session.durationNs else { throw Failure.unavailable }
        return log
    }

    func saveInterval(_ value: ReportedInterval?, id: Int?, for session: SavedSession, in store: SessionStore,
                      expected: IntervalLog) throws -> IntervalLog {
        guard try intervals(for: session, in: store) == expected else { throw Failure.changed }
        let next = try expected.changing(id: id, to: value, at: Date())
        let bytes = try JSONEncoder().encode(next)
        guard bytes.count <= IntervalLog.maxBytes else { throw Failure.unavailable }
        try Task.checkCancellation()
        try bytes.write(to: session.id.appendingPathComponent(IntervalLog.filename), options: .atomic)
        let saved = try intervals(for: session, in: store)
        guard saved == next else { throw Failure.changed }
        return saved
    }
}
