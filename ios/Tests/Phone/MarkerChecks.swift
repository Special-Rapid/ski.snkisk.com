import Foundation
import SwiftUI

extension PhoneTests {
    static func checkMarkers(_ parent: SessionStore) async throws {
        let store = SessionStore(records: parent.records.appendingPathComponent("marker-fixture", isDirectory: true),
                                 temporary: parent.temporary)
        try store.prepare()
        let source = TestSource()
        let phone = PhoneModel(store: store, storage: RecordingStorage { _ in 4096 * 1024 * 1024 }) { source }
        phone.addMarker()
        phone.setActive(true)
        phone.start()
        try await waitFor { source.starts.count == 1 && phone.phase == .recording }
        phone.addMarker()
        precondition(phone.progress?.markers == MarkerProgress())
        source.send(0)
        phone.addMarker()
        try await waitFor { phone.progress?.markers.count == 1 }
        let first = phone.progress!.markers.latestNs!
        try await waitFor { phone.progress?.canMark == true }
        try render(RecorderPanel(model: phone) {}, "marker-live", width: 320, dark: true)
        source.send(0)
        phone.addMarker()
        phone.stop()
        phone.addMarker()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.markers.count == 2 && phone.result?.frames == 2)
        let record = try store.history()[0]
        let last = phone.result!.markers.latestNs!
        precondition(last - first >= 300_000_000 && record.markers == [first, last] && record.canShare)
        precondition(markerTime(7_199_999_999_999) == "01:59:59.999")
        precondition(markerTime(999_999) == "00:00:00.000")
        precondition(markerTime(3_661_012_345_678) == "01:01:01.012")
        let many = (0..<128).map { Int64($0) * 50_000_000_000 }
        try render(MarkerList(times: many, expanded: true, page: 15).padding().background(Color.white),
                   "marker-history", width: 320)
        try render(MarkerControl(progress: MarkerProgress(count: 4, latestNs: 3_661_012_345_678, failed: true),
                                 ready: true, mark: {}).padding().background(Color.white),
                   "marker-large", width: 320, size: .accessibility3)
        let removal = SessionRemoval(store: store)
        let before = try removal.preview(record, note: nil)
        precondition(before.includesMarkers && before.contents.contains("時刻の目印"))
        let file = record.id.appendingPathComponent(SessionMarkers.filename)
        try FileManager.default.removeItem(at: file)
        let old = try store.history()[0]
        precondition(old.markers == [] && old.canShare)
        try Data("{".utf8).write(to: file)
        let unreadable = try store.history()[0]
        precondition(unreadable.markers == nil && unreadable.canShare)
        precondition(removal.remove(before, note: nil) == .unchanged)
        let after = try removal.preview(unreadable, note: nil)
        precondition(removal.remove(after, note: nil) == .removed)
        precondition(!FileManager.default.fileExists(atPath: file.path))
        print("Verified marker admission, tap times, terminal state, legacy history, stale removal and cleanup.")
    }
}
