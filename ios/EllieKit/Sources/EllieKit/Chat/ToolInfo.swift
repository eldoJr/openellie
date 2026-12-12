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
        "calendar_list": .init(running: "Checking calendars", done: "Checked calendars", symbol: "calendar"),
        "calendar_events": .init(running: "Reading the calendar", done: "Read the calendar", symbol: "calendar"),
        "calendar_add_event": .init(running: "Adding an event", done: "Added an event", symbol: "calendar.badge.plus"),
        "calendar_delete_event": .init(running: "Deleting an event", done: "Deleted an event", symbol: "calendar.badge.minus"),
        "mail_list": .init(running: "Checking email", done: "Checked email", symbol: "envelope"),
        "mail_read": .init(running: "Reading an email", done: "Read an email", symbol: "envelope.open"),
        "mail_send": .init(running: "Sending an email", done: "Sent an email", symbol: "paperplane"),
        "apple_notes_search": .init(running: "Searching Notes", done: "Searched Notes", symbol: "note.text"),
        "apple_notes_read": .init(running: "Reading a note", done: "Read a note", symbol: "note.text"),
        "apple_notes_create": .init(running: "Creating a note", done: "Created a note", symbol: "note.text.badge.plus"),
        "apple_notes_append": .init(running: "Adding to a note", done: "Added to a note", symbol: "square.and.pencil"),
        "contacts_search": .init(running: "Looking up contacts", done: "Looked up contacts", symbol: "person.crop.circle"),
        "mac_list_apps": .init(running: "Checking apps", done: "Checked apps", symbol: "square.grid.2x2"),
        "mac_open_app": .init(running: "Opening an app", done: "Opened an app", symbol: "arrow.up.forward.app"),
        "mac_quit_app": .init(running: "Quitting an app", done: "Quit an app", symbol: "power"),
        "mac_list_folder": .init(running: "Looking in a folder", done: "Looked in a folder", symbol: "folder"),
        "mac_find_files": .init(running: "Finding files", done: "Found files", symbol: "magnifyingglass"),
        "mac_read_file": .init(running: "Reading a file on the Mac", done: "Read a file on the Mac", symbol: "doc.text"),
        "mac_create_folder": .init(running: "Creating a folder", done: "Created a folder", symbol: "folder.badge.plus"),
        "mac_move": .init(running: "Moving a file", done: "Moved a file", symbol: "folder.fill.badge.gearshape"),
        "mac_copy": .init(running: "Copying a file", done: "Copied a file", symbol: "doc.on.doc"),
        "mac_trash": .init(running: "Moving to the Trash", done: "Moved to the Trash", symbol: "trash"),
        "mac_list_windows": .init(running: "Checking windows", done: "Checked windows", symbol: "macwindow"),
        "mac_arrange_window": .init(running: "Arranging a window", done: "Arranged a window", symbol: "rectangle.split.2x1"),
        "mac_status": .init(running: "Checking the Mac", done: "Checked the Mac", symbol: "laptopcomputer"),
        "mac_set_volume": .init(running: "Changing the volume", done: "Changed the volume", symbol: "speaker.wave.2"),
        "mac_set_dark_mode": .init(running: "Changing the appearance", done: "Changed the appearance", symbol: "moon"),
        "mac_lock_screen": .init(running: "Locking the screen", done: "Locked the screen", symbol: "lock"),
        "mac_sleep_display": .init(running: "Turning the display off", done: "Turned the display off", symbol: "display"),
    ]
}
