import Carbon
import Foundation

final class HotKeyManager {
    private var hotKeyRefs: [EventHotKeyRef?] = []
    private var eventHandlerRef: EventHandlerRef?
    private var isRegistered = false

    var onTogglePopover: (() -> Void)?
    var onSwitchBest: (() -> Void)?

    // Signature 'CDXS'
    private static let signature: OSType = 0x43445853
    private static let togglePopoverID: UInt32 = 1
    private static let switchBestID: UInt32 = 2

    private static weak var sharedInstance: HotKeyManager?

    init() {
        Self.sharedInstance = self
    }

    deinit {
        unregisterAll()
        if let handler = eventHandlerRef {
            RemoveEventHandler(handler)
            eventHandlerRef = nil
        }
    }

    func setEnabled(_ enabled: Bool) {
        if enabled {
            registerAll()
        } else {
            unregisterAll()
        }
    }

    private func ensureHandlerInstalled() {
        guard eventHandlerRef == nil else { return }
        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let callback: EventHandlerUPP = { _, event, _ in
            guard let event = event else { return OSStatus(eventNotHandledErr) }
            var hkID = EventHotKeyID()
            let status = GetEventParameter(
                event,
                EventParamName(kEventParamDirectObject),
                EventParamType(typeEventHotKeyID),
                nil,
                MemoryLayout<EventHotKeyID>.size,
                nil,
                &hkID
            )
            guard status == noErr, hkID.signature == HotKeyManager.signature else {
                return OSStatus(eventNotHandledErr)
            }
            DispatchQueue.main.async {
                guard let mgr = HotKeyManager.sharedInstance else { return }
                switch hkID.id {
                case HotKeyManager.togglePopoverID:
                    mgr.onTogglePopover?()
                case HotKeyManager.switchBestID:
                    mgr.onSwitchBest?()
                default:
                    break
                }
            }
            return noErr
        }
        InstallEventHandler(GetApplicationEventTarget(), callback, 1, &eventType, nil, &eventHandlerRef)
    }

    private func registerAll() {
        guard !isRegistered else { return }
        ensureHandlerInstalled()
        let modifiers = UInt32(optionKey | shiftKey)

        // ⌥⇧C: Toggle Menu Bar Popover
        var refC: EventHotKeyRef?
        let idC = EventHotKeyID(signature: Self.signature, id: Self.togglePopoverID)
        if RegisterEventHotKey(UInt32(kVK_ANSI_C), modifiers, idC, GetApplicationEventTarget(), 0, &refC) == noErr {
            hotKeyRefs.append(refC)
        }

        // ⌥⇧S: Switch to Best Available Account
        var refS: EventHotKeyRef?
        let idS = EventHotKeyID(signature: Self.signature, id: Self.switchBestID)
        if RegisterEventHotKey(UInt32(kVK_ANSI_S), modifiers, idS, GetApplicationEventTarget(), 0, &refS) == noErr {
            hotKeyRefs.append(refS)
        }
        isRegistered = true
    }

    private func unregisterAll() {
        for ref in hotKeyRefs {
            if let r = ref {
                UnregisterEventHotKey(r)
            }
        }
        hotKeyRefs.removeAll()
        isRegistered = false
    }
}
