import AppKit
import Foundation
import SwiftUI

private final class TestSource: MotionSource, @unchecked Sendable {
    let available: Bool
    private let lock = NSLock()
    private var receivers = [@Sendable (MotionFrame?) -> Void]()
    private var requested = [Int]()
    var starts: [Int] { lock.withLock { requested } }
    init(available: Bool = true) { self.available = available }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        lock.withLock {
            receivers.append(receive)
            requested.append(hz)
        }
    }
    func stop() {}
    func send(_ index: Int) {
        let deliver = lock.withLock { receivers[index] }
        let t = MotionTime.now()
        deliver(MotionFrame(uptime: t.uptime, receivedUptime: t.uptime, receivedUTC: t.utc,
                            attitude: [0, 0, 0, 1], rotationRate: [1, 0, 0], gravity: [0, 0, -1],
                            userAcceleration: [0, 0, 0]))
    }
}

@main
@MainActor
struct PhoneTests {
    static func waitFor(_ condition: @MainActor () -> Bool) async throws {
        for _ in 0..<800 {
            if condition() { return }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        preconditionFailure("Timed out waiting for a phone model transition")
    }

    static func render(_ view: some View, _ name: String, width: CGFloat = 390,
                       dark: Bool = false, size: DynamicTypeSize = .large) throws {
        guard CommandLine.arguments.count == 2 else { return }
        let panel = view
            .environment(\.colorScheme, dark ? .dark : .light)
            .environment(\.locale, Locale(identifier: "ja_JP"))
            .environment(\.dynamicTypeSize, size)
            .frame(width: width)
            .fixedSize(horizontal: false, vertical: true)
        let renderer = ImageRenderer(content: panel)
        guard let image = renderer.cgImage, let png = NSBitmapImageRep(cgImage: image)
            .representation(using: .png, properties: [:]) else { preconditionFailure("Missing render") }
        try png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent(name + ".png"))
    }

    static func main() async throws {
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let store = SessionStore(records: root.appendingPathComponent("records", isDirectory: true),
                                 temporary: root.appendingPathComponent("exports", isDirectory: true))
        try manager.createDirectory(at: store.temporary, withIntermediateDirectories: true)
        defer { try? manager.removeItem(at: root) }
        let missing = PhoneModel(store: store) { TestSource(available: false) }
        missing.setActive(true)
        missing.start()
        precondition(missing.phase == .idle && !missing.available)
        try render(RecorderPanel(model: missing) {}, "unavailable", width: 320, dark: true)
        let source = TestSource()
        let phone = PhoneModel(store: store) { source }
        phone.start()
        precondition(phone.phase == .idle && phone.rate == 50)
        phone.setActive(true)
        try render(RecorderPanel(model: phone) {}, "ready")
        try render(RecorderPanel(model: phone) {}, "large-text", width: 320, size: .accessibility3)
        phone.start()
        phone.setActive(false)
        phone.setActive(true)
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .interrupted && source.starts.isEmpty)
        phone.start()
        phone.stop()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .error && source.starts.isEmpty)
        phone.select(100)
        phone.select(77)
        phone.start()
        phone.start()
        phone.select(25)
        try await waitFor { source.starts == [100] }
        for _ in 0..<3 { source.send(0) }
        try await waitFor { phone.progress?.accepted == 3 }
        precondition(phone.phase == .recording && phone.rate == 100)
        try render(RecorderPanel(model: phone) {}, "recording", dark: true)
        phone.stop()
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .stopped && phone.result?.frames == 3)
        precondition(phone.result?.finalized == true)
        try render(RecorderPanel(model: phone) {}, "saved")
        phone.setActive(true)
        phone.select(25)
        phone.start()
        try await waitFor { source.starts == [100, 25] }
        source.send(0)
        source.send(1)
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        phone.setActive(true)
        precondition(phone.result?.reason == .interrupted && phone.result?.frames == 1)
        precondition(phone.result?.finalized == true && phone.phase == .idle)
        try render(RecorderPanel(model: phone) {}, "interrupted", width: 320)

        let incomplete = store.records.appendingPathComponent("ski-session-unfinished", isDirectory: true)
        try manager.createDirectory(at: incomplete, withIntermediateDirectories: false)
        let history = HistoryModel(store: store)
        await history.reload()
        guard let logs = history.sessions, logs.count == 5,
              let clean = logs.first(where: { $0.reason == .stopped }),
              let partial = logs.first(where: { $0.reason == .interrupted && $0.canShare }),
              let unfinished = logs.first(where: { $0.reason == nil }) else {
            preconditionFailure("Missing session state")
        }
        precondition(clean.rate == 100 && clean.frames == 3 && partial.rate == 25)
        precondition(logs.filter(\.canShare).count == 2)
        try render(VStack(alignment: .leading) {
            ForEach(logs) { session in
                SavedSessionRow(session: session, busy: false, preparing: false, request: {}, cancel: {})
                Divider()
            }
        }.padding().background(Color.white), "history")
        history.export(unfinished)
        precondition(history.preparing == nil && history.share == nil)
        history.export(clean)
        history.cancel()
        history.export(partial)
        try await waitFor { history.share != nil || history.error != nil }
        guard let file = history.share?.id else { preconditionFailure("Missing ZIP") }
        precondition(manager.fileExists(atPath: file.path))
        history.closeShare()
        precondition(!manager.fileExists(atPath: file.path))
        try await waitFor { (try? manager.contentsOfDirectory(atPath: store.temporary.path).isEmpty) == true }
        let channel = clean.id.appendingPathComponent("gravity.csv")
        let original = try Data(contentsOf: channel)
        try Data("invalid\n".utf8).write(to: channel)
        history.export(clean)
        try await waitFor { history.error != nil }
        precondition(history.share == nil && manager.fileExists(atPath: channel.path))
        try original.write(to: channel)
        history.export(clean)
        try await waitFor { history.share != nil || history.error != nil }
        precondition(history.share != nil && history.error == nil)
        history.closeShare()
        let remaining = try manager.contentsOfDirectory(atPath: store.temporary.path)
        precondition(remaining.isEmpty && manager.fileExists(atPath: channel.path))
        print("Verified phone availability, foreground loss, stop races, rates, late callbacks, history and ZIP lifetime.")
    }
}
