import EllieKit
import SwiftUI

@main
struct EllieApp: App {
    @State private var model = AppModel()
    @State private var lock = AppLock()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .environment(lock)
                .tint(.brand)
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(AppLock.self) private var lock
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ZStack {
            if !model.isPaired {
                OnboardingView()
                    .transition(.opacity)
            } else {
                MainTabs()
                    .task(id: phase) { await keepUpToDate() }
            }
            if model.isPaired && lock.locked {
                LockScreen()
                    .transition(.opacity)
            }
        }
        .animation(.smooth(duration: 0.25), value: model.isPaired)
        .animation(.smooth(duration: 0.2), value: lock.locked)
        .onChange(of: model.isPaired) { _, paired in
            if paired { lock.markUnlocked() }
        }
        .onChange(of: phase) { _, new in
            // Hide the conversation as soon as the app leaves the screen.
            if new == .background { lock.lockIfNeeded() }
        }
    }

    /// While the app is in front: check the connection, then poll approvals every few
    /// seconds and drop expired ones every second.
    private func keepUpToDate() async {
        guard phase == .active else { return }
        await model.checkConnection()
        var tick = 0
        while !Task.isCancelled {
            if tick % 4 == 0 { try? await model.approvals.refresh() }
            model.approvals.dropExpired()
            tick += 1
            try? await Task.sleep(for: .seconds(1))
        }
    }
}

struct MainTabs: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        TabView {
            Tab("Chat", systemImage: "bubble.left.and.text.bubble.right") {
                ChatView()
            }
            Tab("Approvals", systemImage: "checkmark.shield") {
                ApprovalsView()
            }
            .badge(model.approvals.count)
            Tab("Settings", systemImage: "gearshape") {
                SettingsView()
            }
        }
    }
}

struct LockScreen: View {
    @Environment(AppLock.self) private var lock
    @Environment(\.scenePhase) private var phase

    var body: some View {
        VStack(spacing: 16) {
            BrandMark(size: 56)
            Text("Ellie is locked").font(.headline)
            Button {
                Task { await lock.unlock() }
            } label: {
                Label("Unlock with \(lock.biometryName)", systemImage: "faceid")
                    .font(.subheadline.weight(.medium))
            }
            .buttonStyle(.borderedProminent)
            if let failure = lock.failure {
                Text(failure).font(.footnote).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.background)
        .task(id: phase) {
            if phase == .active { await lock.unlock() }
        }
    }
}
