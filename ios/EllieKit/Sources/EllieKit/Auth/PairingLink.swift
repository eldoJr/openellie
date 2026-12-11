import Foundation

/// What `openellie pair` puts in its QR code: `openellie://pair?url=<https address>&code=<code>`.
/// Anything else is refused, so a random QR code cannot point the app somewhere odd.
public struct PairingLink: Sendable, Equatable {
    public let serverURL: URL
    public let code: String

    /// From a scanned QR code.
    public init?(scanned text: String) {
        guard let parts = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
            parts.scheme == "openellie", parts.host == "pair",
            let items = parts.queryItems,
            let url = items.first(where: { $0.name == "url" })?.value,
            let code = items.first(where: { $0.name == "code" })?.value
        else { return nil }
        self.init(server: url, code: code)
    }

    /// From typed-in values. A bare host name gets https:// in front.
    public init?(server rawServer: String, code rawCode: String) {
        var server = rawServer.trimmingCharacters(in: .whitespacesAndNewlines)
        while server.hasSuffix("/") { server.removeLast() }
        if !server.contains("://") { server = "https://" + server }
        let code = rawCode.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = Self.plainHTTPS(server), Self.validCode(code) else { return nil }
        serverURL = url
        self.code = code
    }

    /// The host name, for showing "Pair with …?" before anything is sent.
    public var host: String { serverURL.host() ?? "" }

    static func plainHTTPS(_ text: String) -> URL? {
        guard let parts = URLComponents(string: text), parts.scheme?.lowercased() == "https",
            let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil,
            parts.path.isEmpty || parts.path == "/", parts.query == nil, parts.fragment == nil
        else { return nil }
        var clean = URLComponents()
        clean.scheme = "https"
        clean.host = host.lowercased()
        clean.port = parts.port
        return clean.url
    }

    static func validCode(_ code: String) -> Bool {
        (16...100).contains(code.count)
            && code.unicodeScalars.allSatisfy {
                CharacterSet.alphanumerics.contains($0) && $0.isASCII || "-_".unicodeScalars.contains($0)
            }
    }
}
