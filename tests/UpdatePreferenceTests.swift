import Foundation

@main
enum UpdatePreferenceTests {
    static func main() {
        for previous in [nil, "ask", "automatic", "manual", "invalid"] {
            let name = "dev.localcut.test." + UUID().uuidString
            let defaults = UserDefaults(suiteName: name)!
            defer { defaults.removePersistentDomain(forName: name) }
            defaults.set(previous, forKey: "updateMode")
            defaults.set(true, forKey: "SUAutomaticallyUpdate")
            defaults.set("old", forKey: "approvedUpdate")
            let expected = previous == "manual" ? "manual" : "ask"
            precondition(UpdatePreference.initialMode(defaults) == expected)
            precondition(!defaults.bool(forKey: "SUAutomaticallyUpdate"))
            precondition(defaults.object(forKey: "approvedUpdate") == nil)
            defaults.set("automatic", forKey: "updateMode")
            precondition(UpdatePreference.initialMode(defaults) == "automatic")
        }
    }
}
