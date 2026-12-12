import Foundation
import Testing

@testable import EllieKit

@Suite struct BrainClientTests {
    @Test func pairingSendsTheCodeWithoutAToken() async throws {
        let transport = ScriptedTransport([
            .json(200, #"{"device":{"id":"ab12cd34","name":"Júnior","created":1,"last_seen":1},"token":"tok"}"#)
        ])
        let link = try #require(PairingLink(server: "mac.tail1234.ts.net", code: "qpWefFZPb7zb9DwmWakubF6c"))
        let creds = try await BrainClient.pair(link: link, deviceName: "Júnior", transport: transport)
        #expect(creds == BrainCredentials(serverURL: server, token: "tok", deviceID: "ab12cd34", deviceName: "Júnior"))
        let request = try #require(transport.requests.first)
        #expect(request.url?.absoluteString == "https://mac.tail1234.ts.net/v1/pair")
        #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
        let body = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: String]
        #expect(body == ["code": "qpWefFZPb7zb9DwmWakubF6c", "name": "Júnior"])
    }

    @Test func aRejectedCodeShowsTheBrainsMessage() async throws {
        let transport = ScriptedTransport([.json(400, #"{"detail":"That pairing code is not right."}"#)])
        let link = try #require(PairingLink(server: "mac.ts.net", code: "qpWefFZPb7zb9DwmWakubF6c"))
        await #expect(throws: BrainError.server(status: 400, message: "That pairing code is not right.")) {
            try await BrainClient.pair(link: link, deviceName: "x", transport: transport)
        }
    }

    @Test func everyCallCarriesTheDeviceToken() async throws {
        let transport = ScriptedTransport([.json(200, #"{"ok":true}"#)])
        try await BrainClient(credentials: credentials, transport: transport).ping()
        #expect(transport.requests.first?.value(forHTTPHeaderField: "Authorization") == "Bearer device-token")
    }

    @Test func anApprovalIdCannotChangeThePath() async throws {
        let transport = ScriptedTransport([.json(200, "{}")])
        try await BrainClient(credentials: credentials, transport: transport).decide("../devices/self", approve: false)
        let url = try #require(transport.requests.first?.url?.absoluteString)
        #expect(url == "https://mac.tail1234.ts.net/v1/approvals/..%2Fdevices%2Fself")
    }

    @Test func statusCodesBecomeClearErrors() async {
        let client = BrainClient(
            credentials: credentials,
            transport: ScriptedTransport([
                .json(401, "{}"), .json(404, #"{"detail":"This request has expired or was already answered."}"#),
                .fail(URLError(.notConnectedToInternet)),
            ]))
        await #expect(throws: BrainError.unauthorized) { try await client.ping() }
        await #expect(throws: BrainError.notFound("This request has expired or was already answered.")) {
            try await client.decide("x", approve: true)
        }
        await #expect(throws: BrainError.from(URLError(.notConnectedToInternet))) { try await client.ping() }
    }

    @Test func networkFailuresNameTheCause() {
        #expect(BrainError.from(URLError(.cannotFindHost)).localizedDescription.contains("Use Tailscale DNS"))
        #expect(BrainError.from(URLError(.timedOut)).localizedDescription.contains("Mac is awake"))
        #expect(BrainError.from(URLError(.secureConnectionFailed)).localizedDescription.contains("tailscale serve"))
    }

    @Test func refusesPlainHTTP() async {
        var creds = credentials
        creds.serverURL = URL(string: "http://mac.ts.net")!
        let client = BrainClient(credentials: creds, transport: ScriptedTransport([]))
        await #expect(throws: BrainError.notHTTPS) { try await client.ping() }
    }

    @Test func plainHTTPIsAllowedOnlyToThisMac() async throws {
        var creds = credentials
        creds.serverURL = URL(string: "http://127.0.0.1:8787")!
        try await BrainClient(credentials: creds, transport: ScriptedTransport([.json(200, "{}")])).ping()
        creds.serverURL = URL(string: "http://127.0.0.1.evil.example")!
        await #expect(throws: BrainError.notHTTPS) {
            try await BrainClient(credentials: creds, transport: ScriptedTransport([])).ping()
        }
    }

    @Test func chatStreamsEventsInOrder() async throws {
        let transport = ScriptedTransport([
            .stream(
                200,
                sse(
                    #"event: tool"# + "\n" + #"data: {"name":"web_search","phase":"start"}"#,
                    #"event: tool"# + "\n" + #"data: {"name":"web_search","phase":"ok"}"#,
                    #"data: {"delta":"Hel"}"#, #"data: {"delta":"lo"}"#, "data: [DONE]"))
        ])
        var events: [ChatEvent] = []
        for try await e in BrainClient(credentials: credentials, transport: transport).chat("hi") {
            events.append(e)
        }
        #expect(
            events == [
                .tool(name: "web_search", phase: .start), .tool(name: "web_search", phase: .ok),
                .delta("Hel"), .delta("lo"),
            ])
        let request = try #require(transport.requests.first)
        #expect(request.url?.path() == "/v1/chat")
        #expect(request.timeoutInterval >= 180)
    }

    @Test func aStreamErrorEventThrowsItsMessage() async {
        let transport = ScriptedTransport([.stream(200, sse(#"event: error"# + "\n" + #"data: {"error":"NVIDIA is busy"}"#))])
        await #expect(throws: BrainError.server(status: 200, message: "NVIDIA is busy")) {
            for try await _ in BrainClient(credentials: credentials, transport: transport).chat("hi") {}
        }
    }

    @Test func aRefusedChatThrowsBeforeAnyEvent() async {
        let transport = ScriptedTransport([.json(429, #"{"detail":"Slow down."}"#)])
        await #expect(throws: BrainError.server(status: 429, message: "Slow down.")) {
            for try await _ in BrainClient(credentials: credentials, transport: transport).chat("hi") {}
        }
    }
}
