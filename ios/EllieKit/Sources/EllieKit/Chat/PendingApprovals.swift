import Foundation
import Observation

/// Actions waiting for an answer, from the chat stream and from polling the brain.
/// Deadlines use this phone's clock (time first seen + seconds left), so a clock difference
/// between phone and Mac cannot change them.
@MainActor
@Observable
public final class PendingApprovals {
    public private(set) var items: [Approval] = []
    public private(set) var answering: Set<String> = []
    private var deadlines: [String: Date] = [:]
    private let client: () -> BrainClient?
    private let now: () -> Date

    public init(client: @escaping () -> BrainClient?, now: @escaping () -> Date = Date.init) {
        self.client = client
        self.now = now
    }

    public var count: Int { items.count }

    public func secondsLeft(_ approval: Approval) -> Int {
        let deadline = deadlines[approval.id] ?? now().addingTimeInterval(approval.expiresIn)
        return max(0, Int(deadline.timeIntervalSince(now()).rounded(.up)))
    }

    public func add(_ approval: Approval) {
        if deadlines[approval.id] == nil {
            deadlines[approval.id] = now().addingTimeInterval(approval.expiresIn)
        }
        if !items.contains(where: { $0.id == approval.id }) { items.append(approval) }
    }

    public func remove(_ id: String) {
        deadlines[id] = nil
        items.removeAll { $0.id == id }
    }

    /// Drop requests whose time ran out. Call it once a second while the screen shows them.
    public func dropExpired() {
        let current = now()
        for approval in items where (deadlines[approval.id] ?? current) <= current {
            remove(approval.id)
        }
    }

    public func refresh() async throws {
        guard let client = client() else { return }
        let fresh = try await client.approvals()
        let ids = Set(fresh.map(\.id))
        for id in items.map(\.id) where !ids.contains(id) { remove(id) }
        fresh.forEach(add)
    }

    public enum Answer: Equatable, Sendable {
        case sent, expired, failed(String)
    }

    /// Send an answer. The app checks Face ID before calling this for an approval.
    public func decide(_ approval: Approval, approve: Bool) async -> Answer {
        guard !answering.contains(approval.id), let client = client() else { return .failed("") }
        answering.insert(approval.id)
        defer { answering.remove(approval.id) }
        do {
            try await client.decide(approval.id, approve: approve)
            remove(approval.id)
            return .sent
        } catch BrainError.notFound {
            remove(approval.id)
            return .expired
        } catch {
            return .failed(error.localizedDescription)
        }
    }
}
