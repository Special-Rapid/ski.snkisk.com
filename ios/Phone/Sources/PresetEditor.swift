import SwiftUI

@MainActor
final class PresetEditor: ObservableObject, Identifiable {
    enum Action: String, Identifiable {
        case save, recall, erase
        var id: String { rawValue }
    }

    let current: MotionPreset
    let supported: Set<RawSensor>
    @Published private(set) var snapshot: PresetStore.Snapshot?
    @Published private(set) var busy = false
    @Published private(set) var message: String?
    @Published private(set) var problem: String?

    init(selection: MotionPreset, supported: Set<RawSensor>) {
        current = selection
        self.supported = supported
    }

    var stored: MotionPreset? {
        guard case .saved(let entry) = snapshot else { return nil }
        return entry.selection
    }

    var excluded: [RawSensor] {
        stored?.sensors.filter { !supported.contains($0) } ?? []
    }

    var applicable: MotionPreset? { stored?.available(on: supported) }

    func load(_ store: SessionStore) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        message = nil
        problem = nil
        do { snapshot = try await PresetStore.shared.read(store) }
        catch {
            snapshot = nil
            problem = "保存した設定を読み込めません。閉じて、記録画面で設定を選べます。"
        }
    }

    func perform(_ action: Action, phone: PhoneModel) async {
        guard !busy, phone.preset === self, current == phone.currentSettings,
              let before = snapshot, !Task.isCancelled else { return }
        busy = true
        message = nil
        problem = nil
        defer { busy = false }
        let store = PresetStore.shared
        do {
            switch action {
            case .save:
                snapshot = try await store.change(phone.store, expected: before, to: current)
                message = "今回の設定を保存しました。"
            case .erase:
                snapshot = try await store.change(phone.store, expected: before, to: nil)
                message = "保存した設定を消しました。今回の選択はそのままです。"
            case .recall:
                guard let value = applicable else { return }
                guard try await store.read(phone.store) == before else { throw PresetStore.Failure.changed }
                if !Task.isCancelled { phone.applyPreset(self, selection: value) }
            }
        } catch {
            snapshot = nil
            if case PresetStore.Failure.changed = error {
                problem = "保存した設定が変わりました。読み直して確認してください。"
            } else {
                problem = "操作を完了できませんでした。空き容量を確認して、保存した設定を読み直してください。"
            }
        }
    }
}

struct PresetContents: View {
    @ObservedObject var editor: PresetEditor
    let choose: (PresetEditor.Action) -> Void
    let reload: () -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 14) {
            Text("今回の設定").font(.headline)
            Text(editor.current.summary).accessibilityIdentifier("currentPreset")
            Divider()
            Text("保存した設定").font(.headline)
            if let stored = editor.stored {
                Text(stored.summary).accessibilityIdentifier("savedPreset")
                if !editor.excluded.isEmpty {
                    Text("この端末で使えない測定　" + editor.excluded.map(\.title).joined(separator: "、"))
                        .foregroundStyle(colors.warning)
                }
                if let selected = editor.applicable, selected != editor.current {
                    Button { choose(.recall) } label: {
                        Text("保存した設定を使う").font(.headline)
                            .frame(maxWidth: .infinity, minHeight: 48)
                            .background(colors.teal, in: RoundedRectangle(cornerRadius: 10))
                            .foregroundStyle(colors.onAccent)
                    }
                    .buttonStyle(.plain).accessibilityIdentifier("recallPreset")
                }
            } else if case .invalid = editor.snapshot {
                Text("保存した設定を読み込めません。今回の設定で置き換えるか、保存した設定を消せます。")
                    .foregroundStyle(colors.warning)
            } else if editor.snapshot == .empty {
                Text("まだ保存していません。")
            }
            if let snapshot = editor.snapshot {
                if editor.current != editor.stored {
                    Button(snapshot == .empty ? "今回の設定を保存" : "今回の設定で置き換える") { choose(.save) }
                        .buttonStyle(.plain).foregroundStyle(colors.teal)
                        .frame(minHeight: 44).accessibilityIdentifier("savePreset")
                }
                if snapshot != .empty {
                    Button("保存した設定を消す", role: .destructive) { choose(.erase) }
                        .buttonStyle(.plain).foregroundStyle(colors.warning)
                        .frame(minHeight: 44).accessibilityIdentifier("deletePreset")
                }
            }
            if editor.busy { ProgressView("設定を確認中") }
            if let problem = editor.problem {
                Text(problem).foregroundStyle(colors.warning)
                Button("読み直す", action: reload).frame(minHeight: 44)
            }
            if let notice = editor.message { Text(notice).foregroundStyle(colors.teal) }
            Divider()
            Text("この端末に頻度と追加センサーを1組だけ保存します。記録を始める前に、使いたいときだけ呼び出してください。")
            Text("位置情報、相対高度と気圧、収納方法、画面の点灯は変わりません。")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .lineSpacing(3).foregroundStyle(colors.ink).disabled(editor.busy)
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct PresetSheet: View {
    @ObservedObject var editor: PresetEditor
    let model: PhoneModel
    @State private var pending: PresetEditor.Action?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let colors = PhonePalette(scheme)
        NavigationStack {
            ScrollView {
                PresetContents(editor: editor, choose: { pending = $0 },
                               reload: { Task { await editor.load(model.store) } })
                    .padding(22)
            }
            .background(colors.background)
            .navigationTitle("頻度と追加センサー")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("閉じる") { dismiss() }.disabled(editor.busy && editor.snapshot != nil).accessibilityIdentifier("closePreset")
                }
            }
        }
        .tint(colors.teal)
        .interactiveDismissDisabled(editor.busy && editor.snapshot != nil)
        .task { await editor.load(model.store) }
        .alert(item: $pending) { action in
            let run: () -> Void = { Task { await editor.perform(action, phone: model) } }
            let cancel = Alert.Button.cancel(Text("キャンセル"))
            switch action {
            case .save:
                return Alert(title: Text(editor.snapshot == .empty ? "設定を保存しますか？" : "保存した設定を置き換えますか？"),
                             message: Text(editor.current.summary),
                             primaryButton: .default(Text("保存する"), action: run), secondaryButton: cancel)
            case .erase:
                return Alert(title: Text("保存した設定を消しますか？"), message: Text("今回の選択と記録は残ります。"),
                             primaryButton: .destructive(Text("消す"), action: run), secondaryButton: cancel)
            case .recall:
                let extra = editor.excluded.isEmpty ? "" : "\nこの端末で使えない測定は除きます。"
                return Alert(title: Text("今回の記録に使いますか？"), message: Text((editor.applicable?.summary ?? "") + extra),
                             primaryButton: .default(Text("使う"), action: run), secondaryButton: cancel)
            }
        }
    }
}
