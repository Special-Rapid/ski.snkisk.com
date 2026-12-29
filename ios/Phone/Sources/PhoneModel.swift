import SkiMotionArchive
import Combine
import Foundation

@MainActor
final class PhoneModel: ObservableObject {
    enum Phase { case idle, preparing, recording, finishing }
    typealias SourceBuilder = @Sendable () -> any MotionSource

    let store: SessionStore
    let available: Bool
    let supportedSensors: Set<RawSensor>
    let simulated: Bool
    private let makeSource: SourceBuilder
    private let storage: RecordingStorage
    private let monitor: DeviceMonitor?
    private let recordingApp: RecordingApp
    private var request: UUID?
    private var capture: MotionCapture?
    private var pendingEnd: SessionEnd?
    private let altitudeInput: (any AltitudePermissionSource)?
    private let permissionTimeoutNs: UInt64
    private var accessID: UUID?
    private var accessTimeout: Task<Void, Never>?
    enum AccessKind { case altitude, travel }
    private let travelInput: (any TravelPermissionSource)?
    @Published private(set) var travelAccess: TravelAccess = .unavailable
    @Published private(set) var selectedTravel = false
    @Published private(set) var travelTimedOut = false
    @Published private(set) var checking: AccessKind?
    var checkingAccess: Bool { checking != nil }
    @Published private(set) var accessTimedOut = false
    @Published private(set) var selectedAltitude = false
    @Published private(set) var altitudeAccess: AltitudeAccess = .unavailable
    private var foreground = false
    private var trial: MotionTrial?
    @Published private(set) var testing = false
    @Published private(set) var trialProgress = TrialProgress()
    @Published private(set) var trialResult: TrialResult?

    private let setIdleTimerDisabled: @MainActor (Bool) -> Void
    private var holdingDisplay = false

    @Published private(set) var selectedSensors = Set<RawSensor>()
    @Published private(set) var keepDisplayOn = false
    @Published private(set) var phase = Phase.idle {
        didSet {
            let hold = foreground && phase == .recording && keepDisplayOn
            if hold != holdingDisplay {
                holdingDisplay = hold
                setIdleTimerDisabled(hold)
            }
            if phase == .idle || phase == .finishing {
                monitor?.stop()
                keepDisplayOn = false
                selectedSensors = []
                selectedAltitude = false
                selectedTravel = false
            }
        }
    }
    @Published private(set) var progress: CaptureProgress?
    @Published private(set) var result: CaptureResult?
    @Published private(set) var startFailure: CaptureError?
    @Published private(set) var rate = 50
    @Published private(set) var placement = Placement()

    init(store: SessionStore, simulated: Bool = false, storage: RecordingStorage = .device,
         recordingApp: RecordingApp = .current, altitudeInput: (any AltitudePermissionSource)? = nil,
         travelInput: (any TravelPermissionSource)? = nil,
         permissionTimeoutNs: UInt64 = 15_000_000_000, monitor: DeviceMonitor? = nil,
         setIdleTimerDisabled: @escaping @MainActor (Bool) -> Void = { _ in },
         makeSource: @escaping SourceBuilder) {
        self.permissionTimeoutNs = permissionTimeoutNs
        self.altitudeInput = altitudeInput
        self.travelInput = travelInput
        self.setIdleTimerDisabled = setIdleTimerDisabled
        self.recordingApp = recordingApp
        self.storage = storage
        self.monitor = monitor
        self.store = store
        self.makeSource = makeSource
        self.simulated = simulated
        let source = makeSource()
        available = source.available
        supportedSensors = Set(RawSensor.allCases.filter { (source as? SensorSource)?.supports($0) == true })
    }

    @Published private var plannedSpace = RecordingEstimate.Space.checking
    private var spaceRequest: UUID?

    var estimate: RecordingEstimate {
        RecordingEstimate(hz: rate, sensors: selectedSensors, altimeter: selectedAltitude,
                          travel: selectedTravel, space: plannedSpace)
    }

    func refreshSpace() async {
        guard available, phase == .idle else { return }
        let id = UUID()
        spaceRequest = id
        plannedSpace = .checking
        let free = await Task.detached(priority: .utility) { [storage, records = store.records] in
            // A first launch has no session directory yet. Stay on the same volume.
            var directory = records
            while !FileManager.default.fileExists(atPath: directory.path) {
                let parent = directory.deletingLastPathComponent()
                if parent.path == directory.path || parent.path.isEmpty { return Int64?.none }
                directory = parent
            }
            return storage.available(directory)
        }.value
        guard !Task.isCancelled, spaceRequest == id, phase == .idle else { return }
        if let free, free >= 0 { plannedSpace = .available(free / RecordingEstimate.mib) }
        else { plannedSpace = .unknown }
    }

    @Published var preset: PresetEditor?

    var currentSettings: MotionPreset { MotionPreset(hz: rate, sensors: selectedSensors) }

    func editPreset() {
        guard canRequest, preset == nil else { return }
        preset = PresetEditor(selection: currentSettings, supported: supportedSensors)
    }

    func applyPreset(_ editor: PresetEditor, selection: MotionPreset) {
        guard preset === editor, canRequest, editor.current == currentSettings, editor.applicable == selection,
              selection.valid, Set(selection.sensors).isSubset(of: supportedSensors) else { return }
        preset = nil
        rate = selection.hz
        selectedSensors = Set(selection.sensors)
    }

    func select(_ hz: Int) {
        guard !testing, phase == .idle, [25, 50, 100].contains(hz) else { return }
        preset = nil
        rate = hz
    }

    func place(_ selection: Placement) {
        guard !testing, phase == .idle else { return }
        placement = selection
    }

    func choose(_ sensor: RawSensor, enabled: Bool) {
        guard !testing, foreground, available, supportedSensors.contains(sensor), phase == .idle else { return }
        preset = nil
        if enabled { selectedSensors.insert(sensor) }
        else { selectedSensors.remove(sensor) }
    }

    func chooseDisplay(_ enabled: Bool) {
        guard !testing, foreground, available, phase == .idle else { return }
        keepDisplayOn = enabled
    }

    func chooseAltitude(_ enabled: Bool) {
        guard !testing, !checkingAccess, phase == .idle, foreground, available else { return }
        refreshAccess()
        selectedAltitude = enabled && altitudeAccess == .authorized
    }

    func chooseTravel(_ enabled: Bool) {
        guard !testing, !checkingAccess, phase == .idle, foreground, available else { return }
        refreshAccess()
        selectedTravel = enabled && travelAccess == .authorized
    }

    private func refreshAccess() {
        altitudeAccess = altitudeInput?.altitudeAccess ?? .unavailable
        if altitudeAccess != .authorized { selectedAltitude = false }
        travelAccess = travelInput?.travelAccess ?? .unavailable
        if travelAccess != .authorized { selectedTravel = false }
    }

    func requestAccess() {
        guard canRequest, let altitudeInput else { return }
        refreshAccess()
        guard altitudeAccess == .undecided else { return }
        let id = beginAccess(.altitude)
        altitudeInput.requestAltitudeAccess { [weak self] in
            Task { @MainActor in self?.finishAccess(id) }
        }
    }

    func requestTravel() {
        guard canRequest, let travelInput else { return }
        refreshAccess()
        guard travelAccess == .undecided else { return }
        let id = beginAccess(.travel)
        travelInput.requestTravelAccess { [weak self] in self?.finishAccess(id) }
    }

    private var canRequest: Bool { !testing && !checkingAccess && phase == .idle && foreground && available }

    private func beginAccess(_ kind: AccessKind) -> UUID {
        let id = UUID()
        preset = nil
        accessID = id
        checking = kind
        if kind == .travel { travelTimedOut = false }
        else { accessTimedOut = false }
        accessTimeout = Task { [weak self, permissionTimeoutNs] in
            do { try await Task.sleep(nanoseconds: permissionTimeoutNs) }
            catch { return }
            self?.finishAccess(id)
        }
        return id
    }

    private func finishAccess(_ id: UUID) {
        guard id == accessID, let kind = checking else { return }
        accessID = nil
        accessTimeout?.cancel()
        accessTimeout = nil
        switch kind {
        case .altitude: altitudeInput?.stopAltitude()
        case .travel: travelInput?.cancelTravelAccess()
        }
        refreshAccess()
        switch kind {
        case .altitude: accessTimedOut = altitudeAccess == .undecided
        case .travel: travelTimedOut = travelAccess == .undecided
        }
        checking = nil
    }

    func cancelAccess() {
        if let accessID { finishAccess(accessID) }
        accessTimedOut = false
        travelTimedOut = false
    }

    func setActive(_ active: Bool) {
        if !active { preset = nil }
        foreground = active
        if active {
            refreshAccess()
            let resolved = checking == .travel ? travelAccess != .undecided : altitudeAccess != .undecided
            if let accessID, resolved { finishAccess(accessID) }
        } else {
            selectedAltitude = false
            selectedTravel = false
            trial?.stop(.interrupted)
            end(.interrupted)
            keepDisplayOn = false
            selectedSensors = []
        }
    }

    func startTrial() {
        guard !testing, !checkingAccess, foreground, available, phase == .idle else { return }
        trialResult = nil
        trialProgress = TrialProgress()
        preset = nil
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

    func didRemove(_ directory: URL) {
        if result?.directory.standardizedFileURL.path == directory.standardizedFileURL.path { result = nil }
    }

    func start() {
        guard !testing, !checkingAccess, foreground, available, phase == .idle else { return }
        trialResult = nil
        result = nil
        progress = nil
        preset = nil
        guard let use = SessionUse(store) else {
            // A cancelled export can still be cleaning up. Never queue a recording.
            startFailure = .storeInUse
            phase = .idle
            return
        }
        let altimeter = selectedAltitude ? altitudeInput : nil
        let travel = selectedTravel ? travelInput?.makeTravelSource() : nil
        let id = UUID()
        request = id
        pendingEnd = nil
        startFailure = nil
        phase = .preparing

        Task { [weak self, store, rate, makeSource, storage, placement, recordingApp, selectedSensors] in
            do {
                let prepared = try await Task.detached(priority: .userInitiated) { [weak self] in
                    try store.prepare()
                    return try MotionCapture(parent: store.records, requestedHz: rate,
                                             source: makeSource(), deferStart: true,
                                             sensors: selectedSensors, altimeter: altimeter,
                                             travelSource: travel, storage: storage,
                                             placement: placement, app: recordingApp) { [weak self] result in
                        Task { @MainActor in
                            use.end()
                            self?.complete(result, for: id)
                        }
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
                    self.monitor?.start()
                    prepared.begin()
                }
                while self.request == id {
                    if self.phase == .recording, let reading = self.monitor?.poll() {
                        prepared.observe(reading)
                    }
                    let snapshot = prepared.progress
                    self.progress = snapshot
                    if !snapshot.accepting { self.phase = .finishing }
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
            } catch {
                use.end()
                guard let self, self.request == id else { return }
                self.startFailure = error as? CaptureError ?? .preparation
                self.request = nil
                self.phase = .idle
            }
        }
    }

    func addMarker() {
        guard foreground, phase == .recording, let capture else { return }
        capture.mark()
        progress = capture.progress
    }

    func stop() { end(.stopped) }

    private func end(_ reason: SessionEnd) {
        guard phase == .preparing || phase == .recording else { return }
        if let capture, let reading = monitor?.poll(final: true) {
            capture.observe(reading, final: true)
        }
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
    @Published private(set) var recovered: SharedLog?
    @Published private(set) var reviewed: IntervalSharePlan?
    @Published private(set) var error: String?
    private let store: SessionStore
    private var request: UUID?
    private var job: Task<SharedLog, Error>?
    private var exportCompletion: Task<Void, Never>?
    @Published private var editing: SessionUse?
    private var checking: UUID?
    @Published private(set) var removal: RemovalPlan?
    @Published private(set) var inspecting: URL?
    @Published private(set) var removing = false
    @Published private(set) var notice: String?
    private let didRemove: @MainActor (URL) -> Void

    var busy: Bool {
        preparing != nil || share != nil || recovered != nil || reviewed != nil || editing != nil
            || inspecting != nil || removal != nil || removing
    }

    init(store: SessionStore, didRemove: @escaping @MainActor (URL) -> Void = { _ in }) {
        self.store = store
        self.didRemove = didRemove
    }

    func reload() async {
        let id = UUID()
        loading = id
        error = nil
        do {
            let (rows, current, cleaned) = try await SessionNotes.shared.list(store)
            guard loading == id else { return }
            notes = current
            sessions = rows
            if !cleaned { error = "削除を完了できない記録があります。履歴を開き直すと再試行します。" }
        } catch {
            guard loading == id else { return }
            notes = [:]
            sessions = []
            self.error = "記録を読み込めませんでした。"
        }
    }

    func beginEditing() -> Bool {
        guard !busy, let use = SessionUse(store) else { return false }
        editing = use
        notice = nil
        return true
    }

    func endEditing() {
        editing?.end()
        editing = nil
    }

    func inspect(_ session: SavedSession) async {
        guard !busy, sessions?.contains(where: { $0.id == session.id }) == true else { return }
        let ticket = UUID()
        checking = ticket
        inspecting = session.id
        notice = nil
        error = nil
        let plan = try? await SessionNotes.shared.previewRemoval(session, in: store)
        guard checking == ticket else { return }
        checking = nil
        inspecting = nil
        if let plan { removal = plan }
        else { error = "記録を確認できません。ほかの操作が終わってから履歴を開き直してください。" }
    }

    func cancelRemoval() {
        guard !removing else { return }
        checking = nil
        inspecting = nil
        removal = nil
    }

    func confirmRemoval(_ plan: RemovalPlan) async {
        guard !removing, removal?.id == plan.id, let confirmed = removal else { return }
        removing = true
        loading = nil
        let outcome = await SessionNotes.shared.remove(confirmed, in: store)
        if outcome != .unchanged { didRemove(confirmed.session.id) }
        await reload()
        removal = nil
        removing = false
        if outcome == .unchanged {
            error = "削除できませんでした。記録と使用状況を確認してください。"
        } else if error == nil {
            notice = "この端末から記録を1件削除しました。"
        }
    }

    func loadIntervals(_ session: SavedSession) async throws -> IntervalLog {
        guard editing != nil else { throw SessionNotes.Failure.unavailable }
        return try await SessionNotes.shared.intervals(for: session, in: store)
    }

    func saveInterval(_ value: ReportedInterval?, id: Int?, for session: SavedSession,
                      expected: IntervalLog) async throws -> IntervalLog {
        guard editing != nil else { throw SessionNotes.Failure.unavailable }
        return try await SessionNotes.shared.saveInterval(value, id: id, for: session, in: store, expected: expected)
    }

    func saveNote(_ draft: NoteText, for session: SavedSession, expected: SessionNote) async throws {
        let saved = try await SessionNotes.shared.save(draft, for: session, in: store, expected: expected)
        loading = nil
        notes[session.id] = saved
    }

    func export(_ session: SavedSession, sensor: ShareSensor? = nil) {
        guard !busy, session.canShare(sensor) else { return }
        prepare(session, sensor: sensor, recovering: false)
    }

    func exportTravel(_ session: SavedSession) {
        guard !busy, session.canShareTravel else { return }
        prepare(session, sensor: nil, recovering: false, travelOnly: true)
    }

    func reviewReports(_ session: SavedSession) {
        guard !busy, session.canReport, session.hasIntervalFile,
              sessions?.contains(where: { $0.id == session.id && $0.hasIntervalFile }) == true else { return }
        error = nil
        notice = nil
        guard let use = SessionUse(store, exclusive: true) else {
            error = "ほかの操作が終わってから、もう一度お試しください。"
            return
        }
        let ticket = UUID()
        request = ticket
        preparing = ShareRequest(session: session, sensor: nil, checkingReports: true)
        Task { [weak self, store] in
            do {
                let log = try await SessionNotes.shared.intervals(for: session, in: store)
                guard let self, self.request == ticket else { return }
                let plan = try IntervalSharePlan(session, log: log, use: use)
                self.reviewed = plan
                self.preparing = nil
                self.request = nil
            } catch {
                guard let self, self.request == ticket else { return }
                self.preparing = nil
                self.request = nil
                self.error = error is IntervalShareIssue
                    ? "共有できる区間がありません。「区間を編集」で追加してください。"
                    : "区間を確認できません。記録履歴を開き直してください。"
            }
        }
    }

    func shareReports(_ id: UUID) {
        guard let plan = reviewed, plan.id == id else { return }
        reviewed = nil
        prepare(plan.session, sensor: nil, recovering: false, plan: plan)
    }

    func recover(_ session: SavedSession) {
        guard !busy, session.canRecover,
              sessions?.contains(where: { $0.id == session.id && $0.canRecover }) == true else { return }
        prepare(session, sensor: nil, recovering: true)
    }

    func shareRecovery(_ id: URL) {
        guard let file = recovered, file.id == id, file.recovery != nil else { return }
        recovered = nil
        share = file
    }

    private func prepare(_ session: SavedSession, sensor: ShareSensor?, recovering: Bool,
                         plan: IntervalSharePlan? = nil, travelOnly: Bool = false) {
        notice = nil
        let id = UUID()
        request = id
        error = nil
        preparing = ShareRequest(session: session, sensor: sensor, travelOnly: travelOnly)
        // Cancellation frees the UI immediately. A previous worker can still acquire
        // the store or return a file whose exclusive use ends only when discarded.
        let previous = exportCompletion
        let worker = Task.detached(priority: .userInitiated) { [store] in
            await previous?.value
            do {
                return try store.export(session, sensor: sensor, recovering: recovering,
                                        plan: plan, travelOnly: travelOnly)
            } catch {
                plan?.use.end()
                throw error
            }
        }
        job = worker
        exportCompletion = Task { [weak self] in
            let result = await worker.result
            guard let self, self.request == id else {
                if case .success(let file) = result { file.discard() }
                return
            }
            self.exportCompletion = nil
            self.preparing = nil
            self.job = nil
            self.request = nil
            switch result {
            case .success(let file):
                if recovering { self.recovered = file }
                else { self.share = file }
            case .failure where travelOnly:
                self.error = "速度と進行方向のZIPを作成できませんでした。元の記録は残っています。"
            case .failure where plan != nil:
                self.error = "区間付きZIPを作成できませんでした。区間の内容と空き容量を確認してください。"
            case .failure(RecoveryIssue.busy):
                self.error = "ほかの操作が終わってから、もう一度お試しください。"
            case .failure(RecoveryIssue.unavailable):
                self.error = "4種類の動きがそろった範囲を確認できません。元の記録は端末に残っています。"
            case .failure:
                self.error = recovering
                    ? "回収用ZIPを作成できませんでした。元の記録は残っています。空き容量を確認してください。"
                    : "ZIPを作成できませんでした。元の記録は端末に残っています。"
            }
        }
    }

    func cancel() {
        reviewed?.use.end()
        reviewed = nil
        recovered?.discard()
        recovered = nil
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
