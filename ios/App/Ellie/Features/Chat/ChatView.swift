import EllieKit
import SwiftUI

struct ChatView: View {
    @Environment(AppModel.self) private var model
    @AppStorage("speakReplies") private var speakReplies = false
    @State private var draft = ""
    @State private var speech = SpeechInput()
    @State private var speaker = Speaker()
    @State private var confirmingNew = false
    @FocusState private var composerFocused: Bool

    private var chat: Conversation { model.conversation }

    var body: some View {
        NavigationStack {
            ScrollView {
                if chat.items.isEmpty {
                    EmptyChat { draft = $0; composerFocused = true }
                        .padding(.top, 80)
                } else {
                    LazyVStack(alignment: .leading, spacing: 18) {
                        ForEach(chat.items) { item in
                            MessageRow(item: item)
                                .id(item.id)
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                    .animation(.smooth(duration: 0.25), value: chat.items.count)
                }
            }
            .defaultScrollAnchor(.bottom)
            .scrollDismissesKeyboard(.interactively)
            .safeAreaInset(edge: .bottom) { composer }
            .navigationTitle("Ellie")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        confirmingNew = true
                    } label: {
                        Image(systemName: "square.and.pencil")
                    }
                    .accessibilityLabel("New chat")
                    .disabled(chat.streaming || chat.items.isEmpty)
                }
                ToolbarItem(placement: .topBarLeading) { ConnectionDot() }
            }
            .confirmationDialog("Start a new chat?", isPresented: $confirmingNew, titleVisibility: .visible) {
                Button("New chat", role: .destructive) { Task { await chat.newConversation() } }
            } message: {
                Text("This clears the conversation here and in the web UI on your Mac.")
            }
            .task { await chat.load() }
            .refreshable { await chat.load(force: true) }
            .onChange(of: chat.lastFinishedReply) { _, reply in
                if speakReplies, let reply, !reply.text.isEmpty { speaker.say(reply.text) }
            }
            .onChange(of: speech.transcript) { _, text in
                if speech.isRecording { draft = text }
            }
        }
    }

    private var composer: some View {
        VStack(spacing: 6) {
            if let error = chat.error ?? speech.error {
                Label(error, systemImage: "exclamationmark.triangle")
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Message Ellie", text: $draft, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($composerFocused)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(.background, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(.quaternary))
                if chat.streaming {
                    RoundButton(symbol: "stop.fill", label: "Stop", prominent: false) { chat.stop() }
                } else if draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || speech.isRecording {
                    RoundButton(
                        symbol: speech.isRecording ? "stop.circle.fill" : "mic.fill",
                        label: speech.isRecording ? "Stop dictation" : "Dictate",
                        prominent: speech.isRecording
                    ) {
                        Task { speech.isRecording ? speech.stop() : await speech.start() }
                    }
                    .symbolEffect(.pulse, isActive: speech.isRecording)
                } else {
                    RoundButton(symbol: "arrow.up", label: "Send", prominent: true) { send() }
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.top, 8)
        .padding(.bottom, 8)
        .background(.bar)
        .animation(.smooth(duration: 0.2), value: chat.streaming)
        .animation(.smooth(duration: 0.2), value: chat.error)
    }

    private func send() {
        speaker.stop()
        chat.send(draft)
        draft = ""
    }
}

private struct RoundButton: View {
    let symbol: String
    let label: String
    let prominent: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 15, weight: .semibold))
                .frame(width: 36, height: 36)
                .foregroundStyle(prominent ? Color.white : Color.primary)
                .background(prominent ? AnyShapeStyle(Color.brand) : AnyShapeStyle(.quaternary), in: Circle())
                .contentTransition(.symbolEffect(.replace))
        }
        .accessibilityLabel(label)
    }
}

private struct MessageRow: View {
    let item: ChatItem

    var body: some View {
        switch item.role {
        case .user:
            HStack {
                Spacer(minLength: 48)
                Text(verbatim: item.text)
                    .textSelection(.enabled)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(.quaternary.opacity(0.7), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                    .accessibilityLabel("You said: \(item.text)")
            }
            .transition(.move(edge: .bottom).combined(with: .opacity))
        case .assistant:
            HStack(alignment: .top, spacing: 10) {
                BrandMark(size: 24).padding(.top, 2)
                VStack(alignment: .leading, spacing: 10) {
                    if item.parts.isEmpty && item.streaming {
                        Text("Thinking…").foregroundStyle(.secondary)
                            .phaseAnimator([0.4, 1]) { view, value in view.opacity(value) }
                    }
                    ForEach(Array(item.parts.enumerated()), id: \.offset) { index, part in
                        switch part {
                        case .text(let text):
                            ReplyText(text: text, streaming: item.streaming && index == item.parts.count - 1)
                        case .tool(let name, let phase):
                            ToolLine(name: name, phase: phase)
                        case .approval(let approval, let outcome):
                            ApprovalCard(approval: approval, outcome: outcome)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .accessibilityElement(children: .contain)
        }
    }
}

private struct ToolLine: View {
    let name: String
    let phase: ToolPhase

    var body: some View {
        let info = ToolInfo.of(name)
        HStack(spacing: 6) {
            if phase == .start {
                ProgressView().controlSize(.mini)
            } else {
                Image(systemName: phase == .error ? "exclamationmark.circle" : phase == .declined ? "nosign" : info.symbol)
            }
            Text(info.label(phase))
        }
        .font(.footnote)
        .foregroundStyle(phase == .error ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
        .transition(.opacity)
    }
}

private struct EmptyChat: View {
    let pick: (String) -> Void
    private let suggestions = [
        "Search the web for today’s top tech news",
        "What did I tell you about my dentist?",
        "Write a shopping list to list.txt",
        "Work out 18% of 2,450 exactly",
    ]

    var body: some View {
        VStack(spacing: 12) {
            BrandMark(size: 44)
            Text("How can I help?").font(.title3.weight(.semibold))
            Text("Ellie asks you before she writes, saves or runs anything.")
                .font(.footnote).foregroundStyle(.secondary)
            VStack(spacing: 8) {
                ForEach(suggestions, id: \.self) { s in
                    Button { pick(s) } label: {
                        Text(s).font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 12).padding(.vertical, 10)
                            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.quaternary))
                    }
                    .foregroundStyle(.primary)
                }
            }
            .padding(.top, 12)
        }
        .padding(.horizontal, 24)
    }
}

/// A small dot in the toolbar: green when the Mac answers.
private struct ConnectionDot: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let (color, text): (Color, String) =
            switch model.connection {
            case .online: (.green, "Connected to your Mac")
            case .checking: (.gray, "Checking the connection")
            case .unreachable(let why): (.orange, why)
            case .unpaired: (.red, "This phone was removed on the Mac. Pair it again in Settings.")
            }
        Circle().fill(color).frame(width: 8, height: 8)
            .accessibilityLabel(text)
            .help(text)
    }
}
