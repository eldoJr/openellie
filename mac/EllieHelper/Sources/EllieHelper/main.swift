// Ellie Helper: one command per run, JSON in and out.
//
//   Ellie Helper <command> <json>
//
// Commands: access, calendars, events, create-event, delete-event, contacts.
// Output (stdout): {"ok": true, "result": ...} or {"ok": false, "error": "...", "code": "..."}.
// It reads calendars and contacts, and adds or deletes one event when the owner approved
// it. It never edits events or contacts, has no network code, and keeps nothing between runs.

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
