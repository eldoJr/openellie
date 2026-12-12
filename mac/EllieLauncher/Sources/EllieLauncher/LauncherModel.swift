import EllieKit
import Foundation
import LocalAuthentication
import Observation

/// The brain on this Mac, the shared conversation and the waiting approvals.
@MainActor
@Observable
final class LauncherModel {
    enum State: Equatable { case connecting, ready, offline(String) }

    let approvals: PendingApprovals
    let conversation: Conversation
    private(set) var state: State = .connecting
    @ObservationIgnored private var client: BrainClient?

    init() {
        let holder = ClientHolder()
        approvals = PendingApprovals(client: { holder.client })
        conversation = Conversation(client: { holder.client }, approvals: approvals)
        self.holder = holder
    }

    @ObservationIgnored private let holder: ClientHolder

    /// Read the brain's address and token from ~/.openellie (owner-only files).
    func connect() async {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let state = URL(fileURLWithPath: ProcessInfo.processInfo.environment["OPENELLIE_HOME"] ?? home.appending(path: ".openellie").path)
        guard let token = try? String(contentsOf: state.appending(path: "api_token"), encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines), !token.isEmpty
        else {
            self.state = .offline("No API token yet. Start the brain once: openellie service install.")
            return
        }
        let url = URL(string: "http://127.0.0.1:\(Self.port(state))")!
        holder.client = BrainClient(
            credentials: BrainCredentials(serverURL: url, token: token, deviceID: "mac", deviceName: "This Mac"))
        do {
            try await holder.client?.ping()
            self.state = .ready
            await conversation.load(force: true)
        } catch {
            self.state = .offline("The brain is not running. Start it with: openellie service restart")
        }
    }

    static func port(_ state: URL) -> Int {
        guard let text = try? String(contentsOf: state.appending(path: "config.toml"), encoding: .utf8) else { return 8787 }
        for line in text.split(separator: "\n") {
            let parts = line.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            if parts.count == 2, parts[0] == "port", let p = Int(parts[1]), (1...65535).contains(p) { return p }
        }
        return 8787
    }

    /// Touch ID (or the password) before an approval is sent.
    func authorize(_ reason: String) async -> Bool {
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { return true }
        return (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)) ?? false
    }
}

/// Lets the stores find the client after it is created.
final class ClientHolder: @unchecked Sendable {
    // Only touched on the main actor.
    var client: BrainClient?
}
