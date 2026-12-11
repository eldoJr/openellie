import Foundation
import Testing

@testable import EllieKit

private let approvalJSON =
    #"{"id":"ap1","tool":"write_file","description":"Create the file list.txt with:","detail":"│ milk","tainted":false,"created":1,"expires_in":120}"#

@MainActor
@Suite struct ConversationTests {
    func make(_ replies: [ScriptedTransport.Reply]) -> (Conversation, PendingApprovals, ScriptedTransport) {
        let transport = ScriptedTransport(replies)
        let client = BrainClient(credentials: credentials, transport: transport)
        let approvals = PendingApprovals(client: { client })
        return (Conversation(client: { client }, approvals: approvals), approvals, transport)
    }

    @Test func loadsHistoryOnce() async {
        let (chat, _, transport) = make([
            .json(200, #"{"messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"Hello"}]}"#)
        ])
        await chat.load()
        await chat.load()
        #expect(chat.items.map(\.text) == ["hi", "Hello"])
        #expect(chat.items.map(\.role) == [.user, .assistant])
        #expect(transport.requests.count == 1)
    }

    @Test func streamsAReplyWithToolSteps() async {
        let (chat, _, _) = make([
            .stream(
                200,
                sse(
                    "event: tool\ndata: {\"name\":\"web_search\",\"phase\":\"start\"}",
                    "event: tool\ndata: {\"name\":\"web_search\",\"phase\":\"ok\"}",
                    #"data: {"delta":"Found "}"#, #"data: {"delta":"it."}"#, "data: [DONE]"))
        ])
        chat.send("  news?  ")
        #expect(chat.streaming)
        await chat.waitForReply()
        #expect(!chat.streaming)
        #expect(chat.items.count == 2)
        #expect(chat.items[0].text == "news?")
        #expect(chat.items[1].parts == [.tool(name: "web_search", phase: .ok), .text("Found it.")])
        #expect(chat.lastFinishedReply?.text == "Found it.")
    }

    @Test func anApprovalIsTrackedUntilItsOutcomeArrives() async {
        let (chat, approvals, transport) = make([
            .stream(
                200,
                sse(
                    "event: approval\ndata: \(approvalJSON)", "<gate>",
                    "event: approval_done\ndata: {\"id\":\"ap1\",\"outcome\":\"approved\"}",
                    #"data: {"delta":"Saved."}"#, "data: [DONE]")),
            .json(200, #"{"id":"ap1","approved":true}"#),
        ])
        let opened = AsyncStream<Void>.makeStream()
        transport.gate = { for await _ in opened.stream { break } }
        chat.send("save my list")
        while approvals.count == 0 { await Task.yield() }
        #expect(approvals.items.first?.id == "ap1")
        #expect(await approvals.decide(approvals.items[0], approve: true) == .sent)
        let decision = transport.requests.last
        #expect(decision?.url?.path() == "/v1/approvals/ap1")
        opened.continuation.yield()
        await chat.waitForReply()
        guard case .approval(_, let outcome) = chat.items[1].parts.first else {
            Issue.record("no approval part")
            return
        }
        #expect(outcome == .approved)
        #expect(chat.items[1].text == "Saved.")
        #expect(approvals.count == 0)
    }

    @Test func aFailedTurnShowsTheErrorAndDropsTheEmptyReply() async {
        let (chat, _, _) = make([.json(503, #"{"detail":"No NVIDIA API key configured."}"#)])
        chat.send("hi")
        await chat.waitForReply()
        #expect(chat.error == "No NVIDIA API key configured.")
        #expect(chat.items.count == 1)
    }

    @Test func stopEndsTheReplyQuietly() async {
        let (chat, _, transport) = make([.stream(200, sse(#"data: {"delta":"Thinking"}"#) + ["<gate>"])])
        transport.gate = { try? await Task.sleep(for: .seconds(30)) }
        chat.send("long question")
        while chat.items.last?.text.isEmpty ?? true { await Task.yield() }
        chat.stop()
        await chat.waitForReply()
        #expect(!chat.streaming && chat.error == nil)
    }
}

@MainActor
@Suite struct PendingApprovalsTests {
    @Test func countdownUsesThePhonesClock() {
        var now = Date(timeIntervalSince1970: 1000)
        let approvals = PendingApprovals(client: { nil }, now: { now })
        let approval = Approval(id: "a", tool: "write_file", description: "x", expiresIn: 120)
        approvals.add(approval)
        #expect(approvals.secondsLeft(approval) == 120)
        now += 119.5
        #expect(approvals.secondsLeft(approval) == 1)
        now += 1
        approvals.dropExpired()
        #expect(approvals.count == 0)
    }

    @Test func anExpiredAnswerRemovesTheRequest() async {
        let client = BrainClient(
            credentials: credentials,
            transport: ScriptedTransport([.json(404, #"{"detail":"This request has expired or was already answered."}"#)]))
        let approvals = PendingApprovals(client: { client })
        let approval = Approval(id: "a", tool: "write_file", description: "x")
        approvals.add(approval)
        #expect(await approvals.decide(approval, approve: true) == .expired)
        #expect(approvals.count == 0)
    }

    @Test func refreshMirrorsTheBrain() async throws {
        let client = BrainClient(
            credentials: credentials,
            transport: ScriptedTransport([.json(200, #"{"approvals":[\#(approvalJSON)]}"#), .json(200, #"{"approvals":[]}"#)]))
        let approvals = PendingApprovals(client: { client })
        try await approvals.refresh()
        #expect(approvals.items.map(\.id) == ["ap1"])
        try await approvals.refresh()
        #expect(approvals.count == 0)
    }
}
