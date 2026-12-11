import EllieKit
import Foundation
import Observation

/// Holds the current client, so the shared stores can find it after pairing changes.
final class ClientRef: @unchecked Sendable {
    // Read and written on the main actor only.
    var client: BrainClient?
}

/// Pairing state and the shared conversation. One per app launch.
@Observable
final class AppModel {
    enum Connection: Equatable {
        case checking, online, unreachable(String), unpaired
    }

    private let store: CredentialStore
    private let ref = ClientRef()
    private(set) var credentials: BrainCredentials?
    private(set) var connection: Connection = .checking
    let approvals: PendingApprovals
    let conversation: Conversation

    init(store: CredentialStore = KeychainCredentialStore()) {
        self.store = store
        let ref = self.ref
        approvals = PendingApprovals(client: { ref.client })
        conversation = Conversation(client: { ref.client }, approvals: approvals)
        if let saved = try? store.load() {
            use(saved)
        }
    }

    var isPaired: Bool { credentials != nil }

    func pair(_ link: PairingLink, deviceName: String) async throws {
        let creds = try await BrainClient.pair(link: link, deviceName: deviceName)
        try store.save(creds)
        use(creds)
        connection = .online
    }

    /// Check the token still works. Called when the app comes to the front.
    func checkConnection() async {
        guard let client = ref.client else { return }
        do {
            try await client.ping()
            connection = .online
        } catch BrainError.unauthorized {
            connection = .unpaired
        } catch {
            connection = .unreachable(error.localizedDescription)
        }
    }

    /// Revoke this phone's token on the Mac (if it can be reached), then wipe it here.
    func forgetThisDevice() async {
        try? await ref.client?.forgetDevice()
        try? store.delete()
        ref.client = nil
        credentials = nil
        connection = .checking
    }

    private func use(_ creds: BrainCredentials) {
        credentials = creds
        ref.client = BrainClient(credentials: creds)
    }
}
