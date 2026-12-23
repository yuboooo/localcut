import SwiftUI
import AppKit

/// A miniature edit timeline. The playhead and cut line echo the app icon.
private struct EditStrip: View {
    var body: some View {
        Canvas { context, size in
            func rect(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat, _ color: Color) {
                context.fill(Path(roundedRect: CGRect(x: x, y: y, width: w, height: h),
                                  cornerRadius: r), with: .color(color))
            }
            for i in 0..<31 {
                rect(CGFloat(i * 8), 14, 1, i % 5 == 0 ? 7 : 3, 0, .white.opacity(0.33))
            }
            let orange = Color(red: 1, green: 0.59, blue: 0.34)
            for (x, w, color) in [(0, 59, Color.indigo), (62, 67, Color(red: 0.56, green: 0.49, blue: 0.91)),
                                   (132, 81, Color(red: 0.38, green: 0.64, blue: 0.93))] {
                rect(CGFloat(x), 29, CGFloat(w), 26, 4, color.opacity(0.72))
                for j in stride(from: x + 5, to: x + w - 6, by: 8) {
                    rect(CGFloat(j), 33, 4, 2, 0.7, .white.opacity(0.48))
                    rect(CGFloat(j), 49, 4, 2, 0.7, .white.opacity(0.48))
                }
            }
            rect(18, 59, 166, 27, 4, .mint.opacity(0.17))
            for i in 0..<52 {
                let t = Double(i)
                let h = 2 + 17 * abs(sin(t * 1.74) * cos(t * 0.23))
                rect(CGFloat(24 + i * 3), 72.5 - h / 2, 1.6, h, 0.8, .mint.opacity(0.83))
            }
            rect(129.5, 12, 2, 83, 1, orange)
            var marker = Path()
            marker.move(to: CGPoint(x: 125, y: 9))
            for (x, y) in [(136, 9), (136, 16), (130.5, 22), (125, 16)] {
                marker.addLine(to: CGPoint(x: x, y: Double(y)))
            }
            context.fill(marker, with: .color(orange))
        }.frame(width: 204, height: 100)
            .mask(LinearGradient(colors: [.clear, .black, .black], startPoint: .leading, endPoint: .trailing))
            .accessibilityHidden(true)
    }
}

struct LocalCutBanner: View {
    let title: String
    let subtitle: String
    var body: some View {
        ZStack(alignment: .leading) {
            LinearGradient(colors: [Color(red: 0.09, green: 0.095, blue: 0.14),
                                    Color(red: 0.19, green: 0.18, blue: 0.31)],
                           startPoint: .leading, endPoint: .trailing)
            EditStrip().frame(maxWidth: .infinity, alignment: .trailing).offset(x: 12)
            HStack(spacing: 12) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 56, height: 56)
                    .shadow(color: .black.opacity(0.28), radius: 5, y: 3).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 5) {
                    Text(title).font(.system(size: 21, weight: .semibold)).foregroundStyle(.white)
                    Text(subtitle).font(.system(size: 12, weight: .medium)).foregroundStyle(.white.opacity(0.75))
                }.lineLimit(1).minimumScaleFactor(0.8)
            }.padding(.leading, 19).frame(width: 320, alignment: .leading)
        }.frame(height: 108).clipped()
    }
}

struct ReleaseNote: Identifiable {
    let id: Int
    let title: String
    let detail: String

    // The signed feed uses simple HTML for older Sparkle clients. Display only text here.
    static func read(_ text: String) -> [ReleaseNote] {
        let plain = text.replacingOccurrences(of: "<p><small>Beta build · No Apple Developer ID signature or notarization</small></p>", with: "")
            .replacingOccurrences(of: "</p>", with: "\n\n")
            .replacingOccurrences(of: "<br>", with: "\n")
            .replacingOccurrences(of: "<[^>]*>", with: "", options: .regularExpression)
            .replacingOccurrences(of: "&lt;", with: "<").replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&amp;", with: "&")
        return plain.components(separatedBy: "\n\n").enumerated().compactMap { i, s in
            let parts = s.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: "\n", maxSplits: 1)
            guard let first = parts.first else { return nil }
            return ReleaseNote(id: i, title: parts.count == 2 ? String(first) : "", detail: String(parts.last!))
        }
    }
}

struct UpdatePrimaryStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 13, weight: .semibold)).foregroundStyle(.white)
            .padding(.horizontal, 16).frame(height: 30)
            .background(Color(red: 0.19, green: 0.32, blue: 0.86).gradient, in: Capsule())
            .opacity(configuration.isPressed ? 0.78 : 1)
            .contentShape(Capsule())
    }
}

struct UpdatePanel: View {
    struct Action {
        let text: String
        let run: () -> Void
        init(_ text: String, _ run: @escaping () -> Void) { self.text = text; self.run = run }
    }
    let title: String
    let subtitle: String
    var message = ""
    var notes: [ReleaseNote] = []
    var progress: Double? = nil
    var working = false
    var caption = ""
    var symbol = "info.circle"
    var tint = Color.accentColor
    var link: Action? = nil
    var later: Action? = nil
    var primary: Action? = nil

    private var changes: some View {
        VStack(alignment: .leading, spacing: 15) {
            ForEach(notes) { note in
                HStack(alignment: .top, spacing: 12) {
                    let icon = symbol == "exclamationmark.triangle.fill" ? symbol : (note.id % 2 == 0 ? "sparkles" : "slider.horizontal.3")
                    let tone = icon == symbol ? Color.orange : (note.id % 2 == 0 ? Color.indigo : Color.teal)
                    Image(systemName: icon).font(.system(size: 15, weight: .medium))
                        .foregroundStyle(tone).frame(width: 32, height: 32)
                        .background(tone.opacity(0.11), in: RoundedRectangle(cornerRadius: 9))
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 3) {
                        if !note.title.isEmpty { Text(note.title).font(.system(size: 14, weight: .semibold)) }
                        Text(note.detail).font(.system(size: 13)).lineSpacing(2).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    var body: some View {
        VStack(spacing: 0) {
            LocalCutBanner(title: title, subtitle: subtitle)
            VStack(alignment: .leading, spacing: 16) {
                if !notes.isEmpty {
                    ViewThatFits(in: .vertical) {
                        changes.fixedSize(horizontal: false, vertical: true)
                        ScrollView { changes }
                    }.frame(maxHeight: 260).fixedSize(horizontal: false, vertical: true)
                }
                if !message.isEmpty {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: symbol).foregroundStyle(tint).font(.system(size: 17))
                        Text(message).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
                    }
                }
                if working {
                    if let progress {
                        GeometryReader { proxy in
                            Capsule().fill(.secondary.opacity(0.14))
                                .overlay(alignment: .leading) {
                                    Capsule().fill(LinearGradient(colors: [.indigo, .blue, .teal],
                                                                    startPoint: .leading, endPoint: .trailing))
                                        .frame(width: proxy.size.width * progress)
                                }
                        }.frame(height: 7).accessibilityHidden(true)
                    } else {
                        ProgressView().progressViewStyle(.linear)
                    }
                }
                if !caption.isEmpty || progress != nil {
                    HStack {
                        Text(caption).foregroundStyle(.secondary)
                        Spacer()
                        if let progress { Text(progress, format: .percent.precision(.fractionLength(0))).bold() }
                    }.font(.system(size: 12)).monospacedDigit()
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(22)
            if link != nil || later != nil || primary != nil {
                Divider()
                HStack(spacing: 10) {
                    if let link { Button(link.text, action: link.run).buttonStyle(.link) }
                    Spacer()
                    if let later { Button(later.text, action: later.run).keyboardShortcut(.cancelAction) }
                    if let primary {
                        Button(primary.text, action: primary.run).buttonStyle(UpdatePrimaryStyle())
                            .keyboardShortcut(.defaultAction)
                    }
                }.controlSize(.large).padding(.horizontal, 22).padding(.vertical, 16)
            }
        }.frame(width: 516).background(Color(nsColor: .windowBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(.primary.opacity(0.12)))
    }
}

@MainActor
final class UpdateWindow: NSPanel {
    override var canBecomeKey: Bool { true }
    private var cancel: (() -> Void)?
    private var actionID = UUID()

    init() {
        super.init(contentRect: .zero, styleMask: [.borderless], backing: .buffered, defer: false)
        isReleasedWhenClosed = false
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        isMovableByWindowBackground = true
        hidesOnDeactivate = false
        level = .normal
    }

    override func cancelOperation(_ sender: Any?) { cancel?() }
    override func performClose(_ sender: Any?) { cancel?() }

    func present(_ panel: UpdatePanel, focus: Bool = true) {
        let old = frame
        let visible = isVisible
        title = panel.title
        var view = panel
        let id = UUID()
        actionID = id
        func once(_ action: UpdatePanel.Action?) -> UpdatePanel.Action? {
            guard let action else { return nil }
            return .init(action.text) { [weak self] in
                guard let self, self.actionID == id else { return }
                self.hide()
                action.run()
            }
        }
        view.link = once(panel.link)
        view.later = once(panel.later)
        view.primary = once(panel.primary)
        cancel = view.later?.run ?? (view.working ? nil : view.primary?.run)
        if visible, view.working, let host = contentView as? NSHostingView<UpdatePanel>,
           host.rootView.working, host.rootView.title == view.title {
            host.rootView = view
            return
        }
        let host = NSHostingView(rootView: view)
        let size = host.fittingSize
        host.frame.size = size
        contentView = host
        setContentSize(size)
        if visible {
            setFrameOrigin(NSPoint(x: old.midX - size.width / 2, y: old.maxY - size.height))
        } else {
            center()
            if focus && NSApp.isActive { makeKeyAndOrderFront(nil) } else { orderFront(nil) }
        }
    }

    func hide() {
        actionID = UUID()
        cancel = nil
        orderOut(nil)
        contentView = nil
    }
}
