import Foundation

public enum BrainError: Error, Equatable, Sendable, LocalizedError {
    /// The token was refused: the device was removed on the Mac, or never paired.
    case unauthorized
    /// The request is gone, for example an approval that expired.
    case notFound(String)
    case server(status: Int, message: String)
    case unreachable
    /// A network failure with a specific cause, worded for the user.
    case network(String)
    case invalidResponse
    case notHTTPS

    public var errorDescription: String? {
        switch self {
        case .unauthorized: "This phone is no longer paired. Pair it again from the Mac."
        case .notFound(let message): message
        case .server(_, let message): message
        case .unreachable: "Cannot reach your Mac. Check that Tailscale is on, on both devices."
        case .network(let message): message
        case .invalidResponse: "The brain sent an unexpected answer."
        case .notHTTPS: "The brain address must start with https://."
        }
    }
}

extension BrainError {
    /// Name the likely cause, so "it does not connect" can be fixed from the message.
    static func from(_ error: URLError) -> BrainError {
        switch error.code {
        case .cannotFindHost, .dnsLookupFailed:
            return .network(
                "This phone cannot find your Mac's address. In the Tailscale app on the phone, check that it is connected and that Use Tailscale DNS is on.")
        case .notConnectedToInternet:
            return .network("This phone is offline.")
        case .timedOut, .cannotConnectToHost, .networkConnectionLost:
            return .network(
                "Your Mac did not answer. Check that Tailscale is connected on the phone, that the Mac is awake, and that Cloudflare WARP or another VPN is off.")
        case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
            .serverCertificateNotYetValid, .serverCertificateHasUnknownRoot, .clientCertificateRejected:
            return .network(
                "The secure connection to your Mac failed. On the Mac, check `tailscale serve status`.")
        default:
            return .network("Cannot reach your Mac (network error \(error.code.rawValue)).")
        }
    }
}

/// What the app keeps in the Keychain after pairing.
public struct BrainCredentials: Codable, Sendable, Equatable {
    public var serverURL: URL
    public var token: String
    public var deviceID: String
    public var deviceName: String

    public init(serverURL: URL, token: String, deviceID: String, deviceName: String) {
        self.serverURL = serverURL
        self.token = token
        self.deviceID = deviceID
        self.deviceName = deviceName
    }
}

/// Talks to the brain's HTTP API with this phone's device token.
public struct BrainClient: Sendable {
    public let serverURL: URL
    private let token: String
    private let transport: HTTPTransport

    public init(credentials: BrainCredentials, transport: HTTPTransport = URLSessionTransport()) {
        serverURL = credentials.serverURL
        token = credentials.token
        self.transport = transport
    }

    // ----- pairing (no token yet) -----

    /// Exchange the one-time code from `openellie pair` for this phone's own token.
    public static func pair(
        link: PairingLink, deviceName: String, transport: HTTPTransport = URLSessionTransport()
    ) async throws -> BrainCredentials {
        var request = try makeRequest(link.serverURL, path: ["v1", "pair"], method: "POST", token: nil)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["code": link.code, "name": deviceName])
        let reply = try await perform(request, transport)
        let result = try decode(PairResult.self, reply.body)
        return BrainCredentials(
            serverURL: link.serverURL, token: result.token, deviceID: result.device.id,
            deviceName: result.device.name)
    }

    // ----- app routes -----

    public func ping() async throws {
        _ = try await call("GET", ["v1", "ping"])
    }

    public func status() async throws -> BrainStatus {
        try Self.decode(BrainStatus.self, try await call("GET", ["v1", "status"]).body)
    }

    public func history() async throws -> [HistoryMessage] {
        struct Body: Decodable { let messages: [HistoryMessage] }
        return try Self.decode(Body.self, try await call("GET", ["v1", "chat", "history"]).body)
            .messages
    }

    public func clearHistory() async throws {
        _ = try await call("DELETE", ["v1", "chat", "history"])
    }

    public func approvals() async throws -> [Approval] {
        struct Body: Decodable { let approvals: [Approval] }
        return try Self.decode(Body.self, try await call("GET", ["v1", "approvals"]).body).approvals
    }

    /// Answer a waiting action by its id. Throws `.notFound` if it expired or was answered.
    public func decide(_ approvalID: String, approve: Bool) async throws {
        _ = try await call("POST", ["v1", "approvals", approvalID], json: ["approve": approve])
    }

    /// "Forget this device": the brain revokes this phone's token.
    public func forgetDevice() async throws {
        _ = try await call("DELETE", ["v1", "devices", "self"])
    }

    /// One turn: reply text, tool activity and approval requests, as they arrive.
    /// Cancelling the consuming task closes the connection, and the brain then cancels
    /// anything still waiting for approval.
    public func chat(_ message: String) -> AsyncThrowingStream<ChatEvent, Error> {
        let transport = self.transport
        let request: URLRequest
        do {
            var r = try Self.makeRequest(serverURL, path: ["v1", "chat"], method: "POST", token: token)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.setValue("text/event-stream", forHTTPHeaderField: "Accept")
            r.httpBody = try JSONEncoder().encode(["message": message])
            r.timeoutInterval = 300  // a turn can wait two minutes for an approval
            request = r
        } catch {
            return AsyncThrowingStream { $0.finish(throwing: error) }
        }
        return AsyncThrowingStream { continuation in
            let task = Task {
                var parser = SSEParser()
                do {
                    for try await part in transport.stream(request) {
                        switch part {
                        case .head(let status, let body):
                            if !(200..<300).contains(status) {
                                throw Self.error(status: status, body: body)
                            }
                        case .line(let line):
                            guard let event = parser.feed(line: line) else { continue }
                            if event.event == "error" {
                                let message = Self.field("error", in: event.data)
                                throw BrainError.server(
                                    status: 200, message: message ?? "The model had a problem.")
                            }
                            if event.data == "[DONE]" {
                                continuation.finish()
                                return
                            }
                            if let chatEvent = ChatEvent.decode(kind: event.event, data: event.data) {
                                continuation.yield(chatEvent)
                            }
                        }
                    }
                    continuation.finish()
                } catch let error as BrainError {
                    continuation.finish(throwing: error)
                } catch is CancellationError {
                    continuation.finish(throwing: CancellationError())
                } catch let error as URLError where error.code == .cancelled {
                    continuation.finish(throwing: CancellationError())
                } catch let error as URLError {
                    continuation.finish(throwing: BrainError.from(error))
                } catch {
                    continuation.finish(throwing: BrainError.unreachable)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // ----- internals -----

    private func call(_ method: String, _ path: [String], json: [String: Bool]? = nil) async throws
        -> HTTPReply
    {
        var request = try Self.makeRequest(serverURL, path: path, method: method, token: token)
        if let json {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(json)
        }
        return try await Self.perform(request, transport)
    }

    static func makeRequest(_ base: URL, path: [String], method: String, token: String?) throws
        -> URLRequest
    {
        // HTTPS always, except to this Mac's own brain (the Mac launcher), which never
        // leaves the machine.
        let loopback = ["127.0.0.1", "localhost", "::1"].contains(base.host() ?? "")
        guard base.scheme == "https" || (base.scheme == "http" && loopback), base.host() != nil else {
            throw BrainError.notHTTPS
        }
        // appending(component:) escapes each piece, so an id can never add a path segment.
        let url = path.reduce(base) { $0.appending(component: $1) }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.httpShouldHandleCookies = false
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }

    static func perform(_ request: URLRequest, _ transport: HTTPTransport) async throws -> HTTPReply {
        let reply: HTTPReply
        do {
            reply = try await transport.send(request)
        } catch let error as BrainError {
            throw error
        } catch let error as URLError {
            throw BrainError.from(error)
        } catch {
            throw BrainError.unreachable
        }
        guard (200..<300).contains(reply.status) else {
            throw error(status: reply.status, body: reply.body)
        }
        return reply
    }

    static func error(status: Int, body: Data) -> BrainError {
        let detail = (try? JSONSerialization.jsonObject(with: body) as? [String: Any])?["detail"]
            as? String
        switch status {
        case 401: return .unauthorized
        case 404: return .notFound(detail ?? "Not found.")
        default: return .server(status: status, message: detail ?? "Request failed (\(status)).")
        }
    }

    static func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        do {
            return try JSONDecoder().decode(type, from: data)
        } catch {
            throw BrainError.invalidResponse
        }
    }

    static func field(_ name: String, in json: String) -> String? {
        guard let data = json.data(using: .utf8),
            let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return nil }
        return object[name] as? String
    }
}
