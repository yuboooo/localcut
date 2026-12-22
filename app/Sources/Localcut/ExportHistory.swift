import SwiftUI
import AVFoundation

struct ExportHistory: View {
    @EnvironmentObject private var store: Store
    @State private var showAll = false

    var body: some View {
        if store.historyUnavailable {
            HStack {
                Text("Couldn’t load export history.")
                Button("Retry") { Task { await store.refreshRenders() } }
            }
        } else if let latest = store.delivered.first {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("Latest export").font(.headline)
                    Spacer()
                    Button("All versions (\(store.delivered.count))") { showAll = true }
                        .buttonStyle(.link)
                        .popover(isPresented: $showAll) {
                            VStack(alignment: .leading, spacing: 12) {
                                Text("Export history · \(store.cut)").font(.headline)
                                ScrollView {
                                    LazyVStack(spacing: 10) {
                                        ForEach(store.delivered) { video in
                                            ExportRow(video: video)
                                            Divider()
                                        }
                                    }
                                }
                                .frame(width: 490, height: min(360, CGFloat(store.delivered.count) * 68))
                            }.padding()
                        }
                }
                ExportRow(video: latest)
            }
        } else if store.nextVersion != nil {
            Label("No exports yet for this cut", systemImage: "film")
                .foregroundStyle(.secondary)
        } else {
            Text("Loading exports…").foregroundStyle(.secondary)
        }
    }
}

private struct ExportRow: View {
    let video: ExportedVideo
    @State private var dimensions = ""
    @EnvironmentObject private var store: Store

    var body: some View {
        HStack(spacing: 10) {
            Text(String(format: "v%03d", video.version))
                .font(.system(.callout, design: .monospaced).weight(.medium))
                .padding(.horizontal, 8).padding(.vertical, 5)
                .background(.quaternary, in: RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 3) {
                Text(video.url.lastPathComponent).lineLimit(1).truncationMode(.middle)
                    .help(video.path)
                let date = Date(timeIntervalSince1970: video.mtime)
                let size = ByteCountFormatter.string(fromByteCount: video.bytes, countStyle: .file)
                Text([date.formatted(date: .abbreviated, time: .shortened), dimensions, size]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.85)
            }
            Spacer(minLength: 0)
            Button {
                if !NSWorkspace.shared.open(video.url) { Task { await store.refreshRenders() } }
            } label: { Image(systemName: "play.fill") }
                .help("Play video").accessibilityLabel("Play video")
            Button("Show in Finder") {
                NSWorkspace.shared.activateFileViewerSelecting([video.url])
            }
        }
        .task(id: video.path) {
            dimensions = ""
            let asset = AVURLAsset(url: video.url)
            if let track = try? await asset.loadTracks(withMediaType: .video).first,
               let size = try? await track.load(.naturalSize), !Task.isCancelled {
                dimensions = "\(Int(size.width)) × \(Int(size.height))"
            }
        }
    }
}
