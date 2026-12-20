#if os(iOS)
import SwiftUI
import UIKit

struct HistoryView: View {
    @StateObject private var model: HistoryModel
    @State private var selected: SavedSession?
    @State private var sharing = false
    @State private var editing: SavedSession?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme

    init(store: SessionStore) {
        _model = StateObject(wrappedValue: HistoryModel(store: store))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    if let error = model.error {
                        Text(error).foregroundStyle(PhonePalette(scheme).warning)
                        Button("再読み込み") { Task { await model.reload() } }.frame(minHeight: 44)
                    }
                    if let sessions = model.sessions {
                        if sessions.isEmpty && model.error == nil {
                            Text("記録はまだありません。").accessibilityIdentifier("emptyHistory")
                        }
                        ForEach(sessions) { session in
                            SavedSessionRow(session: session, busy: model.preparing != nil,
                                            preparing: model.preparing == session.id,
                                            request: { selected = session }, cancel: model.cancel,
                                            note: model.notes[session.id], editNote: { editing = session })
                            Divider()
                        }
                    } else {
                        ProgressView("読み込み中")
                    }
                }.padding(.horizontal, 22).padding(.vertical, 14)
            }
            .background(PhonePalette(scheme).background)
            .navigationTitle("記録履歴")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("閉じる") { dismiss() }.accessibilityIdentifier("closeHistory")
                }
            }
        }
        .tint(PhonePalette(scheme).teal)
        .task { await model.reload() }
        .alert("記録のZIPを作成しますか？",
               isPresented: Binding(get: { selected != nil }, set: { if !$0 { selected = nil } }),
               presenting: selected) { entry in
            Button("ZIPを作成") { if phase == .active { model.export(entry) } }
            Button("キャンセル", role: .cancel) {}
        } message: { _ in
            Text("動きのデータと経過時間が含まれます。日時と端末の起動時刻は含みません。共有先を確認してください。")
        }
        .onChange(of: model.share?.id) { value in
            guard value != nil else { return }
            if phase == .active { sharing = true } else { model.closeShare() }
        }
        .sheet(item: $editing) { session in
            if let note = model.notes[session.id] {
                NoteEditor(session: session, note: note, model: model)
            }
        }
        .sheet(isPresented: $sharing, onDismiss: model.closeShare) {
            if let file = model.share {
                ActivitySheet(url: file.id) { sharing = false }
            }
        }
        .onChange(of: phase) { if $0 != .active { model.cancel() } }
        .onDisappear {
            model.cancel()
            if !sharing { model.closeShare() }
        }
    }
}

private struct ActivitySheet: UIViewControllerRepresentable {
    let url: URL
    let finished: @MainActor @Sendable () -> Void

    func makeUIViewController(context: Context) -> UIActivityViewController {
        let controller = UIActivityViewController(activityItems: [url], applicationActivities: nil)
        controller.completionWithItemsHandler = { [finished] _, _, _, _ in
            Task { @MainActor in finished() }
        }
        return controller
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}
#endif
