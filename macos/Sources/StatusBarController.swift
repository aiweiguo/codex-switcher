import AppKit
import Combine
import SwiftUI

@MainActor
final class StatusBarController: NSObject {
    private let statusItem: NSStatusItem
    private let popover: NSPopover
    private let appState: AppState
    private var cancellable: AnyCancellable?

    init(appState: AppState) {
        self.appState = appState
        self.statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        self.popover = NSPopover()
        super.init()

        let hosting = NSHostingController(
            rootView: MenuBarPopoverView(appState: appState) { [weak self] in
                self?.closePopover()
            }
        )
        hosting.sizingOptions = [.preferredContentSize]
        popover.behavior = .transient
        popover.animates = true
        popover.contentViewController = hosting

        if let button = statusItem.button {
            button.target = self
            button.action = #selector(handleStatusClick(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
            button.imagePosition = .imageLeading
            button.font = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .medium)
            updateButton(state: nil, mode: appState.menuBarDisplayMode)
        }

        cancellable = Publishers.CombineLatest(appState.$uiState, appState.$menuBarDisplayMode)
            .receive(on: RunLoop.main)
            .sink { [weak self] state, mode in
                self?.updateButton(state: state, mode: mode)
            }
    }

    private func updateButton(state: UIStateResponse?, mode: MenuBarDisplayMode) {
        guard let button = statusItem.button else { return }
        let mb = state?.menuBar ?? MenuBarSummary(title: "Codex --", color: "gray", statusKind: "empty")
        let nsColor = StatusPalette.nsColor(for: mb.color)

        button.image = Self.makeSymbolIcon(statusKind: mb.statusKind, color: nsColor)
        let titleText = Self.formatTitle(state: state, mode: mode)
        button.title = titleText
        button.imagePosition = titleText.isEmpty ? .imageOnly : .imageLeading
        button.toolTip = Self.buildTooltip(state: state)
    }

    private static func formatTitle(state: UIStateResponse?, mode: MenuBarDisplayMode) -> String {
        if mode == .iconOnly { return "" }
        guard let state = state else {
            return mode == .compact ? "" : " --"
        }
        let kind = state.menuBar.statusKind
        switch kind {
        case "error":
            return " 异常"
        case "pending":
            return mode == .compact ? " 恢复" : " 需恢复"
        case "unconfirmed":
            return " 未确认"
        case "empty":
            return mode == .compact ? "" : " --"
        default:
            let curName = state.current ?? ""
            let curAcct = state.accounts.first(where: { $0.name == curName })
            let pctText: String
            if let pct = curAcct?.primaryPercent {
                pctText = "\(Int(pct.rounded()))%"
            } else {
                pctText = mode == .compact ? "--" : "未知"
            }
            if mode == .compact {
                return " \(pctText)"
            }
            let shortName = curName.count > 6 ? String(curName.prefix(6)) + "…" : curName
            return shortName.isEmpty ? " \(pctText)" : " \(shortName) \(pctText)"
        }
    }

    private static func buildTooltip(state: UIStateResponse?) -> String {
        guard let state = state else { return "Codex Switcher — 正在加载…" }
        if state.stateError != nil || state.configError != nil {
            return "Codex Switcher — 配置文件或台账异常，请打开面板检查"
        }
        if state.pending != nil {
            return "Codex Switcher — 需人工恢复，请打开面板处理"
        }
        guard let cur = state.current else {
            return "Codex Switcher — 尚未登记账号"
        }
        if !state.currentConfirmed {
            return "Codex Switcher — \(cur)（身份未确认）"
        }
        guard let acct = state.accounts.first(where: { $0.name == cur }) else {
            return "Codex Switcher — \(cur)"
        }
        var poolLine = ""
        if let ps = state.poolSummary, ps.totalCount > 0 {
            poolLine = "\n账号池：可用 \(ps.availableCount)/\(ps.totalCount)"
            if let sr = ps.soonestResetText {
                poolLine += " · 最快恢复 \(sr)"
            }
        }
        if acct.isSingleWindow {
            return "Codex Switcher · \(cur)\n\(acct.primaryLabel) 剩余：\(StatusPalette.formatPercent(acct.primaryPercent))\n\(acct.primaryResetText)\(poolLine)"
        }
        let five = StatusPalette.formatPercent(acct.effectiveFive)
        let week = StatusPalette.formatPercent(acct.effectiveWeekly)
        return "Codex Switcher · \(cur)\n5 小时剩余：\(five)\n\(acct.weeklyLabel)剩余：\(week)\n\(acct.fiveResetText)\(poolLine)"
    }

    private static func makeSymbolIcon(statusKind: String, color: NSColor) -> NSImage {
        let symbolName: String
        switch statusKind {
        case "error", "pending":
            symbolName = "exclamationmark.triangle.fill"
        case "unconfirmed":
            symbolName = "questionmark.circle.fill"
        case "empty":
            symbolName = "bolt.slash"
        default:
            symbolName = "bolt.fill"
        }
        let cfg = NSImage.SymbolConfiguration(pointSize: 13, weight: .semibold)
            .applying(NSImage.SymbolConfiguration(paletteColors: [color]))
        if let base = NSImage(systemSymbolName: symbolName, accessibilityDescription: "Codex Switcher"),
           let configured = base.withSymbolConfiguration(cfg) {
            configured.isTemplate = false
            return configured
        }
        let size = NSSize(width: 9, height: 9)
        let img = NSImage(size: size)
        img.lockFocus()
        color.setFill()
        NSBezierPath(ovalIn: NSRect(x: 0.5, y: 0.5, width: 8, height: 8)).fill()
        img.unlockFocus()
        img.isTemplate = false
        return img
    }

    @objc private func handleStatusClick(_ sender: AnyObject?) {
        guard let button = statusItem.button else { return }
        if let event = NSApp.currentEvent, event.type == .rightMouseUp {
            closePopover()
            showContextMenu(from: button)
            return
        }
        if popover.isShown {
            popover.performClose(sender)
        } else {
            Task { await appState.refresh(silent: true) }
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    private func showContextMenu(from button: NSStatusBarButton) {
        let menu = NSMenu()
        let titleItem = NSMenuItem(title: appState.uiState?.menuBar.title ?? "Codex Switcher", action: nil, keyEquivalent: "")
        titleItem.isEnabled = false
        menu.addItem(titleItem)
        menu.addItem(.separator())

        let watchItem = NSMenuItem(title: "立即查额度 / 巡检", action: #selector(menuWatchNow), keyEquivalent: "")
        watchItem.target = self
        watchItem.isEnabled = appState.canMutate
        menu.addItem(watchItem)

        if let ps = appState.uiState?.poolSummary, ps.bestCandidateImprovesCurrent == true, let best = ps.bestCandidate {
            let bestItem = NSMenuItem(title: "一键切到最优号（\(best)）", action: #selector(menuSwitchBest), keyEquivalent: "")
            bestItem.target = self
            bestItem.isEnabled = appState.canMutate
            menu.addItem(bestItem)
        } else if let cur = appState.currentAccountSummary, cur.isConfirmedCurrent,
                  let pct = cur.primaryPercent, pct > (appState.uiState?.config.thresholdPercent ?? 5) {
            let optItem = NSMenuItem(title: "当前已是最优号（\(cur.name)）", action: nil, keyEquivalent: "")
            optItem.isEnabled = false
            menu.addItem(optItem)
        }

        let backups = appState.backupAccounts
        if !backups.isEmpty {
            let quickItem = NSMenuItem(title: "快速切换", action: nil, keyEquivalent: "")
            let quickSub = NSMenu()
            for acct in backups {
                let pctStr = StatusPalette.formatPercent(acct.primaryPercent)
                let tag = acct.authInvalid == true ? " [凭证失效]" : (acct.plan.isEmpty ? "" : " [\(acct.plan.uppercased())]")
                let item = NSMenuItem(
                    title: "\(acct.name)\(tag) · \(pctStr)",
                    action: #selector(menuQuickSwitch(_:)),
                    keyEquivalent: ""
                )
                item.target = self
                item.representedObject = acct.name
                item.isEnabled = appState.canMutate
                quickSub.addItem(item)
            }
            quickItem.submenu = quickSub
            menu.addItem(quickItem)
        }

        let restartItem = NSMenuItem(
            title: appState.isCodexAppRunning ? "重启 Codex 桌面端（运行中）" : "打开 Codex 桌面端",
            action: #selector(menuRestartCodex),
            keyEquivalent: ""
        )
        restartItem.target = self
        restartItem.isEnabled = !appState.isBusy
        menu.addItem(restartItem)

        let openItem = NSMenuItem(title: "打开管理面板", action: #selector(menuOpenDashboard), keyEquivalent: "")
        openItem.target = self
        menu.addItem(openItem)

        let styleItem = NSMenuItem(title: "菜单栏样式", action: nil, keyEquivalent: "")
        let styleSub = NSMenu()
        for mode in MenuBarDisplayMode.allCases {
            let mItem = NSMenuItem(title: mode.title, action: #selector(menuSelectMode(_:)), keyEquivalent: "")
            mItem.target = self
            mItem.representedObject = mode.rawValue
            mItem.state = (mode == appState.menuBarDisplayMode) ? .on : .off
            styleSub.addItem(mItem)
        }
        styleItem.submenu = styleSub
        menu.addItem(styleItem)

        let updateItem = NSMenuItem(title: "检查更新…", action: #selector(menuCheckForUpdates), keyEquivalent: "")
        updateItem.target = self
        menu.addItem(updateItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(title: "退出 Codex Switcher", action: #selector(menuQuit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
        button.performClick(nil)
        statusItem.menu = nil
    }

    @objc private func menuWatchNow() {
        Task { await appState.watchNow() }
    }

    @objc private func menuSwitchBest() {
        Task { await appState.switchBestIfBetter() }
    }

    @objc private func menuQuickSwitch(_ sender: NSMenuItem) {
        guard let name = sender.representedObject as? String, !name.isEmpty else { return }
        Task { await appState.switchAccount(name) }
    }

    @objc private func menuRestartCodex() {
        Task { await appState.restartCodexDesktop() }
    }

    @objc private func menuOpenDashboard() {
        appState.openDashboard()
    }

    @objc private func menuCheckForUpdates() {
        appState.openUpdatesPage(autoCheck: true)
    }

    @objc private func menuSelectMode(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let mode = MenuBarDisplayMode(rawValue: raw) else { return }
        appState.menuBarDisplayMode = mode
    }

    @objc private func menuQuit() {
        NSApplication.shared.terminate(nil)
    }

    func closePopover() {
        if popover.isShown {
            popover.performClose(nil)
        }
    }

    func togglePopoverFromHotKey() {
        guard let button = statusItem.button else { return }
        if popover.isShown {
            popover.performClose(nil)
        } else {
            Task { await appState.refresh(silent: true) }
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            NSApp.activate(ignoringOtherApps: true)
        }
    }
}
