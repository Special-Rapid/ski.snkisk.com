import Combine
import Foundation

@MainActor
final class PhoneModel: ObservableObject {
    enum Phase { case idle, preparing, recording, finishing }
    typealias SourceBuilder = @Sendable () -> any MotionSource

    let store: SessionStore
    let available: Bool
    let hasAccelerometer: Bool
    let simulated: Bool
    private let makeSource: SourceBuilder
    private let storage: RecordingStorage
    private let recordingApp: RecordingApp
    private var request: UUID?
    private var capture: MotionCapture?
    private var pendingEnd: SessionEnd?
    private var foreground = false
    private var trial: MotionTrial?
    @Published private(set) var testing = false
    @Published private(set) var trialProgress = TrialProgress()
    @Published private(set) var trialResult: TrialResult?

    private let setIdleTimerDisabled: @MainActor (Bool) -> Void
    private var holdingDisplay = false

    @Published private(set) var includeAcceleration = false
    @Published private(set) var keepDisplayOn = false
    @Published private(set) var phase = Phase.idle {
        didSet {
            let hold = foreground && phase == .recording && keepDisplayOn
            if hold != holdingDisplay {
                holdingDisplay = hold
                setIdleTimerDisabled(hold)
            }
            if phase == .idle || phase == .finishing {
                keepDisplayOn = false
                includeAcceleration = false
            }
        }
    }
    @Published private(set) var progress: CaptureProgress?
    @Published private(set) var result: CaptureResult?
    @Published private(set) var startFailure: CaptureError?
    @Published private(set) var rate = 50
    @Published private(set) var placement = Placement()

    init(store: SessionStore, simulated: Bool = false, storage: RecordingStorage = .device,
         recordingApp: RecordingApp = .current,
         setIdleTimerDisabled: @escaping @MainActor (Bool) -> Void = { _ in },
         makeSource: @escaping SourceBuilder) {
        self.setIdleTimerDisabled = setIdleTimerDisabled
        self.recordingApp = recordingApp
        self.storage = storage
        self.store = store
        self.makeSource = makeSource
        self.simulated = simulated
        let source = makeSource()
        available = source.available
        hasAccelerometer = (source as? AccelerationSource)?.accelerationAvailable == true
    }

    func select(_ hz: Int) {
        guard !testing, phase == .idle, [25, 50, 100].contains(hz) else { return }
        rate = hz
    }

    func place(_ selection: Placement) {
        guard !testing, phase == .idle else { return }
        placement = selection
    }

    func chooseAcceleration(_ enabled: Bool) {
        guard !testing, foreground, available, hasAccelerometer, phase == .idle else { return }
        includeAcceleration = enabled
    }

    func chooseDisplay(_ enabled: Bool) {
        guard !testing, foreground, available, phase == .idle else { return }
        keepDisplayOn = enabled
    }

    func setActive(_ active: Bool) {
        foreground = active
        if !active {
            trial?.stop(.interrupted)
            end(.interrupted)
            keepDisplayOn = false
            includeAcceleration = false
        }
    }

    func startTrial() {
        guard !testing, foreground, available, phase == .idle else { return }
        trialResult = nil
        trialProgress = TrialProgress()
        testing = true
        trial = MotionTrial(source: makeSource(), hz: rate) { [weak self] progress in
            self?.trialProgress = progress
        } completed: { [weak self] result in
            self?.trial = nil
            self?.trialResult = result
            self?.testing = false
        }
    }

    func stopTrial() { trial?.stop(.stopped) }

    func closeTrial() {
        stopTrial()
        trialResult = nil
    }

    func start() {
        guard !testing, foreground, available, phase == .idle else { return }
        trialResult = nil
        let id = UUID()
        request = id
        pendingEnd = nil
        result = nil
        progress = nil
        startFailure = nil
        phase = .preparing

        Task { [weak self, store, rate, makeSource, storage, placement, recordingApp, includeAcceleration] in
            do {
                let prepared = try await Task.detached(priority: .userInitiated) { [weak self] in
                    try store.prepare()
                    return try MotionCapture(parent: store.records, requestedHz: rate,
                                             source: makeSource(), deferStart: true,
                                             recordAcceleration: includeAcceleration, storage: storage,
                                             placement: placement, app: recordingApp) { [weak self] result in
                        Task { @MainActor in self?.complete(result, for: id) }
                    }
                }.value
                guard let self, self.request == id else {
                    prepared.interrupt()
                    return
                }
                self.capture = prepared
                if let pendingEnd = self.pendingEnd {
                    self.finish(prepared, reason: pendingEnd)
                } else {
                    self.phase = .recording
                    prepared.begin()
                }
                while self.request == id {
                    self.progress = prepared.progress
                    if !prepared.progress.accepting { self.phase = .finishing }
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
            } catch {
                guard let self, self.request == id else { return }
                self.startFailure = error as? CaptureError ?? .preparation
                self.request = nil
                self.phase = .idle
            }
        }
    }

    func stop() { end(.stopped) }

    private func end(_ reason: SessionEnd) {
        guard phase == .preparing || phase == .recording else { return }
        pendingEnd = reason
        phase = .finishing
        if let capture { finish(capture, reason: reason) }
    }

    private func finish(_ run: MotionCapture, reason: SessionEnd) {
        if reason == .interrupted { run.interrupt() } else { run.stop() }
    }

    private func complete(_ value: CaptureResult, for id: UUID) {
        guard request == id else { return }
        result = value
        capture = nil
        request = nil
        progress = nil
        phase = .idle
    }
}

@MainActor
final class HistoryModel: ObservableObject {
    @Published private(set) var sessions: [SavedSession]?
    @Published private(set) var notes = [URL: SessionNote]()
    private var loading: UUID?
    @Published private(set) var preparing: ShareRequest?
    @Published private(set) var share: SharedLog?
    @Published private(set) var error: String?
    private let store: SessionStore
    private var request: UUID?
    private var job: Task<SharedLog, Error>?

    init(store: SessionStore) { self.store = store }

    func reload() async {
        let id = UUID()
        loading = id
        error = nil
        do {
            let rows = try await Task.detached { [store] in try store.history() }.value
            let current = await SessionNotes.shared.load(rows, in: store)
            guard loading == id else { return }
            notes = current
            sessions = rows
        } catch {
            guard loading == id else { return }
            notes = [:]
            sessions = []
            self.error = "記録を読み込めませんでした。"
        }
    }

    func saveNote(_ draft: NoteText, for session: SavedSession, expected: SessionNote) async throws {
        let saved = try await SessionNotes.shared.save(draft, for: session, in: store, expected: expected)
        loading = nil
        notes[session.id] = saved
    }

    func export(_ session: SavedSession, acceleration: Bool = false) {
        guard session.canShare, !acceleration || session.canShareAcceleration,
              preparing == nil, share == nil else { return }
        let id = UUID()
        request = id
        error = nil
        preparing = ShareRequest(session: session, acceleration: acceleration)
        let worker = Task.detached(priority: .userInitiated) { [store] in
            try store.export(session, acceleration: acceleration)
        }
        job = worker
        Task { [weak self] in
            let result = await worker.result
            guard let self, self.request == id else {
                if case .success(let file) = result { file.discard() }
                return
            }
            self.preparing = nil
            self.job = nil
            self.request = nil
            switch result {
            case .success(let file): self.share = file
            case .failure:
                self.error = "ZIPを作成できませんでした。元の記録は端末に残っています。"
            }
        }
    }

    func cancel() {
        request = nil
        job?.cancel()
        job = nil
        preparing = nil
    }

    func closeShare() {
        share?.discard()
        share = nil
    }
}
