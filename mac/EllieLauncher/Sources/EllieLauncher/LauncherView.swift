import EllieKit
import SwiftUI

let coral = Color(red: 0.91, green: 0.33, blue: 0.23)

struct LauncherView: View {
    @Environment(LauncherModel.self) private var model
    @State private var draft = ""
    @FocusState private var focused: Bool
    let close: () -> Void

    private var chat: Conversation { model.conversation }
    /// The last few turns: enough context, still a small panel.
    private var recent: [ChatItem] { Array(chat.items.suffix(6)) }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(coral.gradient)
                    .frame(width: 24, height: 24)
                    .overlay(Text("e").font(.system(size: 15, weight: .bold, design: .rounded)).foregroundStyle(.white).offset(y: -1))
                    .accessibilityHidden(true)
                TextField("Ask Ellie", text: $draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.system(size: 18))
                    .lineLimit(1...4)
                    .focused($focused)
                    .onSubmit(send)
                    .disabled(model.state != .ready)
                if chat.streaming {
                    Button { chat.stop() } label: { Image(systemName: "stop.circle.fill").font(.title2) }
                        .buttonStyle(.plain).foregroundStyle(.secondary).help("Stop")
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 14)

            if case .offline(let why) = model.state {
                Divider()
                Label(why, systemImage: "bolt.horizontal.circle").font(.callout).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            } else if !recent.isEmpty || chat.error != nil {
                Divider()
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            ForEach(recent) { item in Row(item: item).id(item.id) }
                            if let error = chat.error {
                                Label(error, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.red)
                            }
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 460)
                    .onChange(of: chat.items.last?.text) { _, _ in
                        if let last = chat.items.last { proxy.scrollTo(last.id, anchor: .bottom) }
                    }
                }
            }

            Divider()
            HStack(spacing: 12) {
                Text(model.approvals.count > 0 ? "\(model.approvals.count) waiting for approval" : "⌥Space to open or close · Esc to hide")
                Spacer()
                Button("New chat") { Task { await chat.newConversation() } }
                    .buttonStyle(.link).disabled(chat.streaming || chat.items.isEmpty)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
        .frame(width: 680)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.quaternary))
        .onExitCommand(perform: close)
        .onAppear { focused = true }
        .animation(.smooth(duration: 0.2), value: chat.items.count)
    }

    private func send() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !chat.streaming else { return }
        chat.send(text)
        draft = ""
    }
}

private struct Row: View {
    let item: ChatItem

    var body: some View {
        switch item.role {
        case .user:
            Text(verbatim: item.text)
                .font(.callout).foregroundStyle(.secondary)
                .textSelection(.enabled)
        case .assistant:
            VStack(alignment: .leading, spacing: 8) {
                if item.parts.isEmpty && item.streaming {
                    Text("Thinking…").foregroundStyle(.secondary)
                }
                ForEach(Array(item.parts.enumerated()), id: \.offset) { _, part in
                    switch part {
                    case .text(let text):
                        Text(Self.inline(text)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    case .tool(let name, let phase):
                        Label(ToolInfo.of(name).label(phase), systemImage: phase == .start ? "circle.dotted" : ToolInfo.of(name).symbol)
                            .font(.caption).foregroundStyle(phase == .error ? .red : .secondary)
                    case .approval(let approval, let outcome):
                        ApprovalBox(approval: approval, outcome: outcome)
                    }
                }
            }
        }
    }

    /// Inline Markdown only, with links shown as text: a page Ellie read could plant one.
    static func inline(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace, failurePolicy: .returnPartiallyParsedIfPossible)
        guard var value = try? AttributedString(markdown: text, options: options) else { return AttributedString(text) }
        for run in value.runs where run.link != nil { value[run.range].link = nil }
        return value
    }
}

private struct ApprovalBox: View {
    @Environment(LauncherModel.self) private var model
    let approval: Approval
    let outcome: ApprovalOutcome?
    @State private var message: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: ToolInfo.of(approval.tool).symbol)
                Text(outcome == nil ? "Approval needed" : outcome == .approved ? "Approved" : "Not done")
                    .font(.callout.weight(.semibold))
                Spacer()
                Text(approval.tool).font(.caption.monospaced()).foregroundStyle(.secondary)
            }
            Text(verbatim: approval.description).font(.callout)
            if !approval.detail.isEmpty {
                ScrollView {
                    Text(verbatim: approval.detail).font(.caption.monospaced()).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 160)
                .padding(8)
                .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 6))
            }
            ForEach(approval.warnings, id: \.self) { warning in
                Label(warning, systemImage: "exclamationmark.shield.fill").font(.caption).foregroundStyle(.red)
            }
            if approval.tainted {
                Label(
                    "This involves outside content" + (approval.sources.isEmpty ? "" : ": \(approval.sources.joined(separator: ", "))")
                        + ". Approve only if it is what you asked for.",
                    systemImage: "exclamationmark.triangle.fill"
                )
                .font(.caption).foregroundStyle(.orange)
            }
            if outcome == nil {
                HStack {
                    TimelineView(.periodic(from: .now, by: 1)) { _ in
                        Text("Expires in \(model.approvals.secondsLeft(approval))s").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Cancel") { Task { await answer(false) } }
                    Button("Approve") { Task { await answer(true) } }
                        .keyboardShortcut(.defaultAction)
                }
                .disabled(model.approvals.answering.contains(approval.id))
            }
            if let message { Text(message).font(.caption).foregroundStyle(.red) }
        }
        .padding(12)
        .background(.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(.quaternary))
    }

    private func answer(_ approve: Bool) async {
        message = nil
        if approve, !(await model.authorize("approve: \(approval.description)")) { return }
        switch await model.approvals.decide(approval, approve: approve) {
        case .sent: break
        case .expired: message = "This request has expired. Nothing was done."
        case .failed(let text): message = text.isEmpty ? "Could not send your answer." : text
        }
    }
}
