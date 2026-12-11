import SwiftUI

/// Reply text with light formatting: paragraphs, **bold**, `code` and code blocks.
/// Links are shown as plain text, never as tappable links: a web page Ellie read could
/// have planted one.
struct ReplyText: View {
    let text: String
    var streaming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            let blocks = Self.blocks(text)
            ForEach(Array(blocks.enumerated()), id: \.offset) { index, block in
                switch block {
                case .prose(let prose):
                    (Self.inline(prose) + (streaming && index == blocks.count - 1 ? caret : Text(verbatim: "")))
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                case .code(let lang, let code):
                    CodeBlock(lang: lang, code: code)
                }
            }
            if text.isEmpty && streaming {
                Text("Thinking…").foregroundStyle(.secondary)
            }
        }
        .font(.body)
    }

    private var caret: Text { Text(" ▍").foregroundStyle(.secondary) }

    enum Block: Equatable {
        case prose(String)
        case code(lang: String, code: String)
    }

    /// Split out ``` fences. An unclosed fence (still streaming) shows as code so far.
    static func blocks(_ text: String) -> [Block] {
        var blocks: [Block] = []
        var prose: [String] = []
        var code: [String]?
        var lang = ""
        func flushProse() {
            let joined = prose.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !joined.isEmpty { blocks.append(.prose(joined)) }
            prose = []
        }
        for line in text.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("```") {
                if let open = code {
                    blocks.append(.code(lang: lang, code: open.joined(separator: "\n")))
                    code = nil
                } else {
                    flushProse()
                    lang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                    code = []
                }
            } else if code != nil {
                code?.append(line)
            } else {
                prose.append(line)
            }
        }
        if let open = code {
            blocks.append(.code(lang: lang, code: open.joined(separator: "\n")))
        } else {
            flushProse()
        }
        return blocks
    }

    /// Inline Markdown only (bold, italics, code), with links removed.
    static func inline(_ text: String) -> Text {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace, failurePolicy: .returnPartiallyParsedIfPossible)
        guard var attributed = try? AttributedString(markdown: text, options: options) else {
            return Text(verbatim: text)
        }
        for run in attributed.runs where run.link != nil {
            attributed[run.range].link = nil
        }
        return Text(attributed)
    }
}

struct CodeBlock: View {
    let lang: String
    let code: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(lang.isEmpty ? "text" : lang)
                    .font(.caption.monospaced())
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                } label: {
                    Image(systemName: "doc.on.doc").font(.caption)
                }
                .accessibilityLabel("Copy code")
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            Divider()
            ScrollView(.horizontal) {
                Text(verbatim: code)
                    .font(.footnote.monospaced())
                    .textSelection(.enabled)
                    .padding(10)
            }
        }
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(.quaternary))
    }
}
