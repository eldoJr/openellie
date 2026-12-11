import Foundation
import Observation

public enum ChatPart: Sendable, Equatable {
    case text(String)
    case tool(name: String, phase: ToolPhase)
    case approval(Approval, outcome: ApprovalOutcome?)
}

public struct ChatItem: Identifiable, Sendable, Equatable {
    public enum Role: String, Sendable { case user, assistant }

    public let id: UUID
    public let role: Role
    public var parts: [ChatPart]
    public var streaming: Bool

    public init(id: UUID = UUID(), role: Role, parts: [ChatPart], streaming: Bool = false) {
        self.id = id
        self.role = role
        self.parts = parts
        self.streaming = streaming
    }

    /// All reply text, for reading aloud or copying.
    public var text: String {
        parts.compactMap { if case .text(let t) = $0 { t } else { nil } }.joined()
    }
}

/// The conversation with Ellie. It is shared with the Mac's web UI: both use the brain's
/// web conversation.
@MainActor
@Observable
public final class Conversation {
    public private(set) var items: [ChatItem] = []
    public private(set) var streaming = false
    public var error: String?
    /// Set when a reply finished, for reading it aloud.
    public private(set) var lastFinishedReply: ChatItem?

    private let client: () -> BrainClient?
    private let approvals: PendingApprovals
    private var turn: Task<Void, Never>?
    private var loaded = false

    public init(client: @escaping () -> BrainClient?, approvals: PendingApprovals) {
        self.client = client
        self.approvals = approvals
    }

    public func load(force: Bool = false) async {
        guard force || !loaded, !streaming, let client = client() else { return }
        do {
            let history = try await client.history()
            items = history.map {
                ChatItem(role: $0.role == "user" ? .user : .assistant, parts: [.text($0.content)])
            }
            loaded = true
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    public func send(_ raw: String) {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !streaming, let client = client() else { return }
        error = nil
        let reply = ChatItem(role: .assistant, parts: [], streaming: true)
        items.append(ChatItem(role: .user, parts: [.text(text)]))
        items.append(reply)
        streaming = true
        turn = Task { [weak self] in
            do {
                for try await event in client.chat(text) {
                    self?.apply(event, to: reply.id)
                }
                self?.finish(reply.id, error: nil)
            } catch is CancellationError {
                self?.finish(reply.id, error: nil)
            } catch {
                self?.finish(reply.id, error: error.localizedDescription)
            }
        }
    }

    /// Stop the reply. The brain cancels any action still waiting for approval.
    public func stop() {
        turn?.cancel()
    }

    public func newConversation() async {
        guard !streaming, let client = client() else { return }
        do {
            try await client.clearHistory()
            items = []
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Wait for the current reply to end (tests, and "stop then do something").
    public func waitForReply() async {
        await turn?.value
    }

    func apply(_ event: ChatEvent, to id: UUID) {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return }
        var item = items[index]
        switch event {
        case .delta(let text):
            if case .text(let existing) = item.parts.last {
                item.parts[item.parts.count - 1] = .text(existing + text)
            } else {
                item.parts.append(.text(text))
            }
        case .tool(let name, let phase):
            let running = item.parts.lastIndex {
                if case .tool(name, .start) = $0 { true } else { false }
            }
            if phase != .start, let running {
                item.parts[running] = .tool(name: name, phase: phase)
            } else {
                item.parts.append(.tool(name: name, phase: phase))
            }
        case .approval(let approval):
            approvals.add(approval)
            item.parts.append(.approval(approval, outcome: nil))
        case .approvalDone(let approvalID, let outcome):
            approvals.remove(approvalID)
            item.parts = item.parts.map {
                if case .approval(let a, _) = $0, a.id == approvalID {
                    .approval(a, outcome: outcome)
                } else {
                    $0
                }
            }
        }
        items[index] = item
    }

    private func finish(_ id: UUID, error message: String?) {
        if let index = items.firstIndex(where: { $0.id == id }) {
            items[index].streaming = false
            if message != nil, items[index].parts.isEmpty {
                items.remove(at: index)
            } else if message == nil {
                lastFinishedReply = items[index]
            }
        }
        error = message
        streaming = false
        turn = nil
    }
}
