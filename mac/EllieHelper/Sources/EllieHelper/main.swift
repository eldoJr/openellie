// Ellie Helper: one command per run, JSON in and out.
//
//   Ellie Helper <command> <json>
//
// Commands: access, calendars, events, create-event, delete-event, contacts,
// mail-list, mail-read, mail-send, notes-search, notes-read, notes-create, notes-append.
// Output (stdout): {"ok": true, "result": ...} or {"ok": false, "error": "...", "code": "..."}.
// It reads calendars and contacts, and adds or deletes one event when the owner approved
// it, sends one email the owner approved (through the Mail app), and creates or adds to an
// Apple Note the owner approved. It never edits events or contacts, never deletes mail or notes, has no network code of its own, and keeps nothing between runs.

import Contacts
import EventKit
import Foundation

struct Failure: Error {
    let code: String
    let message: String
}

func emit(_ object: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data()
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    exit(0)
}

// Read-only after creation, and the helper runs one command at a time.
nonisolated(unsafe) let iso: ISO8601DateFormatter = {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime]
    return f
}()

func date(_ value: Any?, _ name: String) throws -> Date {
    guard let text = value as? String, let d = iso.date(from: text) else {
        throw Failure(code: "bad_input", message: "\(name) must be an ISO 8601 date with a time zone.")
    }
    return d
}

func text(_ value: Any?, max: Int) -> String? {
    guard let s = value as? String, !s.isEmpty else { return nil }
    return String(s.prefix(max))
}

// ----- permission -----

func calendarAccess(store: EKEventStore) async throws {
    switch EKEventStore.authorizationStatus(for: .event) {
    case .fullAccess: return
    case .notDetermined:
        if try await store.requestFullAccessToEvents() { return }
    default: break
    }
    throw Failure(
        code: "denied",
        message: "macOS has not given Ellie Helper access to your calendars. System Settings > Privacy & Security > Calendars > Ellie Helper: Full Access.")
}

func contactsAccess(store: CNContactStore) async throws {
    switch CNContactStore.authorizationStatus(for: .contacts) {
    case .authorized: return
    case .notDetermined:
        if try await store.requestAccess(for: .contacts) { return }
    default: break
    }
    throw Failure(
        code: "denied",
        message: "macOS has not given Ellie Helper access to your contacts. System Settings > Privacy & Security > Contacts > Ellie Helper.")
}

// ----- commands -----

func calendarInfo(_ c: EKCalendar) -> [String: Any] {
    [
        "id": c.calendarIdentifier,
        "title": c.title,
        "account": c.source?.title ?? "",
        "writable": c.allowsContentModifications,
    ]
}

func eventInfo(_ e: EKEvent) -> [String: Any] {
    var info: [String: Any] = [
        "title": e.title ?? "(no title)",
        "start": iso.string(from: e.startDate),
        "end": iso.string(from: e.endDate),
        "all_day": e.isAllDay,
        "calendar": e.calendar?.title ?? "",
        "id": e.eventIdentifier ?? "",
        "writable": e.calendar?.allowsContentModifications ?? false,
    ]
    if let location = e.location, !location.isEmpty { info["location"] = String(location.prefix(200)) }
    if let notes = e.notes, !notes.isEmpty { info["notes"] = String(notes.prefix(500)) }
    if let attendees = e.attendees, !attendees.isEmpty {
        info["attendees"] = attendees.prefix(20).map { $0.name ?? $0.url.absoluteString.replacingOccurrences(of: "mailto:", with: "") }
    }
    return info
}

func run(_ command: String, _ args: [String: Any]) async throws -> Any {
    switch command {
    case "access":
        return [
            "calendars": String(describing: EKEventStore.authorizationStatus(for: .event).rawValue),
            "contacts": String(describing: CNContactStore.authorizationStatus(for: .contacts).rawValue),
        ]

    case "calendars":
        let store = EKEventStore()
        try await calendarAccess(store: store)
        return store.calendars(for: .event).map(calendarInfo)

    case "events":
        let store = EKEventStore()
        try await calendarAccess(store: store)
        let start = try date(args["start"], "start")
        let end = try date(args["end"], "end")
        guard end > start, end.timeIntervalSince(start) <= 400 * 86_400 else {
            throw Failure(code: "bad_input", message: "The range must be forward and at most 400 days.")
        }
        let query = (args["query"] as? String)?.lowercased() ?? ""
        let limit = min(max(args["limit"] as? Int ?? 50, 1), 200)
        let predicate = store.predicateForEvents(withStart: start, end: end, calendars: nil)
        let events = store.events(matching: predicate)
            .sorted { $0.startDate < $1.startDate }
            .filter { e in
                query.isEmpty
                    || (e.title ?? "").lowercased().contains(query)
                    || (e.location ?? "").lowercased().contains(query)
                    || (e.notes ?? "").lowercased().contains(query)
            }
        return ["events": events.prefix(limit).map(eventInfo), "total": events.count]

    case "create-event":
        let store = EKEventStore()
        try await calendarAccess(store: store)
        guard let title = text(args["title"], max: 200) else {
            throw Failure(code: "bad_input", message: "An event needs a title.")
        }
        let start = try date(args["start"], "start")
        let end = try date(args["end"], "end")
        guard end > start else { throw Failure(code: "bad_input", message: "The event must end after it starts.") }
        let calendar: EKCalendar
        if let id = args["calendar_id"] as? String, !id.isEmpty {
            guard let found = store.calendar(withIdentifier: id) else {
                throw Failure(code: "bad_input", message: "That calendar was not found.")
            }
            calendar = found
        } else if let def = store.defaultCalendarForNewEvents {
            calendar = def
        } else {
            throw Failure(code: "bad_input", message: "There is no default calendar. Name one.")
        }
        guard calendar.allowsContentModifications else {
            throw Failure(code: "bad_input", message: "The calendar \(calendar.title) is read-only.")
        }
        let event = EKEvent(eventStore: store)
        event.calendar = calendar
        event.title = title
        event.startDate = start
        event.endDate = end
        event.isAllDay = args["all_day"] as? Bool ?? false
        event.location = text(args["location"], max: 200)
        event.notes = text(args["notes"], max: 2000)
        try store.save(event, span: .thisEvent, commit: true)
        return eventInfo(event)

    case "delete-event":
        // Deletes one occurrence, and only if id, title and start all match what the owner
        // approved, so the approval text and the deleted event cannot differ.
        let store = EKEventStore()
        try await calendarAccess(store: store)
        guard let id = text(args["id"], max: 500), let title = args["title"] as? String else {
            throw Failure(code: "bad_input", message: "Deleting needs the event's id and title.")
        }
        let start = try date(args["start"], "start")
        let window = store.predicateForEvents(
            withStart: start.addingTimeInterval(-60), end: start.addingTimeInterval(60), calendars: nil)
        guard let event = store.events(matching: window).first(where: {
            $0.eventIdentifier == id && abs($0.startDate.timeIntervalSince(start)) < 60
        }) else {
            throw Failure(code: "not_found", message: "That event was not found at that time. It may have moved or been deleted.")
        }
        guard (event.title ?? "") == title else {
            throw Failure(code: "mismatch", message: "That event's title has changed, so nothing was deleted. Read the calendar again.")
        }
        guard event.calendar?.allowsContentModifications ?? false else {
            throw Failure(code: "bad_input", message: "That event is in a read-only calendar.")
        }
        let info = eventInfo(event)
        try store.remove(event, span: .thisEvent, commit: true)
        return info

    case "contacts":
        let store = CNContactStore()
        try await contactsAccess(store: store)
        guard let query = text(args["query"], max: 100), query.count >= 2 else {
            throw Failure(code: "bad_input", message: "Search contacts with at least two letters.")
        }
        let keys: [CNKeyDescriptor] = [
            CNContactFormatter.descriptorForRequiredKeys(for: .fullName),
            CNContactOrganizationNameKey as CNKeyDescriptor,
            CNContactEmailAddressesKey as CNKeyDescriptor,
            CNContactPhoneNumbersKey as CNKeyDescriptor,
            CNContactBirthdayKey as CNKeyDescriptor,
        ]
        let found = try store.unifiedContacts(matching: CNContact.predicateForContacts(matchingName: query), keysToFetch: keys)
        let limit = min(max(args["limit"] as? Int ?? 10, 1), 50)
        return found.prefix(limit).map { c -> [String: Any] in
            var info: [String: Any] = ["name": CNContactFormatter.string(from: c, style: .fullName) ?? c.organizationName]
            if !c.organizationName.isEmpty { info["organization"] = c.organizationName }
            let emails = c.emailAddresses.map { $0.value as String }
            if !emails.isEmpty { info["emails"] = Array(emails.prefix(5)) }
            let phones = c.phoneNumbers.map { $0.value.stringValue }
            if !phones.isEmpty { info["phones"] = Array(phones.prefix(5)) }
            if let b = c.birthday, let m = b.month, let d = b.day {
                info["birthday"] = b.year.map { String(format: "%04d-%02d-%02d", $0, m, d) } ?? String(format: "--%02d-%02d", m, d)
            }
            return info
        }

    case "mail-list", "mail-read", "mail-send":
        return try mail(command, args)

    case "notes-search", "notes-read", "notes-create", "notes-append":
        return try appleNotes(command, args)

    default:
        throw Failure(code: "bad_input", message: "Unknown command \(command).")
    }
}


// ----- Mail (through the Mail app, which holds the Google account) -----
// The scripts are fixed text; every value is passed as an argument (`on run argv`).
// osascript runs as this helper's child, so macOS asks "Ellie Helper wants to control Mail".

let fieldSep = "\u{1F}"
let recordSep = "\u{1E}"

func osascript(_ lines: [String], _ args: [String]) throws -> String {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    process.arguments = lines.flatMap { ["-e", $0] } + args
    let out = Pipe()
    let err = Pipe()
    process.standardOutput = out
    process.standardError = err
    try process.run()
    let data = out.fileHandleForReading.readDataToEndOfFile()
    let errData = err.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    let errText = String(decoding: errData, as: UTF8.self)
    if process.terminationStatus != 0 {
        if errText.contains("-1743") {
            let app = lines.contains { $0.contains("\"Notes\"") } ? "Notes" : "Mail"
            throw Failure(
                code: "denied",
                message: "macOS has not allowed Ellie Helper to control \(app). System Settings > Privacy & Security > Automation > Ellie Helper: turn on \(app).")
        }
        throw Failure(code: "failed", message: "Mail did not answer: \(errText.split(separator: "\n").last ?? "unknown error")")
    }
    return String(decoding: data, as: UTF8.self)
}

let listScript = [
    "on run argv",
    "set cutoff to (current date) - ((item 1 of argv) as integer) * days",
    "set onlyUnread to (item 2 of argv) is \"true\"",
    "set maxCount to (item 3 of argv) as integer",
    "set fs to character id 31",
    "set rs to character id 30",
    "set out to \"\"",
    "set n to 0",
    "tell application \"Mail\"",
    "set msgs to (messages of inbox whose date received > cutoff)",
    "repeat with m in msgs",
    "if n ≥ maxCount then exit repeat",
    "if (not onlyUnread) or (read status of m is false) then",
    "set out to out & (id of m) & fs & ((date received of m) as «class isot» as string) & fs & (sender of m) & fs & (subject of m) & fs & (read status of m) & rs",
    "set n to n + 1",
    "end if",
    "end repeat",
    "end tell",
    "return out",
    "end run",
]

let readScript = [
    "on run argv",
    "set fs to character id 31",
    "tell application \"Mail\"",
    "set m to first message of inbox whose id is ((item 1 of argv) as integer)",
    "set toList to \"\"",
    "repeat with r in (to recipients of m)",
    "set toList to toList & (address of r) & \", \"",
    "end repeat",
    "return (sender of m) & fs & toList & fs & (subject of m) & fs & ((date received of m) as «class isot» as string) & fs & (content of m)",
    "end tell",
    "end run",
]

let sendScript = [
    "on run argv",
    "tell application \"Mail\"",
    "set m to make new outgoing message with properties {subject:(item 1 of argv), content:(item 2 of argv), visible:false}",
    "tell m",
    "repeat with a in (paragraphs of (item 3 of argv))",
    "if (a as string) is not \"\" then make new to recipient at end of to recipients with properties {address:(a as string)}",
    "end repeat",
    "repeat with a in (paragraphs of (item 4 of argv))",
    "if (a as string) is not \"\" then make new cc recipient at end of cc recipients with properties {address:(a as string)}",
    "end repeat",
    "end tell",
    "send m",
    "end tell",
    "return \"sent\"",
    "end run",
]

func addresses(_ value: Any?, _ name: String, required: Bool) throws -> [String] {
    let list = (value as? [String]) ?? []
    let pattern = #/^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/#
    for a in list where (try? pattern.wholeMatch(in: a)) == nil {
        throw Failure(code: "bad_input", message: "\(a) is not a plain email address.")
    }
    if required && list.isEmpty { throw Failure(code: "bad_input", message: "Give at least one \(name) address.") }
    if list.count > 10 { throw Failure(code: "bad_input", message: "At most 10 \(name) addresses.") }
    return list
}

func mail(_ command: String, _ args: [String: Any]) throws -> Any {
    switch command {
    case "mail-list":
        let days = min(max(args["days"] as? Int ?? 3, 1), 30)
        let limit = min(max(args["limit"] as? Int ?? 20, 1), 50)
        let unread = (args["unread_only"] as? Bool ?? false) ? "true" : "false"
        let raw = try osascript(listScript, [String(days), unread, String(limit)])
        return raw.components(separatedBy: recordSep).compactMap { record -> [String: Any]? in
            let f = record.components(separatedBy: fieldSep)
            guard f.count == 5 else { return nil }
            return ["id": f[0], "date": f[1], "from": f[2], "subject": f[3], "read": f[4] == "true"]
        }
    case "mail-read":
        guard let id = args["id"] as? String, Int(id) != nil else {
            throw Failure(code: "bad_input", message: "Give the message id from the list.")
        }
        let f = try osascript(readScript, [id]).components(separatedBy: fieldSep)
        guard f.count >= 5 else { throw Failure(code: "not_found", message: "That message was not found in the inbox.") }
        return [
            "from": f[0], "to": f[1].trimmingCharacters(in: CharacterSet(charactersIn: ", ")),
            "subject": f[2], "date": f[3],
            "body": String(f[4...].joined(separator: fieldSep).prefix(20_000)),
        ]
    case "mail-send":
        guard let subject = text(args["subject"], max: 300), let body = args["body"] as? String else {
            throw Failure(code: "bad_input", message: "An email needs a subject and a body.")
        }
        let to = try addresses(args["to"], "To", required: true)
        let cc = try addresses(args["cc"], "Cc", required: false)
        _ = try osascript(sendScript, [subject, String(body.prefix(10_000)), to.joined(separator: "\n"), cc.joined(separator: "\n")])
        return ["to": to, "cc": cc, "subject": subject]
    default:
        throw Failure(code: "bad_input", message: "Unknown command \(command).")
    }
}


// ----- Apple Notes (through the Notes app) -----

let notesSearchScript = [
    "on run argv",
    "set q to item 1 of argv",
    "set fs to character id 31",
    "set rs to character id 30",
    "set out to \"\"",
    "tell application \"Notes\"",
    "if q is \"\" then",
    "set found to notes",
    "else",
    "set found to (notes whose name contains q) & (notes whose plaintext contains q)",
    "end if",
    "repeat with nt in found",
    "set out to out & (id of nt) & fs & (name of nt) & fs & ((modification date of nt) as «class isot» as string) & fs & (name of container of nt) & rs",
    "end repeat",
    "end tell",
    "return out",
    "end run",
]

let notesReadScript = [
    "on run argv",
    "set fs to character id 31",
    "tell application \"Notes\"",
    "set nt to note id (item 1 of argv)",
    "if password protected of nt then return \"locked\"",
    "return (name of nt) & fs & ((modification date of nt) as «class isot» as string) & fs & (name of container of nt) & fs & (plaintext of nt)",
    "end tell",
    "end run",
]

let notesCreateScript = [
    "on run argv",
    "tell application \"Notes\"",
    "if (item 2 of argv) is \"\" then",
    "set nt to make new note with properties {body:(item 1 of argv)}",
    "else",
    "set nt to make new note at folder (item 2 of argv) with properties {body:(item 1 of argv)}",
    "end if",
    "return (id of nt) & (character id 31) & (name of container of nt)",
    "end tell",
    "end run",
]

let notesAppendScript = [
    "on run argv",
    "tell application \"Notes\"",
    "set nt to note id (item 1 of argv)",
    "if password protected of nt then return \"locked\"",
    "if (name of nt) is not (item 2 of argv) then return \"mismatch\"",
    "set body of nt to (body of nt) & (item 3 of argv)",
    "return \"ok\"",
    "end tell",
    "end run",
]

/// Plain text as Notes HTML: escaped, one <div> per line.
func notesHTML(_ text: String) -> String {
    text.components(separatedBy: "\n").map { line -> String in
        let escaped = line
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        return "<div>\(escaped.isEmpty ? "<br>" : escaped)</div>"
    }.joined()
}

func noteID(_ value: Any?) throws -> String {
    guard let id = value as? String, id.hasPrefix("x-coredata://"), id.count < 300,
        !id.contains("\n")
    else { throw Failure(code: "bad_input", message: "Give the note id from the search.") }
    return id
}

func appleNotes(_ command: String, _ args: [String: Any]) throws -> Any {
    switch command {
    case "notes-search":
        let query = text(args["query"], max: 100) ?? ""
        let raw = try osascript(notesSearchScript, [query])
        var seen = Set<String>()
        return raw.components(separatedBy: recordSep).compactMap { record -> [String: Any]? in
            let f = record.components(separatedBy: fieldSep)
            guard f.count == 4, !seen.contains(f[0]), f[3] != "Recently Deleted" else { return nil }
            seen.insert(f[0])
            return ["id": f[0], "title": f[1], "modified": f[2], "folder": f[3]]
        }
    case "notes-read":
        let out = try osascript(notesReadScript, [try noteID(args["id"])])
        if out.trimmingCharacters(in: .whitespacesAndNewlines) == "locked" {
            throw Failure(code: "locked", message: "That note is locked with a password, so I cannot read it.")
        }
        let f = out.components(separatedBy: fieldSep)
        guard f.count >= 4 else { throw Failure(code: "not_found", message: "That note was not found.") }
        return ["title": f[0], "modified": f[1], "folder": f[2], "text": String(f[3...].joined(separator: fieldSep).prefix(20_000))]
    case "notes-create":
        guard let title = text(args["title"], max: 200) else {
            throw Failure(code: "bad_input", message: "A note needs a title.")
        }
        let body = (args["body"] as? String) ?? ""
        let folder = text(args["folder"], max: 100) ?? ""
        let html = "<div><b>\(notesHTML(title).dropFirst(5).dropLast(6))</b></div>" + notesHTML(body)
        let f = try osascript(notesCreateScript, [html, folder]).components(separatedBy: fieldSep)
        return ["id": f[0].trimmingCharacters(in: .whitespacesAndNewlines), "folder": f.count > 1 ? f[1].trimmingCharacters(in: .whitespacesAndNewlines) : ""]
    case "notes-append":
        guard let title = args["title"] as? String, let addition = args["text"] as? String, !addition.isEmpty else {
            throw Failure(code: "bad_input", message: "Adding to a note needs its title and the text to add.")
        }
        let out = try osascript(notesAppendScript, [try noteID(args["id"]), title, notesHTML(addition)])
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if out == "locked" { throw Failure(code: "locked", message: "That note is locked with a password.") }
        if out == "mismatch" {
            throw Failure(code: "mismatch", message: "That note's title has changed, so nothing was added. Search again.")
        }
        return ["title": title]
    default:
        throw Failure(code: "bad_input", message: "Unknown command \(command).")
    }
}

// ----- entry -----

let argv = CommandLine.arguments
guard argv.count >= 2 else { emit(["ok": false, "code": "bad_input", "error": "No command."]) }
let command = argv[1]
let rawInput = argv.count >= 3 ? argv[2] : "{}"
Task {
    guard let data = rawInput.data(using: .utf8),
        let input = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    else { emit(["ok": false, "code": "bad_input", "error": "Arguments must be a JSON object."]) }
    do {
        emit(["ok": true, "result": try await run(command, input)])
    } catch let failure as Failure {
        emit(["ok": false, "code": failure.code, "error": failure.message])
    } catch {
        emit(["ok": false, "code": "failed", "error": "The helper failed: \(error.localizedDescription)"])
    }
}
RunLoop.main.run()
