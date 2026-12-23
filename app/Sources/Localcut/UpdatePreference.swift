import Foundation

enum UpdatePreference {
    // Existing automatic installs need fresh consent once. Preserve manual-only checks.
    static func initialMode(_ defaults: UserDefaults) -> String {
        let saved = defaults.string(forKey: "updateMode")
        if !defaults.bool(forKey: "didResetAutomaticInstallsV1") {
            let mode = saved == "manual" ? "manual" : "ask"
            defaults.set(mode, forKey: "updateMode")
            defaults.set(false, forKey: "SUAutomaticallyUpdate")
            defaults.removeObject(forKey: "approvedUpdate")
            defaults.set(true, forKey: "didResetAutomaticInstallsV1")
            return mode
        }
        guard let saved, ["manual", "automatic"].contains(saved) else { return "ask" }
        return saved
    }
}
