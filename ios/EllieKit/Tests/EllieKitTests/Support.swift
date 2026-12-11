import Foundation

@testable import EllieKit

/// Plays scripted replies and records every request.
final class ScriptedTransport: HTTPTransport, @unchecked Sendable {
    enum Reply {
        case json(Int, String)
        case stream(Int, [String])
        case fail(Error)
    }

    private let lock = NSLock()
    private var replies: [Reply]
    private(set) var requests: [URLRequest] = []
    /// Lets a test hold a stream open until it says so.
    var gate: (@Sendable () async -> Void)?

    init(_ replies: [Reply]) {
        self.replies = replies
    }

    private func next(_ request: URLRequest) -> Reply {
        lock.withLock {
            requests.append(request)
            return replies.isEmpty ? .json(500, #"{"detail":"script ended"}"#) : replies.removeFirst()
        }
    }

    func send(_ request: URLRequest) async throws -> HTTPReply {
        switch next(request) {
        case .json(let status, let body): return HTTPReply(status: status, body: Data(body.utf8))
        case .stream(let status, _): return HTTPReply(status: status, body: Data())
        case .fail(let error): throw error
        }
    }

    func stream(_ request: URLRequest) -> AsyncThrowingStream<StreamPart, Error> {
        let reply = next(request)
        let gate = self.gate
        return AsyncThrowingStream { continuation in
            Task {
                switch reply {
                case .stream(let status, let lines):
                    continuation.yield(.head(status: status, errorBody: Data()))
                    for line in lines {
                        if line == "<gate>" {
                            await gate?()
                            continue
                        }
                        continuation.yield(.line(line))
                    }
                    continuation.finish()
                case .json(let status, let body):
                    continuation.yield(.head(status: status, errorBody: Data(body.utf8)))
                    continuation.finish()
                case .fail(let error):
                    continuation.finish(throwing: error)
                }
            }
        }
    }
}

let server = URL(string: "https://mac.tail1234.ts.net")!
let credentials = BrainCredentials(
    serverURL: server, token: "device-token", deviceID: "ab12cd34", deviceName: "Test")

func sse(_ events: String...) -> [String] {
    events.joined(separator: "\n\n").appending("\n\n").components(separatedBy: "\n")
}
