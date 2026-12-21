import SkiMotionArchive
import SwiftUI

struct IntervalCard: View {
    let change: IntervalLog.Change
    let showHistory: Bool

    private var verb: String {
        switch change.action {
        case .create: return "追加"
        case .update: return "変更"
        case .delete: return "削除"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if showHistory {
                Text("変更 \(change.revision)　区間 \(change.intervalID) を\(verb)")
                    .font(.headline)
                Text(Date(timeIntervalSince1970: Double(change.atMs) / 1000)
                    .formatted(date: .abbreviated, time: .standard)).font(.footnote)
            }
            if let value = change.value {
                Text("区間 \(change.intervalID)　\(value.kind.label)").font(.headline)
                    .accessibilityIdentifier("interval-\(change.intervalID)")
                Text("\(ReportedInterval.seconds(value.startNs)) 秒 〜 \(ReportedInterval.seconds(value.endNs)) 秒")
                    .monospacedDigit()
                Text("確信度　\(value.confidence.label)").font(.subheadline)
                if !value.memo.isEmpty { Text(verbatim: value.memo).font(.subheadline) }
            }
        }.fixedSize(horizontal: false, vertical: true)
    }
}

struct IntervalPanel: View {
    let session: SavedSession
    let model: HistoryModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme
    @State private var log: IntervalLog?
    @State private var current = [IntervalLog.Change]()
    @State private var showHistory = false
    @State private var editing = false
    @State private var target: IntervalLog.Change?
    @State private var draft = IntervalDraft(value: nil, duration: 0)
    @State private var saving = false
    @State private var failed = false
    @State private var conflict = false
    @State private var discard = false
    @State private var delete = false

    private var colors: PhonePalette { PhonePalette(scheme) }
    private var dirty: Bool {
        editing && draft != IntervalDraft(value: target?.value, duration: session.durationNs)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                if editing {
                    IntervalFields(draft: $draft, duration: session.durationNs, markers: session.markers)
                        .padding(22)
                } else if let log {
                    list(log)
                } else if failed {
                    Text("区間の記録を読み取れません。履歴を開き直してください。")
                        .foregroundStyle(colors.warning).padding(22)
                } else {
                    ProgressView("区間を読み込み中").padding()
                }
            }
            .id(editing)
            .scrollDismissesKeyboard(.interactively)
            .disabled(saving)
            .background(colors.background)
            .navigationTitle(editing ? (target == nil ? "区間を追加" : "区間を変更") : "区間の記録")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(editing ? "戻る" : "閉じる") {
                        if !editing { dismiss() }
                        else if dirty { discard = true }
                        else { editing = false }
                    }.accessibilityIdentifier("closeIntervals").disabled(saving)
                }
                if editing {
                    ToolbarItem(placement: .confirmationAction) {
                        Button(saving ? "保存中" : "保存") {
                            if let value = draft.report(session.durationNs) { commit(value) }
                        }
                        .disabled(saving || draft.issue(session.durationNs) != nil ||
                                  draft.report(session.durationNs) == target?.value)
                        .accessibilityIdentifier("saveInterval")
                    }
                }
            }
        }
        .tint(colors.teal)
        .interactiveDismissDisabled(saving || dirty)
        .task {
            guard log == nil else { return }
            do { try display(await model.loadIntervals(session)) }
            catch { failed = true }
        }
        .alert("区間の変更を破棄しますか？", isPresented: $discard) {
            Button("変更を破棄", role: .destructive) { editing = false }
            Button("編集に戻る", role: .cancel) {}
        }
        .alert("区間 \(target?.intervalID ?? 0) を削除しますか？", isPresented: $delete) {
            Button("区間を削除", role: .destructive) { commit(nil) }
            Button("キャンセル", role: .cancel) {}
        } message: {
            Text("区間と備考は変更履歴に残ります。記録本体とほかの区間はそのままです。")
        }
        .alert("保存を確認できませんでした", isPresented: $conflict) {
            Button("閉じる", role: .cancel) {}
        } message: {
            Text("ほかの画面で変更されたか、書き込めない状態です。履歴を開き直して内容を確認してください。")
        }
    }

    private func list(_ log: IntervalLog) -> some View {
        let full = log.history.count >= IntervalLog.limit
        return LazyVStack(alignment: .leading, spacing: 14) {
            Text("自分で付けた区間です。ターンの正解には使いません。区間と備考はZIPに含みません。")
                .font(.subheadline)
            if full {
                Text("変更が上限の \(IntervalLog.limit) 件に達しました。閲覧のみできます。")
                    .foregroundStyle(colors.warning)
            } else if !showHistory {
                Button {
                    edit(nil)
                } label: {
                    Label("区間を追加", systemImage: "plus")
                        .font(.headline).frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.borderedProminent)
                .accessibilityIdentifier("addInterval")
            }
            if !log.history.isEmpty {
                Picker("表示内容", selection: $showHistory) {
                    Text("現在 \(current.count) 件").tag(false)
                    Text("変更履歴 \(log.history.count) 件").tag(true)
                }.pickerStyle(.segmented)
            }
            if current.isEmpty && !showHistory {
                Text("現在の区間はありません。")
            }
            ForEach(showHistory ? Array(log.history.reversed()) : current) { item in
                IntervalCard(change: item, showHistory: showHistory)
                if !showHistory && !full {
                    HStack(spacing: 22) {
                        Button("変更") { edit(item) }.frame(minHeight: 44)
                            .accessibilityLabel("区間 \(item.intervalID) を変更")
                        Button("削除", role: .destructive) {
                            target = item
                            delete = true
                        }
                            .frame(minHeight: 44).accessibilityLabel("区間 \(item.intervalID) を削除")
                    }
                }
                Divider()
            }
        }
        .padding(22)
    }

    private func edit(_ change: IntervalLog.Change?) {
        target = change
        draft = IntervalDraft(value: change?.value, duration: session.durationNs)
        editing = true
    }

    private func display(_ data: IntervalLog) throws {
        current = try data.entries().values.sorted {
            ($0.value?.startNs ?? 0, $0.intervalID) < ($1.value?.startNs ?? 0, $1.intervalID)
        }
        log = data
    }

    private func commit(_ value: ReportedInterval?) {
        guard let log, !saving, value != nil || target != nil else { return }
        saving = true
        let id = target?.intervalID
        Task {
            defer { saving = false }
            do {
                try display(await model.saveInterval(value, id: id, for: session, expected: log))
                editing = false
            } catch {
                conflict = true
            }
        }
    }
}
