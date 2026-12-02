import AppKit

/// Space in the editor and the full-screen preview: tap = play / pause, hold = 2× while held (then 1×, still playing).
/// One handler for the whole window, so it works whatever part of the editor was clicked last — but never while the
/// user is typing (text fields, the agent's terminal), drawing on the frame, or in a sheet.
@MainActor
enum SpaceKey {
    static let holdAfter = 0.3                      // longer than this = a hold
    private static var monitor: Any?
    private static var holdTask: Task<Void, Never>?
    private static var down = false
    private static var holding = false

    static func install(_ store: Store) {
        guard monitor == nil else { return }
        monitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .keyUp]) { e in
            guard e.keyCode == 49, e.modifierFlags.intersection([.command, .option, .control, .shift]).isEmpty,
                  handles(e, store) else { return e }
            if e.type == .keyDown {
                if e.isARepeat || down { return nil }
                down = true
                holdTask = Task { @MainActor in
                    try? await Task.sleep(for: .seconds(holdAfter))
                    guard down, !Task.isCancelled else { return }
                    holding = true
                    store.engine.setFast(true)
                }
            } else {
                guard down else { return e }
                down = false
                holdTask?.cancel()
                if holding { holding = false; store.engine.setFast(false) } else { store.engine.toggle() }
            }
            return nil
        }
    }

    private static func handles(_ e: NSEvent, _ store: Store) -> Bool {
        if down { return true }                                 // finish what we started
        guard let w = e.window, w === AppDelegate.shared?.window, w.attachedSheet == nil,
              store.state != nil, !store.drawingActive else { return false }
        let r = w.firstResponder
        if r is NSText { return false }                         // text fields and editors (field editor)
        if let v = r as? NSView, v === store.agent.view || v.isDescendant(of: store.agent.view) { return false }
        return true
    }
}
