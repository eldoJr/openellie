import Foundation

/// One server-sent event. `event` defaults to "message".
public struct SSEEvent: Sendable, Equatable {
    public let event: String
    public let data: String
}

/// Line-by-line parser for text/event-stream. Feed every line in order, including the
/// empty lines: an empty line ends an event.
public struct SSEParser: Sendable {
    private var event = "message"
    private var data: [String] = []

    public init() {}

    public mutating func feed(line raw: String) -> SSEEvent? {
        let line = raw.hasSuffix("\r") ? String(raw.dropLast()) : raw
        if line.isEmpty {
            defer {
                event = "message"
                data = []
            }
            return data.isEmpty ? nil : SSEEvent(event: event, data: data.joined(separator: "\n"))
        }
        if line.hasPrefix(":") { return nil }  // comment
        let field: Substring
        var value: Substring
        if let colon = line.firstIndex(of: ":") {
            field = line[..<colon]
            value = line[line.index(after: colon)...]
            if value.hasPrefix(" ") { value = value.dropFirst() }
        } else {
            field = Substring(line)
            value = ""
        }
        switch field {
        case "event": event = String(value)
        case "data": data.append(String(value))
        default: break
        }
        return nil
    }
}
