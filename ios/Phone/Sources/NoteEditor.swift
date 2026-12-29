import SwiftUI

struct NoteFields: View {
    @Binding var draft: NoteText
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colors = PhonePalette(scheme)
        VStack(alignment: .leading, spacing: 12) {
            Text("タイトル").font(.headline)
            TextField("例　午前の1本目", text: $draft.title)
                .accessibilityLabel("タイトル").accessibilityIdentifier("noteTitle")
                .padding(12).frame(minHeight: 48).background(Color.primary.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            Text("60文字まで。履歴に表示されます。").font(.footnote)
            Text("メモ").font(.headline).padding(.top, 10)
            TextField("試した条件や気づいたこと", text: $draft.memo, axis: .vertical)
                .accessibilityLabel("メモ").accessibilityIdentifier("noteMemo")
                .lineLimit(4...12).padding(12).frame(minHeight: 108, alignment: .topLeading)
                .background(Color.primary.opacity(0.06)).clipShape(RoundedRectangle(cornerRadius: 10))
            Text("1,500文字まで。絵文字などは複数文字として数えます。").font(.footnote)
            ConditionFields(conditions: $draft.fields)
            if let issue = draft.issue {
                Text(issue).font(.subheadline.weight(.semibold)).foregroundStyle(colors.warning)
            }
            Divider().padding(.vertical, 4)
            Label("タイトル、メモ、滑走条件はこの端末にだけ保存します。共有するZIPには含まれません。",
                  systemImage: "iphone").font(.subheadline)
        }
        .textFieldStyle(.plain)
        .foregroundStyle(colors.ink)
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct NoteEditor: View {
    let session: SavedSession
    let model: HistoryModel
    @State private var original: SessionNote
    @State private var draft: NoteText
    @State private var saving = false
    @State private var discard = false
    @State private var clear = false
    @State private var error: String?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme

    init(session: SavedSession, note: SessionNote, model: HistoryModel) {
        self.session = session
        self.model = model
        _original = State(initialValue: note)
        _draft = State(initialValue: note.text)
    }

    var body: some View {
        let colors = PhonePalette(scheme)
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    if let date = session.date {
                        Text(date.formatted(date: .abbreviated, time: .standard))
                            .font(.subheadline).foregroundStyle(colors.ink)
                    }
                    NoteFields(draft: $draft)
                    if original.text != NoteText() {
                        Button("メモと滑走条件をすべて消去", role: .destructive) { clear = true }
                            .frame(minHeight: 44).accessibilityIdentifier("clearNote")
                    }
                }
                .padding(22).disabled(saving)
            }
            .scrollDismissesKeyboard(.interactively)
            .background(colors.background)
            .navigationTitle("メモと滑走条件")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("閉じる") {
                        if draft == original.text { dismiss() } else { discard = true }
                    }.disabled(saving).accessibilityIdentifier("closeNote")
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "保存中" : "保存") {
                        if draft.trimmed == NoteText() { clear = true } else { save(draft) }
                    }
                    .disabled(saving || draft.issue != nil || draft.trimmed == original.text)
                    .accessibilityIdentifier("saveNote")
                }
            }
        }
        .tint(colors.teal)
        .interactiveDismissDisabled(saving || draft != original.text)
        .alert("変更を破棄しますか？", isPresented: $discard) {
            Button("変更を破棄", role: .destructive) { dismiss() }
            Button("編集を続ける", role: .cancel) {}
        }
        .alert("タイトル、メモ、滑走条件をすべて消去しますか？", isPresented: $clear) {
            Button("消去する", role: .destructive) { save(NoteText()) }
            Button("キャンセル", role: .cancel) {}
        } message: { Text("記録とセンサーのデータは残ります。") }
        .alert("メモを保存できませんでした",
               isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
            Button("閉じる") {}
        } message: { Text(error ?? "") }
    }

    private func save(_ text: NoteText) {
        guard !saving else { return }
        saving = true
        Task {
            defer { saving = false }
            do {
                try await model.saveNote(text, for: session, expected: original)
                dismiss()
            } catch SessionNotes.Failure.changed {
                self.error = "記録またはメモが変更されています。入力内容を控えてから履歴を開き直してください。"
            } catch {
                self.error = "入力内容はこの画面に残っています。空き容量を確認して、もう一度お試しください。"
            }
        }
    }
}
