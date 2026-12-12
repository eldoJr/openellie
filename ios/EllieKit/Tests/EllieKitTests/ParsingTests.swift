import Foundation
import Testing

@testable import EllieKit

@Suite struct SSEParserTests {
    @Test func readsEventsLineByLine() {
        var parser = SSEParser()
        let lines = ["event: tool", "data: {\"a\":1}", "", ": comment", "data: one", "data: two", "\r"]
        let events = lines.compactMap { parser.feed(line: $0) }
        #expect(
            events == [
                SSEEvent(event: "tool", data: "{\"a\":1}"),
                SSEEvent(event: "message", data: "one\ntwo"),
            ])
    }

    @Test func blankLinesWithoutDataProduceNothing() {
        var parser = SSEParser()
        #expect(parser.feed(line: "") == nil)
        #expect(parser.feed(line: "event: x") == nil)
        #expect(parser.feed(line: "") == nil)
    }
}

@Suite struct ChatEventTests {
    @Test func decodesEveryKind() {
        #expect(ChatEvent.decode(kind: "message", data: #"{"delta":"hi"}"#) == .delta("hi"))
        #expect(
            ChatEvent.decode(kind: "tool", data: #"{"name":"web_search","phase":"start"}"#)
                == .tool(name: "web_search", phase: .start))
        #expect(
            ChatEvent.decode(kind: "approval_done", data: #"{"id":"x","outcome":"expired"}"#)
                == .approvalDone(id: "x", outcome: .expired))
        let approval = ChatEvent.decode(
            kind: "approval",
            data: #"{"id":"a","tool":"write_file","description":"Write x","detail":"│ y","tainted":true,"created":1,"expires_in":120}"#
        )
        #expect(
            approval
                == .approval(
                    Approval(
                        id: "a", tool: "write_file", description: "Write x", detail: "│ y",
                        tainted: true, created: 1, expiresIn: 120)))
    }

    @Test func readsWhereOutsideContentCameFromAndWarnings() throws {
        let event = ChatEvent.decode(
            kind: "approval",
            data: #"{"id":"a","tool":"write_file","description":"Write x","tainted":true,"sources":["a web page on evil.example"],"warnings":["Text Ellie read looks like instructions to her."],"expires_in":120}"#
        )
        guard case .approval(let approval) = event else {
            Issue.record("not an approval")
            return
        }
        #expect(approval.sources == ["a web page on evil.example"])
        #expect(approval.warnings == ["Text Ellie read looks like instructions to her."])
        let old = ChatEvent.decode(kind: "approval", data: #"{"id":"a","tool":"x","description":"y"}"#)
        guard case .approval(let plain) = old else {
            Issue.record("older brain format refused")
            return
        }
        #expect(plain.sources.isEmpty && plain.warnings.isEmpty && !plain.tainted)
        let wrongType = ChatEvent.decode(
            kind: "approval", data: #"{"id":"a","tool":"x","description":"y","warnings":"not a list"}"#)
        guard case .approval(let tolerant) = wrongType else {
            Issue.record("bad warnings field refused the whole approval")
            return
        }
        #expect(tolerant.warnings.isEmpty)
    }

    @Test func dropsMalformedEvents() {
        #expect(ChatEvent.decode(kind: "tool", data: #"{"name":"x","phase":"exploded"}"#) == nil)
        #expect(ChatEvent.decode(kind: "approval", data: "not json") == nil)
        #expect(ChatEvent.decode(kind: "approval", data: #"{"id":"a"}"#) == nil)
        #expect(ChatEvent.decode(kind: "surprise", data: #"{"delta":"x"}"#) == nil)
        #expect(ChatEvent.decode(kind: "message", data: #"{"delta":""}"#) == nil)
    }
}

@Suite struct PairingLinkTests {
    @Test func readsTheLinkFromOpenelliePair() throws {
        let link = try #require(
            PairingLink(
                scanned: "openellie://pair?url=https%3A%2F%2FMac.tail1234.ts.net&code=qpWefFZPb7zb9DwmWakubF6c"
            ))
        #expect(link.serverURL.absoluteString == "https://mac.tail1234.ts.net")
        #expect(link.code == "qpWefFZPb7zb9DwmWakubF6c")
        #expect(link.host == "mac.tail1234.ts.net")
    }

    @Test(arguments: [
        "https://example.com",  // not a pairing link
        "openellie://pair?url=http%3A%2F%2Fmac.ts.net&code=qpWefFZPb7zb9DwmWakubF6c",  // not HTTPS
        "openellie://pair?url=https%3A%2F%2Fmac.ts.net%2Fevil&code=qpWefFZPb7zb9DwmWakubF6c",  // a path
        "openellie://pair?url=https%3A%2F%2Fu%3Ap%40mac.ts.net&code=qpWefFZPb7zb9DwmWakubF6c",  // a password
        "openellie://pair?url=https%3A%2F%2Fmac.ts.net&code=short",  // code too short
        "openellie://pair?url=https%3A%2F%2Fmac.ts.net&code=qpWefFZPb7zb9Dwm%20akubF6c",  // odd code
        "openellie://other?url=https%3A%2F%2Fmac.ts.net&code=qpWefFZPb7zb9DwmWakubF6c",
    ])
    func refusesAnythingElse(_ text: String) {
        #expect(PairingLink(scanned: text) == nil)
    }

    @Test func acceptsTypedValues() throws {
        let link = try #require(PairingLink(server: " mac.tail1234.ts.net/ ", code: " qpWefFZPb7zb9DwmWakubF6c "))
        #expect(link.serverURL.absoluteString == "https://mac.tail1234.ts.net")
        #expect(PairingLink(server: "http://mac.ts.net", code: "qpWefFZPb7zb9DwmWakubF6c") == nil)
    }
}

@Suite struct ToolInfoTests {
    @Test func labelsMatchTheWebUI() {
        #expect(ToolInfo.of("web_search").label(.start) == "Searching the web")
        #expect(ToolInfo.of("write_file").label(.declined) == "Writing a file: not approved")
        #expect(ToolInfo.of("mystery").label(.ok) == "Used mystery")
    }
}

@Suite struct CredentialStoreTests {
    @Test func memoryStoreRoundTrips() throws {
        let store = MemoryCredentialStore()
        #expect(try store.load() == nil)
        try store.save(credentials)
        #expect(try store.load() == credentials)
        try store.delete()
        #expect(try store.load() == nil)
    }
}
