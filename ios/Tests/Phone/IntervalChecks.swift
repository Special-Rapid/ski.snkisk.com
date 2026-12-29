import SkiMotionArchive
import Foundation
import SwiftUI
import ZIPFoundation

extension PhoneTests {
    static func checkIntervals(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("intervals-tests", isDirectory: true),
                                 temporary: parent.temporary)
        try store.prepare()
        let origin = Date(timeIntervalSince1970: 1_800_000_000)
        let writer = try SessionWriter(parent: store.records, uptime: 10, utc: origin, requestedHz: 50,
                                       attitudeDirection: .unknown)
        try writer.record(MotionFrame(uptime: 10.1, receivedUptime: 10.11, receivedUTC: origin.addingTimeInterval(0.11),
                                      attitude: [0, 0, 0, 1], rotationRate: [1, 0, 0], gravity: [0, 0, -1],
                                      userAcceleration: [0, 0, 0]))
        let notes = SessionNotes.shared
        do {
            _ = try await notes.intervals(for: SavedSession(directory: writer.directory), in: store)
            preconditionFailure("Incomplete session admitted")
        } catch SessionNotes.Failure.unavailable {}
        let tap: Int64 = 432_109_876
        precondition(SessionMarkers.append(in: writer.directory, id: writer.id, expected: MarkerProgress(), offset: tap))
        try writer.finish(.stopped, uptime: 11, utc: origin.addingTimeInterval(1))
        let session = SavedSession(directory: writer.directory)
        precondition(session.canReport && session.durationNs == 1_000_000_000 && session.markers == [tap])
        for t: Int64 in [0, 1, tap, 1_000_000_000, 7_200_000_000_000] {
            precondition(ReportedInterval.parse(ReportedInterval.seconds(t)) == t)
        }
        precondition(ReportedInterval.parse(" 0,000000001 ") == 1)
        for bad in ["", "0.0000000001", "-0", "+1", "１２", "1 2", ".", "1.", ".5", "2.0.1", "1e2",
                    "NaN", "9223372036.854775808"] {
            precondition(ReportedInterval.parse(bad) == nil)
        }
        let empty = try await notes.intervals(for: session, in: store)
        let path = session.id.appendingPathComponent(IntervalLog.filename)
        func label(_ a: Int64, _ b: Int64, memo: String = "local only") -> ReportedInterval {
            ReportedInterval(startNs: a, endNs: b, kind: .skiing, confidence: .medium, memo: memo)
        }
        let end = session.durationNs
        for invalid in [label(-1, 1), label(1, 1), label(2, 1), label(0, end + 1),
                        label(0, end, memo: String(repeating: "a", count: 257))] {
            precondition((try? empty.changing(id: nil, to: invalid, at: origin)) == nil)
        }
        precondition((try? empty.changing(id: 1, to: label(0, tap), at: origin)) == nil)
        var full = empty
        for _ in 0..<IntervalLog.limit { full = try full.changing(id: nil, to: label(0, tap), at: origin) }
        precondition((try? full.changing(id: 1, to: nil, at: origin)) == nil)
        let first = try await notes.saveInterval(label(0, tap), id: nil, for: session, in: store, expected: empty)
        let preview = try await notes.previewRemoval(session, in: store)
        precondition(preview.includesIntervals && preview.contents.contains("区間"))
        let changed = try await notes.saveInterval(label(1, tap), id: 1, for: session, in: store, expected: first)
        do {
            _ = try await notes.saveInterval(nil, id: 1, for: session, in: store, expected: first)
            preconditionFailure("Stale update")
        } catch SessionNotes.Failure.changed {}
        let both = try await notes.saveInterval(label(0, end), id: nil, for: session, in: store, expected: changed)
        let active = try both.entries()
        precondition(active.count == 2 && active[1]?.revision == 2 && active[3]?.action == .create)
        let removed = try await notes.saveInterval(nil, id: 1, for: session, in: store, expected: both)
        precondition((try? removed.changing(id: 1, to: label(0, 1), at: origin)) == nil)
        let final = try await notes.saveInterval(label(end - 1, end), id: nil, for: session, in: store, expected: removed)
        let reload = try await notes.intervals(for: session, in: store)
        let remaining = try reload.entries()
        precondition(reload == final && reload.history.count == 5 && remaining[5]?.value == label(end - 1, end))
        precondition(remaining[1] == nil && reload.history[0].value?.memo == "local only")
        let controller = HistoryModel(store: store)
        precondition(controller.beginEditing() && !controller.beginEditing())
        let loaded = try await controller.loadIntervals(session)
        precondition(loaded == final)
        do {
            _ = try await notes.previewRemoval(session, in: store)
            preconditionFailure("Interval editor allowed removal")
        } catch SessionNotes.Failure.unavailable {}
        var draft = IntervalDraft(value: remaining[5]?.value, duration: end)
        precondition(draft.report(end) == remaining[5]?.value)
        draft.start = ReportedInterval.seconds(session.markers![0])
        draft.end = draft.start
        precondition(draft.issue(end) != nil)
        try renderNativeFields(IntervalFields(draft: .constant(draft), duration: end, markers: session.markers),
                               "interval-invalid", width: 320, dark: true)
        draft.end = "1.000000001"
        precondition(draft.issue(end) != nil)
        draft.end = ReportedInterval.seconds(end)
        precondition(IntervalKind.allCases.map { $0.rawValue } == [
            "stopped", "walking", "preparation", "skiing", "long_turns", "medium_turns", "short_turns",
            "lift", "transit", "handling", "unknown"
        ])
        draft.kind = .mediumTurns
        precondition(draft.kind.label == "中回り")
        precondition(draft.report(end)?.kind == .mediumTurns)
        draft.memo = " 中回りの区間 "
        precondition(draft.report(end)?.startNs == tap && draft.report(end)?.memo == "中回りの区間")
        let viaUI = try await controller.saveInterval(draft.report(end), id: 5, for: session, expected: loaded)
        try renderNativeFields(IntervalFields(draft: .constant(draft), duration: end, markers: session.markers),
                               "interval-fields", width: 320)
        try render(IntervalCard(change: viaUI.history.last!, showHistory: true)
            .padding().background(Color.white), "interval-change", width: 320, size: .accessibility3)
        controller.endEditing()
        precondition(!controller.busy)
        let staleRemoval = await notes.remove(preview, in: store)
        precondition(staleRemoval == .unchanged)
        let bytes = try Data(contentsOf: path)
        // Select one revision, then simulate a competing edit before or during export.
        let work = store.temporary.appendingPathComponent("reported-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: work, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: work) }
        do {
            _ = try SessionArchive.writeReported(session: session.id, in: work, confirmed: loaded)
            preconditionFailure("Stale confirmation accepted")
        } catch ArchiveFailure.inconsistentData {}
        let replacement = try JSONEncoder().encode(loaded)
        var didChange = false
        do {
            _ = try SessionArchive.writeReported(session: session.id, in: work, confirmed: viaUI) {
                let folders = (try? FileManager.default.contentsOfDirectory(at: work, includingPropertiesForKeys: nil)) ?? []
                if !didChange && folders.contains(where: {
                    FileManager.default.fileExists(atPath: $0.appendingPathComponent("session.zip").path)
                }) {
                    didChange = (try? replacement.write(to: path, options: .atomic)) != nil
                }
                return false
            }
            preconditionFailure("Changed selection accepted")
        } catch ArchiveFailure.inconsistentData {}
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: work.path)
        precondition(didChange && leftovers.isEmpty)
        try bytes.write(to: path, options: .atomic)
        try await checkIntervalShare(store, original: session, log: viaUI, replacement: replacement,
                                     bytes: bytes, work: work)
        let changedID = Data(String(decoding: bytes, as: UTF8.self).replacingOccurrences(of: writer.id, with: "other").utf8)
        var shorter = try JSONSerialization.jsonObject(with: bytes) as! [String: Any]
        shorter["revision"] = 1
        let mismatched = try JSONSerialization.data(withJSONObject: shorter)
        for invalid in [Data("{".utf8), changedID, mismatched, Data(repeating: 65, count: 1_048_577)] {
            try invalid.write(to: path)
            do {
                _ = try await notes.saveInterval(label(1, 2), id: nil, for: session, in: store, expected: empty)
                preconditionFailure("Unreadable log overwritten")
            } catch {}
            let unchanged = try Data(contentsOf: path)
            precondition(unchanged == invalid && SavedSession(directory: session.id).canShare)
        }
        try bytes.write(to: path, options: .atomic)
        let ready = try await notes.previewRemoval(session, in: store)
        let outcome = await notes.remove(ready, in: store)
        precondition(outcome == .removed && !FileManager.default.fileExists(atPath: path.path))
        do {
            _ = try await notes.saveInterval(label(0, tap), id: nil, for: session, in: store, expected: empty)
            preconditionFailure("Removed session recreated")
        } catch {}
        print("Verified exact interval times, history replay, conflicts, overlap, deletion and invalid logs.")
    }

    private static func checkIntervalShare(_ store: SessionStore, original: SavedSession, log: IntervalLog,
                                           replacement: Data, bytes: Data, work: URL) async throws {
        let model = HistoryModel(store: store)
        let file = original.id.appendingPathComponent(IntervalLog.filename)
        let fm = FileManager.default
        func folders() throws -> Set<String> {
            Set(try fm.contentsOfDirectory(atPath: store.temporary.path).filter { $0.hasPrefix("ski-share-") })
        }
        let before = try folders()
        await model.reload()
        model.reviewReports(original)
        precondition(!model.busy && !original.hasIntervalFile)
        let row = model.sessions!.first!
        try await addSkiFields(row, in: store)
        precondition(row.hasIntervalFile && row.canReport && row.id == original.id)
        func preview() async throws -> IntervalSharePlan {
            model.reviewReports(row)
            precondition(model.preparing?.checkingReports == true)
            try await waitFor { model.preparing == nil }
            guard let plan = model.reviewed else { preconditionFailure("Missing interval preview") }
            let current = try log.currentReports()
            precondition(plan.intervals == current && plan.log == log && current.count == 2)
            let after = try folders()
            precondition(before == after && model.share == nil && model.busy)
            precondition(SessionUse(store) == nil && !model.beginEditing())
            await model.inspect(row)
            precondition(model.removal == nil)
            model.export(row)
            precondition(model.preparing == nil)
            return plan
        }

        model.reviewReports(row)
        model.cancel()
        try await waitFor { SessionUse(store) != nil }
        precondition(!model.busy && model.share == nil)
        let first = try await preview()
        let screen = IntervalShareView(plan: first, confirm: {}, cancel: {}).padding()
        try render(screen.background(Color.white), "report-preview", width: 320)
        try render(screen.background(Color.black), "report-large", width: 320, dark: true, size: .accessibility3)
        model.cancel()
        precondition(!model.busy && SessionUse(store) != nil)
        precondition((try? store.export(row, plan: first)) == nil)
        let stale = try await preview()
        model.shareReports(first.id)
        precondition(model.reviewed?.id == stale.id && model.share == nil)
        try replacement.write(to: file, options: .atomic)
        model.shareReports(stale.id)
        try await waitFor { model.preparing == nil }
        precondition(model.error != nil && !model.busy && model.share == nil && SessionUse(store) != nil)
        try bytes.write(to: file, options: .atomic)

        let choice = try await preview()
        model.shareReports(choice.id)
        model.shareReports(choice.id)
        try await waitFor { model.preparing == nil }
        guard let shared = model.share else { preconditionFailure("Missing confirmed ZIP") }
        precondition(SessionUse(store) == nil && shared.session == row.id && model.reviewed == nil)
        let copy = work.appendingPathComponent("copy.zip")
        try fm.copyItem(at: shared.id, to: copy)
        model.closeShare()
        precondition(!model.busy && !fm.fileExists(atPath: shared.id.path) && SessionUse(store) != nil)
        try checkNoConditions(copy)
        let report = try Archive(url: copy, accessMode: .read)
        precondition(report["reported-intervals.json"] != nil && report.map(\.path).count == 8)
        let normal = try store.export(row)
        let standard = try Archive(url: normal.id, accessMode: .read)
        precondition(standard["reported-intervals.json"] == nil && standard.map(\.path).count == 7)
        normal.discard()
        let after = try folders()
        let unchanged = try Data(contentsOf: file)
        precondition(unchanged == bytes && before == after && fm.fileExists(atPath: copy.path))
        print("Verified confirmation, cancellation, stale selections, ordinary sharing and independent copies.")
    }
}
