import Foundation

/// A finished response: status and body.
public struct HTTPReply: Sendable {
    public let status: Int
    public let body: Data

    public init(status: Int, body: Data) {
        self.status = status
        self.body = body
    }
}

/// A streamed response: first its status (and, for errors, the body), then text lines.
public enum StreamPart: Sendable, Equatable {
    case head(status: Int, errorBody: Data)
    case line(String)
}

/// How the client talks to the network. Tests swap in a scripted transport.
public protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> HTTPReply
    func stream(_ request: URLRequest) -> AsyncThrowingStream<StreamPart, Error>
}

/// URLSession without cookies, caches or credential storage: every request carries only
/// what the client puts in it.
public struct URLSessionTransport: HTTPTransport {
    private let session: URLSession
    static let maxErrorBody = 64 * 1024

    public init(timeout: TimeInterval = 30) {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        config.timeoutIntervalForRequest = timeout
        config.waitsForConnectivity = false
        session = URLSession(configuration: config)
    }

    public func send(_ request: URLRequest) async throws -> HTTPReply {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw BrainError.invalidResponse }
        return HTTPReply(status: http.statusCode, body: data)
    }

    public func stream(_ request: URLRequest) -> AsyncThrowingStream<StreamPart, Error> {
        let session = self.session
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await session.bytes(for: request)
                    guard let http = response as? HTTPURLResponse else {
                        throw BrainError.invalidResponse
                    }
                    if !(200..<300).contains(http.statusCode) {
                        var body = Data()
                        for try await byte in bytes {
                            body.append(byte)
                            if body.count >= Self.maxErrorBody { break }
                        }
                        continuation.yield(.head(status: http.statusCode, errorBody: body))
                        continuation.finish()
                        return
                    }
                    continuation.yield(.head(status: http.statusCode, errorBody: Data()))
                    // Split by hand: AsyncBytes.lines skips empty lines, and in SSE an
                    // empty line is what ends an event.
                    var line: [UInt8] = []
                    for try await byte in bytes {
                        if byte == 0x0A {
                            continuation.yield(.line(String(decoding: line, as: UTF8.self)))
                            line.removeAll(keepingCapacity: true)
                        } else {
                            line.append(byte)
                        }
                    }
                    if !line.isEmpty {
                        continuation.yield(.line(String(decoding: line, as: UTF8.self)))
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
