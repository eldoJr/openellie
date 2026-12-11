import EllieKit
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(AppLock.self) private var lock
    @AppStorage("faceIDLock") private var faceIDLock = true
    @AppStorage("speakReplies") private var speakReplies = false
    @State private var status: BrainStatus?
    @State private var confirmingForget = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Your Mac") {
                    LabeledContent("Address", value: model.credentials?.serverURL.host() ?? "-")
                    LabeledContent("Connection", value: connectionText)
                    if let status {
                        LabeledContent("Model", value: status.model ?? "No NVIDIA key")
                        LabeledContent("Brain version", value: status.version)
                    }
                }
                Section {
                    Toggle("Lock with \(lock.biometryName)", isOn: $faceIDLock)
                        .disabled(!lock.available)
                } footer: {
                    Text(
                        lock.available
                            ? "Asks when the app opens and before you approve an action."
                            : "Set a passcode on this phone to use this.")
                }
                Section {
                    Toggle("Read replies aloud", isOn: $speakReplies)
                } footer: {
                    Text("Uses the iPhone's own voice. Dictation runs on this phone; audio is not sent anywhere.")
                }
                Section {
                    LabeledContent("This phone", value: model.credentials?.deviceName ?? "-")
                    LabeledContent("Device ID", value: model.credentials?.deviceID ?? "-")
                        .font(.subheadline.monospaced())
                    Button("Forget this device", role: .destructive) { confirmingForget = true }
                } footer: {
                    Text("Removes this phone's key here and on your Mac. You can also remove it on the Mac with `openellie devices remove`.")
                }
            }
            .navigationTitle("Settings")
            .task { status = try? await model.credentials.map { BrainClient(credentials: $0) }?.status() }
            .confirmationDialog("Forget this device?", isPresented: $confirmingForget, titleVisibility: .visible) {
                Button("Forget", role: .destructive) { Task { await model.forgetThisDevice() } }
            } message: {
                Text("You will need to pair again with openellie pair.")
            }
        }
    }

    private var connectionText: String {
        switch model.connection {
        case .online: "Connected"
        case .checking: "Checking…"
        case .unreachable: "Cannot reach your Mac"
        case .unpaired: "Removed on the Mac"
        }
    }
}
