import EllieKit
import SwiftUI
import VisionKit

struct OnboardingView: View {
    @Environment(AppModel.self) private var model
    @State private var scanning = false
    @State private var typing = false
    @State private var link: PairingLink?
    @State private var scanError: String?

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Spacer()
                VStack(spacing: 14) {
                    BrandMark(size: 64)
                    Text("Ellie").font(.largeTitle.weight(.semibold))
                    Text("Your assistant, running on your Mac. Pair this phone once to chat, talk and approve actions from anywhere.")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 32)
                }
                Spacer()
                VStack(alignment: .leading, spacing: 12) {
                    Step(number: 1, text: "Turn on Tailscale on your Mac and this phone.")
                    Step(number: 2, text: "On the Mac, run `openellie pair`.")
                    Step(number: 3, text: "Scan the code it shows.")
                }
                .padding(.horizontal, 28)
                Spacer()
                VStack(spacing: 10) {
                    Button {
                        scanError = nil
                        scanning = true
                    } label: {
                        Label("Scan pairing code", systemImage: "qrcode.viewfinder")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    .disabled(!QRScanner.supported)
                    Button("Enter the code instead") { typing = true }
                        .font(.subheadline)
                    if !QRScanner.supported {
                        Text("This phone cannot scan codes here. Enter the code instead.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    if let scanError {
                        Text(scanError).font(.footnote).foregroundStyle(.red)
                    }
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 24)
            }
            .sheet(isPresented: $scanning) {
                ScanSheet { text in
                    scanning = false
                    if let found = PairingLink(scanned: text) {
                        link = found
                    } else {
                        scanError = "That is not a code from openellie pair."
                    }
                }
            }
            .sheet(isPresented: $typing) {
                ManualPairingView { found in
                    typing = false
                    link = found
                }
            }
            .navigationDestination(item: $link) { link in
                ConfirmPairingView(link: link)
            }
        }
    }
}

private struct Step: View {
    let number: Int
    let text: LocalizedStringKey

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text("\(number)")
                .font(.caption.weight(.semibold))
                .frame(width: 22, height: 22)
                .background(.quaternary, in: Circle())
            Text(text).font(.subheadline)
        }
    }
}

/// Shows which Mac this phone will pair with before anything is sent.
struct ConfirmPairingView: View {
    @Environment(AppModel.self) private var model
    let link: PairingLink
    @State private var name = UIDevice.current.name
    @State private var working = false
    @State private var error: String?

    var body: some View {
        Form {
            Section {
                LabeledContent("Mac", value: link.host)
                    .font(.subheadline.monospaced())
            } footer: {
                Text("Pair only with your own Mac. This address should match the one `openellie pair` printed.")
            }
            Section("This phone's name") {
                TextField("Name", text: $name)
                    .textInputAutocapitalization(.words)
            }
            Section {
                Button {
                    Task { await pair() }
                } label: {
                    HStack {
                        Text("Pair")
                        Spacer()
                        if working { ProgressView() }
                    }
                }
                .disabled(working || name.trimmingCharacters(in: .whitespaces).isEmpty)
            } footer: {
                if let error {
                    Text(error).foregroundStyle(.red)
                }
            }
        }
        .navigationTitle("Pair with your Mac")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func pair() async {
        working = true
        error = nil
        defer { working = false }
        do {
            try await model.pair(link, deviceName: name)
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct ManualPairingView: View {
    let done: (PairingLink) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var server = ""
    @State private var code = ""

    private var link: PairingLink? { PairingLink(server: server, code: code) }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("your-mac.tail1234.ts.net", text: $server)
                        .keyboardType(.URL)
                        .textContentType(.URL)
                } header: {
                    Text("Brain address")
                } footer: {
                    Text("The “Brain address” line from `openellie pair`.")
                }
                Section("Code") {
                    TextField("Code", text: $code)
                        .font(.body.monospaced())
                }
            }
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .navigationTitle("Enter code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Next") { if let link { done(link) } }
                        .disabled(link == nil)
                }
            }
        }
    }
}

private struct ScanSheet: View {
    let found: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            QRScanner(found: found)
                .ignoresSafeArea()
                .navigationTitle("Scan the code")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                }
        }
    }
}
