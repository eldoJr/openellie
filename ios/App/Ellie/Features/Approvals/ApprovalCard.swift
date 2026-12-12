import EllieKit
import SwiftUI

/// Exactly what Ellie wants to do, as the brain stored it. Approving needs Face ID.
struct ApprovalCard: View {
    @Environment(AppModel.self) private var model
    @Environment(AppLock.self) private var lock
    let approval: Approval
    var outcome: ApprovalOutcome?
    @State private var message: String?

    private var info: ToolInfo { ToolInfo.of(approval.tool) }
    private var busy: Bool { model.approvals.answering.contains(approval.id) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: info.symbol)
                    .font(.footnote)
                    .frame(width: 24, height: 24)
                    .background(.quaternary, in: RoundedRectangle(cornerRadius: 6))
                Text(title).font(.subheadline.weight(.medium))
                Spacer()
                Text(approval.tool)
                    .font(.caption2.monospaced())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .overlay(Capsule().strokeBorder(.quaternary))
            }
            .padding(12)
            Divider()
            VStack(alignment: .leading, spacing: 10) {
                Text(verbatim: approval.description)
                    .font(.subheadline)
                    .fixedSize(horizontal: false, vertical: true)
                if !approval.detail.isEmpty {
                    ScrollView([.vertical, .horizontal]) {
                        Text(verbatim: approval.detail)
                            .font(.caption.monospaced())
                            .textSelection(.enabled)
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 220)
                    .fixedSize(horizontal: false, vertical: true)
                    .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
                    .accessibilityLabel("Full content of this action")
                }
                ForEach(Array(approval.warnings.enumerated()), id: \.offset) { _, warning in
                    Label {
                        Text(verbatim: warning)
                    } icon: {
                        Image(systemName: "exclamationmark.shield.fill").foregroundStyle(.red)
                    }
                    .font(.caption)
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
                }
                if approval.tainted {
                    Label {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("This request involves content from outside: a web page, search result, file or an earlier answer based on one. Approve only if this is what you asked for.")
                            if !approval.sources.isEmpty {
                                Text(verbatim: "Read before this: \(approval.sources.joined(separator: ", ")).")
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } icon: {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    }
                    .font(.caption)
                    .padding(10)
                    .background(.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
                }
            }
            .padding(12)
            Divider()
            footer.padding(.horizontal, 12).padding(.vertical, 8)
        }
        .background(.background, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.quaternary))
        .opacity(outcome == nil || outcome == .approved ? 1 : 0.7)
        .transition(.scale(scale: 0.97).combined(with: .opacity))
        .accessibilityElement(children: .contain)
    }

    private var title: String {
        switch outcome {
        case nil: "Approval needed"
        case .approved: "Approved"
        case .cancelled: "Cancelled"
        case .expired: "Expired"
        }
    }

    @ViewBuilder private var footer: some View {
        if let outcome {
            Label(
                outcome == .approved ? "You approved this." : "\(title). Nothing was done.",
                systemImage: outcome == .approved ? "checkmark" : "nosign"
            )
            .font(.caption)
            .foregroundStyle(outcome == .approved ? .green : .secondary)
            .frame(minHeight: 32)
        } else {
            HStack {
                TimelineView(.periodic(from: .now, by: 1)) { _ in
                    let left = model.approvals.secondsLeft(approval)
                    Label(left > 0 ? "Expires in \(left / 60):\(String(format: "%02d", left % 60))" : "Expiring…", systemImage: "clock")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("Cancel", role: .cancel) { Task { await answer(false) } }
                    .buttonStyle(.bordered)
                Button {
                    Task { await answer(true) }
                } label: {
                    if busy { ProgressView() } else { Text("Approve") }
                }
                .buttonStyle(.borderedProminent)
            }
            .controlSize(.small)
            .disabled(busy)
            if let message {
                Text(message).font(.caption).foregroundStyle(.red)
            }
        }
    }

    private func answer(_ approve: Bool) async {
        message = nil
        if approve, !(await lock.authorize("Approve: \(approval.description)")) {
            return
        }
        switch await model.approvals.decide(approval, approve: approve) {
        case .sent:
            UINotificationFeedbackGenerator().notificationOccurred(approve ? .success : .warning)
        case .expired:
            message = "This request has expired. Nothing was done."
        case .failed(let text):
            message = text.isEmpty ? "Could not send your answer." : text
        }
    }
}
