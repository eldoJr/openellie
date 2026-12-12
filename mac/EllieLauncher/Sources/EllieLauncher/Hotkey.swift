import Carbon.HIToolbox

/// A system-wide keyboard shortcut through Carbon's RegisterEventHotKey. Unlike a global
/// key monitor, it needs no Accessibility permission and sees no other keystrokes.
@MainActor
final class Hotkey {
    private var ref: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private static var action: (@MainActor () -> Void)?

    /// Option-Space by default.
    init(keyCode: UInt32 = UInt32(kVK_Space), modifiers: UInt32 = UInt32(optionKey), action: @escaping @MainActor () -> Void) {
        Hotkey.action = action
        var type = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(
            GetApplicationEventTarget(),
            { _, _, _ in
                // Carbon delivers hot key events on the main thread.
                MainActor.assumeIsolated { Hotkey.action?() }
                return noErr
            },
            1, &type, nil, &handler)
        let id = EventHotKeyID(signature: OSType(0x454C4C49), id: 1)  // "ELLI"
        RegisterEventHotKey(keyCode, modifiers, id, GetApplicationEventTarget(), 0, &ref)
    }

    var registered: Bool { ref != nil }
}
