import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var appState: AppState!
    private var statusBarController: StatusBarController!
    private var hotKeyManager: HotKeyManager!
    private var toastController: NotificationToastController!
    private var dashboardWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Single-instance check: avoid duplicate menu bar icons
        if let bundleId = Bundle.main.bundleIdentifier {
            let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId)
                .filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
            if let existing = others.first {
                existing.activate(options: [.activateAllWindows])
                NSApp.terminate(nil)
                return
            }
        }

        NSApp.setActivationPolicy(.regular)
        setupMainMenu()

        MainActor.assumeIsolated {
            self.appState = AppState()
            self.applyAppearance(self.appState.appearanceMode)
            self.appState.onAppearanceChanged = { [weak self] mode in
                self?.applyAppearance(mode)
            }
            self.appState.onOpenDashboard = { [weak self] in
                self?.showDashboardWindow()
            }
            self.statusBarController = StatusBarController(appState: self.appState)
            self.toastController = NotificationToastController(appState: self.appState)
            self.appState.onToastVisibilityChanged = { [weak self] visible in
                self?.toastController.sync(visible: visible)
            }
            self.hotKeyManager = HotKeyManager()
            self.hotKeyManager.onTogglePopover = { [weak self] in
                self?.statusBarController.togglePopoverFromHotKey()
            }
            self.hotKeyManager.onSwitchBest = { [weak self] in
                guard let self = self else { return }
                Task { @MainActor in
                    await self.appState.switchBestIfBetter()
                }
            }
            self.appState.onHotKeysPreferenceChanged = { [weak self] enabled in
                self?.hotKeyManager.setEnabled(enabled)
            }
            self.appState.onHideDockPreferenceChanged = { [weak self] hide in
                guard let self = self else { return }
                let visible = self.dashboardWindow?.isVisible ?? false
                if hide && !visible {
                    NSApp.setActivationPolicy(.accessory)
                } else {
                    NSApp.setActivationPolicy(.regular)
                }
            }
            self.hotKeyManager.setEnabled(self.appState.globalHotKeysEnabled)
            if self.appState.launchSilentlyInMenuBar {
                if self.appState.hideDockWhenClosed {
                    NSApp.setActivationPolicy(.accessory)
                }
            } else {
                self.createAndShowDashboardWindow()
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            showDashboardWindow()
        }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        MainActor.assumeIsolated {
            if self.appState.hideDockWhenClosed {
                NSApp.setActivationPolicy(.accessory)
            }
        }
        return false
    }

    private func applyAppearance(_ mode: AppAppearanceMode) {
        switch mode {
        case .system:
            NSApp.appearance = nil
        case .light:
            NSApp.appearance = NSAppearance(named: .aqua)
        case .dark:
            NSApp.appearance = NSAppearance(named: .darkAqua)
        }
    }

    private func createAndShowDashboardWindow() {
        NSApp.setActivationPolicy(.regular)
        let rootView = DashboardView(appState: appState)
        let hosting = NSHostingController(rootView: rootView)
        let window = NSWindow(contentViewController: hosting)
        window.title = "Codex Switcher"
        window.toolbarStyle = .unified
        window.titleVisibility = .visible
        window.minSize = NSSize(width: 840, height: 580)
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        window.delegate = self
        window.isReleasedWhenClosed = false
        if !window.setFrameUsingName("CodexSwitcherMainWindow") {
            window.setContentSize(NSSize(width: 960, height: 660))
            window.center()
        }
        window.setFrameAutosaveName("CodexSwitcherMainWindow")
        self.dashboardWindow = window
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func checkForUpdatesFromMenu() {
        MainActor.assumeIsolated {
            self.appState.openUpdatesPage(autoCheck: true)
        }
    }

    @objc private func showDashboardWindow() {
        NSApp.setActivationPolicy(.regular)
        if let window = dashboardWindow {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        } else {
            createAndShowDashboardWindow()
        }
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App Menu
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "关于 Codex Switcher", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: ""))
        appMenu.addItem(NSMenuItem(title: "检查更新…", action: #selector(checkForUpdatesFromMenu), keyEquivalent: ""))
        appMenu.addItem(.separator())
        appMenu.addItem(NSMenuItem(title: "打开管理面板", action: #selector(showDashboardWindow), keyEquivalent: "1"))
        appMenu.addItem(.separator())
        appMenu.addItem(NSMenuItem(title: "隐藏 Codex Switcher", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"))
        appMenu.addItem(NSMenuItem(title: "退出 Codex Switcher", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        appMenuItem.submenu = appMenu

        // Edit Menu (required for Cmd+C / Cmd+V / Cmd+A in SwiftUI TextFields)
        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(NSMenuItem(title: "撤销", action: Selector(("undo:")), keyEquivalent: "z"))
        editMenu.addItem(NSMenuItem(title: "重做", action: Selector(("redo:")), keyEquivalent: "Z"))
        editMenu.addItem(.separator())
        editMenu.addItem(NSMenuItem(title: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editMenuItem.submenu = editMenu

        // Window Menu
        let windowMenuItem = NSMenuItem()
        mainMenu.addItem(windowMenuItem)
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(NSMenuItem(title: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"))
        windowMenu.addItem(NSMenuItem(title: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        windowMenuItem.submenu = windowMenu

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = windowMenu
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
