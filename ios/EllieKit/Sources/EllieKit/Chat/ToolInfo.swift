/// Plain words and an SF Symbol for each tool, matching the web UI.
public struct ToolInfo: Sendable, Equatable {
    public let running: String
    public let done: String
    public let symbol: String

    public static func of(_ name: String) -> ToolInfo {
        table[name] ?? ToolInfo(running: "Using \(name)", done: "Used \(name)", symbol: "wrench")
    }

    public func label(_ phase: ToolPhase) -> String {
        switch phase {
        case .start: running
        case .ok: done
        case .error: "\(running): failed"
        case .declined: "\(running): not approved"
        }
    }

    private static let table: [String: ToolInfo] = [
        "web_search": .init(running: "Searching the web", done: "Searched the web", symbol: "magnifyingglass"),
        "web_fetch": .init(running: "Reading a web page", done: "Read a web page", symbol: "globe"),
        "read_file": .init(running: "Reading a file", done: "Read a file", symbol: "doc.text"),
        "list_files": .init(running: "Listing files", done: "Listed files", symbol: "folder"),
        "write_file": .init(running: "Writing a file", done: "Wrote a file", symbol: "square.and.pencil"),
        "remember": .init(running: "Saving a note", done: "Saved a note", symbol: "bookmark"),
        "search_memory": .init(
            running: "Searching earlier conversations", done: "Searched earlier conversations",
            symbol: "clock.arrow.circlepath"),
        "calculate": .init(running: "Calculating", done: "Calculated", symbol: "function"),
        "get_current_time": .init(running: "Checking the time", done: "Checked the time", symbol: "clock"),
        "run_python": .init(running: "Running Python", done: "Ran Python", symbol: "terminal"),
    ]
}
