import LocalAuthentication
import Observation
import SwiftUI

/// Face ID (or the passcode) to open the app, and again before approving an action.
@Observable
final class AppLock {
    private(set) var locked: Bool
    private(set) var failure: String?

    @ObservationIgnored
    @AppStorage("faceIDLock") var enabled = true

    init() {
        locked = UserDefaults.standard.object(forKey: "faceIDLock") as? Bool ?? true
    }

    /// Whether this phone can check its owner at all (a passcode is set).
    var available: Bool {
        LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
    }

    var biometryName: String {
        let context = LAContext()
        _ = context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
        switch context.biometryType {
        case .faceID: return "Face ID"
        case .touchID: return "Touch ID"
        case .opticID: return "Optic ID"
        default: return "your passcode"
        }
    }

    /// Right after pairing the owner is holding the phone: no need to ask at once.
    func markUnlocked() {
        locked = false
        failure = nil
    }

    func lockIfNeeded() {
        if enabled && available { locked = true }
    }

    func unlock() async {
        guard enabled, available else {
            locked = false
            return
        }
        if await check(reason: "Unlock Ellie") {
            locked = false
            failure = nil
        } else {
            failure = "Not unlocked."
        }
    }

    /// Ask for Face ID before an action runs. Without a passcode on the phone there is
    /// nothing to check, so the tap itself counts.
    func authorize(_ reason: String) async -> Bool {
        guard enabled, available else { return true }
        return await check(reason: reason)
    }

    private func check(reason: String) async -> Bool {
        let context = LAContext()
        context.localizedCancelTitle = "Cancel"
        do {
            return try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)
        } catch {
            return false
        }
    }
}
