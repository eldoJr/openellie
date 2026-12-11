import Foundation
import Testing

@testable import EllieKit

/// Runs only with ELLIE_LIVE_URL (a local test brain, e.g. http://127.0.0.1:8799) and
/// ELLIE_LIVE_TOKEN set. It checks the real URLSession transport against the real stream:
/// line splitting, empty lines between events, and the end marker.
@Suite(.enabled(if: ProcessInfo.processInfo.environment["ELLIE_LIVE_URL"] != nil))
struct LiveBrainTests {
    @Test func theRealTransportReadsALiveReply() async throws {
        let env = ProcessInfo.processInfo.environment
        let base = try #require(URL(string: env["ELLIE_LIVE_URL"] ?? ""))
        var request = URLRequest(url: base.appending(path: "v1/chat"))
        request.httpMethod = "POST"
        request.setValue("Bearer \(env["ELLIE_LIVE_TOKEN"] ?? "")", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(#"{"message":"Reply with exactly: pong"}"#.utf8)
        var parser = SSEParser()
        var text = ""
        var sawDone = false
        var status = 0
        for try await part in URLSessionTransport(timeout: 60).stream(request) {
            switch part {
            case .head(let code, _): status = code
            case .line(let line):
                guard let event = parser.feed(line: line) else { continue }
                if event.data == "[DONE]" { sawDone = true }
                if case .delta(let piece) = ChatEvent.decode(kind: event.event, data: event.data) {
                    text += piece
                }
            }
        }
        #expect(status == 200)
        #expect(sawDone)
        #expect(text.lowercased().contains("pong"))
    }
}
