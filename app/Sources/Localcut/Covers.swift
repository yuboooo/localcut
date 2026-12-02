import SwiftUI
import AppKit

/// Choose the cover people see before they press play: any image in the project's covers/ folder (usually made by
/// your agent — new ones appear here by themselves), the current frame, or none. The chosen cover is embedded in
/// the exported video and copied next to it; optionally the film also opens on it (for apps that thumbnail the
/// first frame).
struct CoverPicker: View {
    @EnvironmentObject var store: Store
    @State private var poll: Timer?
    @State private var preview: CoverItem?

    var body: some View {
        let c = store.covers
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Cover").font(.headline)
                Spacer()
                Button("Ask \(store.agentName) for Covers") {
                    store.askClaudeAboutStyle("Make 3 cover options for this film in \(c?.dir ?? "covers/") — "
                        + "PNG at the canvas size, the title big and readable at thumbnail size, built from the best frames. "
                        + "Don't choose one for me; I'll pick it in the app.")
                }
                .buttonStyle(.borderless).font(.callout)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 10) {
                    tile(selected: (c?.chosen ?? "").isEmpty, label: "None") {
                        ZStack { Rectangle().fill(.quaternary); Image(systemName: "nosign").foregroundStyle(.secondary) }
                    } action: { Task { await store.setCover(path: "") } }
                    tile(selected: false, label: "Current frame") {
                        ZStack { Rectangle().fill(.quaternary); Image(systemName: "camera.viewfinder").font(.title3).foregroundStyle(.secondary) }
                    } action: { Task { await store.coverFromCurrentFrame() } }
                    ForEach(c?.covers ?? []) { item in
                        tile(selected: item.path == c?.chosen, label: item.name) {
                            Thumb(path: item.path).id("\(item.path)\(item.mtime)")
                        } action: { Task { await store.setCover(path: item.path) } }
                        .contextMenu {
                            Button("Preview") { preview = item }
                            Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.path)]) }
                        }
                        .onTapGesture(count: 2) { preview = item }
                    }
                }
                .padding(.vertical, 2)
            }
            Toggle("Also open the film on it (0.5 s) — for chat apps that show the first frame", isOn: Binding(
                get: { store.covers?.intro ?? false }, set: { v in Task { await store.setCover(intro: v) } }))
                .font(.callout)
            Text("Embedded in the exported video (Finder, Quick Look, AirDrop show it) and saved next to it for uploads.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .task { await store.loadCovers() }
        .onAppear {   // the agent may be making covers right now
            poll = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { _ in Task { @MainActor in await store.loadCovers() } }
        }
        .onDisappear { poll?.invalidate() }
        .sheet(item: $preview) { item in
            VStack(spacing: 12) {
                Thumb(path: item.path).aspectRatio(16 / 9, contentMode: .fit).frame(width: 720).clipShape(.rect(cornerRadius: 10))
                HStack {
                    Text(item.name).foregroundStyle(.secondary)
                    Spacer()
                    Button("Close") { preview = nil }
                    Button("Use This Cover") { Task { await store.setCover(path: item.path); preview = nil } }.buttonStyle(.borderedProminent)
                }
            }
            .padding(20)
        }
    }

    func tile<Content: View>(selected: Bool, label: String, @ViewBuilder content: () -> Content, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 4) {
                content()
                    .frame(width: 128, height: 72)
                    .clipShape(.rect(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(selected ? Color.accentColor : Color.primary.opacity(0.12),
                                                                           lineWidth: selected ? 3 : 1))
                Text(label).font(.caption).lineLimit(1).truncationMode(.middle).frame(width: 128)
                    .foregroundStyle(selected ? .primary : .secondary)
            }
        }
        .buttonStyle(.plain)
        .help(label)
    }
}
