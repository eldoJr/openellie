import AppKit
import ServiceManagement
import SwiftUI

@main
struct EllieLauncherApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        // Everything lives in the panel and the menu bar; no regular windows.
        Settings { EmptyView() }
    }
}

/// A borderless panel that can take keyboard focus, like Spotlight's.
final class LauncherPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let model = LauncherModel()
    private var panel: LauncherPanel?
    private var statusItem: NSStatusItem?
    private var hotkey: Hotkey?
    private var poller: Task<Void, Never>?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)  // no Dock icon
        makeStatusItem()
        hotkey = Hotkey { [weak self] in self?.toggle() }
        // Start at login. Harmless if already registered; you can turn it off in
        // System Settings > General > Login Items.
        try? SMAppService.mainApp.register()
        Task { await model.connect() }
    }

    private func makeStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "sparkles", accessibilityDescription: "Ellie")
        let menu = NSMenu()
        menu.addItem(NSMenuItem(title: "Open Ellie  ⌥Space", action: #selector(openFromMenu), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Open the web UI", action: #selector(openWeb), keyEquivalent: ""))
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit Ellie launcher", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        menu.items.forEach { $0.target = $0.action == #selector(NSApplication.terminate(_:)) ? nil : self }
        item.menu = menu
        statusItem = item
    }

    @objc private func openFromMenu() { show() }

    @objc private func openWeb() {
        NSWorkspace.shared.open(URL(string: "http://127.0.0.1:8787/")!)
    }

    func toggle() {
        if panel?.isVisible == true { hide() } else { show() }
    }

    private func show() {
        let panel = self.panel ?? makePanel()
        self.panel = panel
        if let screen = NSScreen.main {
            let frame = screen.visibleFrame
            let size = panel.contentView?.fittingSize ?? NSSize(width: 680, height: 80)
            panel.setFrameTopLeftPoint(NSPoint(x: frame.midX - size.width / 2, y: frame.maxY - frame.height * 0.18))
        }
        NSApp.activate()
        panel.makeKeyAndOrderFront(nil)
        if model.state != .ready { Task { await model.connect() } }
        // Keep waiting approvals current while the panel is open.
        poller?.cancel()
        poller = Task { [model] in
            var tick = 0
            while !Task.isCancelled {
                if tick % 4 == 0 { try? await model.approvals.refresh() }
                model.approvals.dropExpired()
                tick += 1
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func hide() {
        poller?.cancel()
        panel?.orderOut(nil)
    }

    private func makePanel() -> LauncherPanel {
        let panel = LauncherPanel(
            contentRect: NSRect(x: 0, y: 0, width: 680, height: 80),
            styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView],
            backing: .buffered, defer: false)
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        panel.hidesOnDeactivate = false
        let view = LauncherView(close: { [weak self] in self?.hide() }).environment(model)
        let host = NSHostingView(rootView: view)
        host.sizingOptions = [.preferredContentSize]
        panel.contentView = host
        return panel
    }
}
