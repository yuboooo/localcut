import SwiftUI

/// Every keyboard shortcut, in one place: the panel (⌘/ or ?) is built from this list.
enum Shortcuts {
    struct Item: Identifiable { let keys: [String]; let what: String; var id: String { what } }
    struct Group: Identifiable { let title: String; let items: [Item]; var id: String { title } }

    static let groups: [Group] = [
        Group(title: "Playback", items: [
            Item(keys: ["Space"], what: "Play / pause"),
            Item(keys: ["Hold Space"], what: "Play at 2× while held"),
            Item(keys: ["K"], what: "Play / pause"),
            Item(keys: ["J", "L"], what: "Back / forward 2 s"),
            Item(keys: ["⌘←", "⌘→"], what: "Back / forward 2 s"),
            Item(keys: ["←", "→"], what: "Back / forward one frame"),
            Item(keys: ["⇧←", "⇧→"], what: "Back / forward 10 frames"),
            Item(keys: ["⇧⌘F"], what: "Full-screen preview"),
        ]),
        Group(title: "Full-screen preview", items: [
            Item(keys: ["Space", "K"], what: "Play / pause (hold Space for 2×)"),
            Item(keys: ["J", "L"], what: "Back / forward 2 s"),
            Item(keys: ["←", "→"], what: "Back / forward 5 s"),
            Item(keys: ["Esc", "F"], what: "Leave full screen"),
        ]),
        Group(title: "Editing", items: [
            Item(keys: ["⇧⌘J"], what: "Editing Notebook"),
            Item(keys: ["⌘B"], what: "Split at the playhead"),
            Item(keys: ["⌫"], what: "Delete the selected shot"),
            Item(keys: ["⌘Z", "⇧⌘Z"], what: "Undo / redo"),
            Item(keys: ["⌘D"], what: "Draw on the frame (for the agent)"),
            Item(keys: ["⌘E"], what: "Export"),
        ]),
        Group(title: "Timeline", items: [
            Item(keys: ["⌘=", "⌘−"], what: "Zoom in / out (or pinch)"),
            Item(keys: ["Double-click"], what: "Edit a subtitle"),
        ]),
        Group(title: "Reviewing the agent's changes", items: [
            Item(keys: ["⌘[", "⌘]"], what: "Previous / next change"),
            Item(keys: ["⌘Y"], what: "Keep this change"),
            Item(keys: ["⌘⌫"], what: "Undo this change"),
            Item(keys: ["⌘↩"], what: "Apply"),
        ]),
        Group(title: "Windows", items: [
            Item(keys: ["⌃⌘S"], what: "Show / hide the script"),
            Item(keys: ["⌥⌘I"], what: "Show / hide the agent"),
            Item(keys: ["⌘,"], what: "Project settings"),
            Item(keys: ["⇧⌘L"], what: "Style library"),
            Item(keys: ["⌘N", "⌘O"], what: "New / open project"),
            Item(keys: ["⌘/", "?"], what: "These shortcuts"),
        ]),
    ]
}

struct ShortcutsPanel: View {
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("Keyboard Shortcuts").font(.title2.weight(.semibold))
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .padding(.horizontal, 24).padding(.top, 20).padding(.bottom, 12)
            ScrollView {
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 28, alignment: .top),
                                    GridItem(.flexible(), spacing: 28, alignment: .top)], alignment: .leading, spacing: 22) {
                    ForEach(Shortcuts.groups) { g in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(g.title).font(.headline)
                            ForEach(g.items) { it in
                                HStack(alignment: .firstTextBaseline, spacing: 10) {
                                    Text(it.what).foregroundStyle(.secondary)
                                    Spacer(minLength: 8)
                                    HStack(spacing: 4) { ForEach(it.keys, id: \.self) { KeyCap($0) } }
                                }
                            }
                        }
                    }
                }
                .padding(.horizontal, 24).padding(.bottom, 24)
            }
        }
        .frame(width: 760, height: 560)
    }
}

struct KeyCap: View {
    let label: String
    init(_ label: String) { self.label = label }
    var body: some View {
        Text(label)
            .font(.system(.callout, design: .rounded).weight(.medium))
            .padding(.horizontal, 7).padding(.vertical, 2)
            .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(.quaternary))
            .overlay(RoundedRectangle(cornerRadius: 5, style: .continuous).strokeBorder(.separator))
    }
}
