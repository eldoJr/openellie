import Foundation

/// An action Ellie wants to take. The brain stores it; the app answers by `id` only.
public struct Approval: Codable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let tool: String
    /// One line, already made safe to show by the brain.
    public let description: String
    /// The full content (code, file text) with a │ gutter, or empty.
    public let detail: String
    /// Outside content (a web page, file, earlier answer based on one) was involved.
    public let tainted: Bool
    public let created: Double
    public let expiresIn: Double

    public init(
        id: String, tool: String, description: String, detail: String = "",
        tainted: Bool = false, created: Double = 0, expiresIn: Double = 120
    ) {
        self.id = id
        self.tool = tool
        self.description = description
        self.detail = detail
        self.tainted = tainted
        self.created = created
        self.expiresIn = expiresIn
    }

    enum CodingKeys: String, CodingKey {
        case id, tool, description, detail, tainted, created
        case expiresIn = "expires_in"
    }
}

public enum ToolPhase: String, Sendable, Codable, Equatable {
    case start, ok, error, declined
}

public enum ApprovalOutcome: String, Sendable, Codable, Equatable {
    case approved, cancelled, expired
}

/// One event from the chat stream, in the order the brain sent it.
public enum ChatEvent: Sendable, Equatable {
    case delta(String)
    case tool(name: String, phase: ToolPhase)
    case approval(Approval)
    case approvalDone(id: String, outcome: ApprovalOutcome)

    /// Check the shape of each event. Anything unexpected is dropped, never guessed at.
    public static func decode(kind: String, data: String) -> ChatEvent? {
        guard let raw = data.data(using: .utf8),
            let object = try? JSONSerialization.jsonObject(with: raw) as? [String: Any]
        else { return nil }
        func string(_ key: String) -> String? { object[key] as? String }
        switch kind {
        case "message":
            guard let text = string("delta"), !text.isEmpty else { return nil }
            return .delta(text)
        case "tool":
            guard let name = string("name"), let phase = string("phase").flatMap(ToolPhase.init)
            else { return nil }
            return .tool(name: name, phase: phase)
        case "approval":
            guard let approval = try? JSONDecoder().decode(Approval.self, from: raw) else {
                return nil
            }
            return .approval(approval)
        case "approval_done":
            guard let id = string("id"),
                let outcome = string("outcome").flatMap(ApprovalOutcome.init)
            else { return nil }
            return .approvalDone(id: id, outcome: outcome)
        default:
            return nil
        }
    }
}

public struct HistoryMessage: Codable, Sendable, Equatable {
    public let role: String
    public let content: String
}

public struct BrainStatus: Codable, Sendable, Equatable {
    public let version: String
    public let model: String?
    public let heavyModel: String?
    public let telegram: Bool
    public let tools: [String]
    public let webSearch: Bool
    public let codeSandbox: Bool
    public let pendingApprovals: Int

    enum CodingKeys: String, CodingKey {
        case version, model, telegram, tools
        case heavyModel = "heavy_model"
        case webSearch = "web_search"
        case codeSandbox = "code_sandbox"
        case pendingApprovals = "pending_approvals"
    }
}

public struct PairedDevice: Codable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let created: Double
    public let lastSeen: Double

    enum CodingKeys: String, CodingKey {
        case id, name, created
        case lastSeen = "last_seen"
    }
}

public struct PairResult: Codable, Sendable, Equatable {
    public let device: PairedDevice
    public let token: String
}
