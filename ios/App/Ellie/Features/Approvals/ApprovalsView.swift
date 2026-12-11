import EllieKit
import SwiftUI

struct ApprovalsView: View {
    @Environment(AppModel.self) private var model
    @State private var error: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Things Ellie wants to do. Unanswered requests expire after two minutes, and Telegram requests are answered in Telegram.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    if model.approvals.items.isEmpty {
                        ContentUnavailableView(
                            "Nothing is waiting", systemImage: "checkmark.shield",
                            description: Text("When Ellie needs your OK, it shows up here and in the chat."))
                            .padding(.top, 40)
                    } else {
                        ForEach(model.approvals.items) { approval in
                            ApprovalCard(approval: approval)
                        }
                    }
                    if let error {
                        Text(error).font(.footnote).foregroundStyle(.red)
                    }
                }
                .padding(16)
                .animation(.smooth(duration: 0.25), value: model.approvals.items)
            }
            .navigationTitle("Approvals")
            .refreshable { await refresh() }
        }
    }

    private func refresh() async {
        do {
            try await model.approvals.refresh()
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}
