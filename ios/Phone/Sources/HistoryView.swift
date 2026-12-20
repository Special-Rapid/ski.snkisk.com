#if os(iOS)
import SwiftUI
import UIKit

struct HistoryView: View {
    @StateObject private var model: HistoryModel
    @State private var selected: ShareRequest?
    @State private var sharing = false
    @State private var editing: SavedSession?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme

    init(store: SessionStore, didRemove: @escaping @MainActor (URL) -> Void) {
        _model = StateObject(wrappedValue: HistoryModel(store: store, didRemove: didRemove))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    if let sessions = model.sessions {
                        if sessions.isEmpty && model.error == nil {
                            Text("記録はまだありません。").accessibilityIdentifier("emptyHistory")
                        }
                        ForEach(sessions) { session in
                            SavedSessionRow(session: session, busy: model.busy,
                                            preparing: model.preparing?.session.id == session.id,
                                            request: { selected = ShareRequest(session: session, acceleration: false) },
                                            cancel: model.cancel, note: model.notes[session.id],
                                            editNote: { if model.beginEditing() { editing = session } },
                                            requestAcceleration: {
                                                selected = ShareRequest(session: session, acceleration: true)
                                            }, preparingAcceleration: model.preparing?.acceleration == true,
                                            inspect: { Task { await model.inspect(session) } },
                                            inspecting: model.inspecting == session.id)
                            Divider()
                        }
                    } else {
                        ProgressView("読み込み中")
                    }
                }.padding(.horizontal, 22).padding(.vertical, 14)
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if let error = model.error {
                    VStack(alignment: .leading) {
                        Text(error).foregroundStyle(PhonePalette(scheme).warning)
                        Button("再読み込み") { Task { await model.reload() } }.frame(minHeight: 44)
                    }
                    .padding(.horizontal, 22).padding(.top, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(PhonePalette(scheme).background)
                } else if let notice = model.notice {
                    Text(notice).font(.subheadline.weight(.semibold))
                        .foregroundStyle(PhonePalette(scheme).teal)
                        .padding().frame(maxWidth: .infinity)
                        .background(PhonePalette(scheme).background)
                        .accessibilityIdentifier("removalNotice")
                }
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
        .alert(selected?.acceleration == true ? "加速度だけのZIPを作成しますか？" : "記録のZIPを作成しますか？",
               isPresented: Binding(get: { selected != nil }, set: { if !$0 { selected = nil } }),
               presenting: selected) { entry in
            Button("ZIPを作成") {
                if phase == .active { model.export(entry.session, acceleration: entry.acceleration) }
            }
            Button("キャンセル", role: .cancel) {}
        } message: { entry in
            if entry.acceleration {
                Text("重力を含む3軸の加速度と経過時間を共有します。通常の4種類、日時、メモは含みません。共有先を確認してください。")
            } else {
                Text("通常の動きのデータと経過時間を共有します。追加の加速度、日時、端末の起動時刻、メモは含みません。共有先を確認してください。")
            }
        }
        .onChange(of: model.share?.id) { value in
            guard value != nil else { return }
            if phase == .active { sharing = true } else { model.closeShare() }
        }
        .sheet(item: Binding(get: { model.removal }, set: { if $0 == nil { model.cancelRemoval() } })) { plan in
            ScrollView {
                RemovalDetails(plan: plan, removing: model.removing, cancel: model.cancelRemoval) {
                    if phase == .active { Task { await model.confirmRemoval(plan) } }
                }
            }
            .background(PhonePalette(scheme).background.ignoresSafeArea())
            .interactiveDismissDisabled(model.removing)
            .presentationDragIndicator(.visible)
        }
        .sheet(item: $editing, onDismiss: model.endEditing) { session in
            if let note = model.notes[session.id] {
                NoteEditor(session: session, note: note, model: model)
            }
        }
        .sheet(isPresented: $sharing, onDismiss: model.closeShare) {
            if let file = model.share {
                ActivitySheet(url: file.id) { sharing = false }
            }
        }
        .onChange(of: phase) {
            if $0 != .active {
                model.cancel()
                model.cancelRemoval()
            }
        }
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
