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
                if let dir = c?.dir {
                    Button { NSWorkspace.shared.open(URL(fileURLWithPath: dir, isDirectory: true)) } label: {
                        Label("Open Folder", systemImage: "folder")
                    }
                    .buttonStyle(.borderless).font(.callout).help("Open covers/ in Finder")
                }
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
                      Hovering { hover in
                        tile(selected: item.path == c?.chosen, label: item.name) {
                            ZStack {
                                Rectangle().fill(.black.opacity(0.85))
                                FitImage(path: item.path, maxPixel: 320).id("\(item.path)\(item.mtime)")   // whole cover, 3:4 too
                            }
                        } action: { Task { await store.setCover(path: item.path) } }
                        .overlay(alignment: .topLeading) { CoverTileButtons(path: item.path, visible: hover) { preview = item } }
                        .contextMenu {
                            Button("Look at It Full Size") { preview = item }
                            Button("Open in Preview") { NSWorkspace.shared.open(URL(fileURLWithPath: item.path)) }
                            Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.path)]) }
                        }
                      }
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
                // full resolution, its own shape (16:9 or 3:4), as large as the screen allows
                FitImage(path: item.path, maxPixel: 2400)
                    .frame(maxWidth: 900, maxHeight: 640)
                    .clipShape(.rect(cornerRadius: 10))
                HStack {
                    Text(item.name).foregroundStyle(.secondary)
                    Button("Open in Preview") { NSWorkspace.shared.open(URL(fileURLWithPath: item.path)) }.buttonStyle(.borderless)
                    Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.path)]) }
                        .buttonStyle(.borderless)
                    Spacer()
                    Button("Close") { preview = nil }.keyboardShortcut(.cancelAction)
                    Button("Use This Cover") { Task { await store.setCover(path: item.path); preview = nil } }.buttonStyle(.borderedProminent)
                }
            }
            .padding(20)
            .frame(minWidth: 640)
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

/// Gives its content whether the pointer is over it (without taking any clicks).
struct Hovering<Content: View>: View {
    @ViewBuilder let content: (Bool) -> Content
    @State private var hover = false
    var body: some View { content(hover).onHover { hover = $0 } }
}

/// Magnify and Finder buttons in the corner of a cover tile, shown while the pointer is over the tile.
struct CoverTileButtons: View {
    let path: String
    let visible: Bool
    let preview: () -> Void
    var body: some View {
        HStack(spacing: 4) {
            Button(action: preview) { Image(systemName: "arrow.up.left.and.arrow.down.right") }.help("Look at it full size")
            Button { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) } label: {
                Image(systemName: "folder")
            }
            .help("Show in Finder")
        }
        .buttonStyle(.plain).font(.caption.weight(.semibold)).foregroundStyle(.white)
        .padding(.horizontal, 6).padding(.vertical, 4)
        .background(.black.opacity(0.6), in: Capsule())
        .padding(6)
        .frame(width: 128, alignment: .trailing)
        .opacity(visible ? 1 : 0)
        .allowsHitTesting(visible)
        .animation(.easeOut(duration: 0.12), value: visible)
    }
}

/// An image file shown whole (aspect fit), decoded off the main thread at up to maxPixel.
struct FitImage: View {
    let path: String
    var maxPixel = 1200
    @State private var image: CGImage?
    var body: some View {
        Group {
            if let image { Image(decorative: image, scale: 1).resizable().aspectRatio(contentMode: .fit) }
            else { Rectangle().fill(.quaternary) }
        }
        .task(id: path) { image = await ImageStore.shared.image(path, maxPixel: maxPixel) }
    }
}
