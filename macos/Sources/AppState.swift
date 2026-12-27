import AppKit
import Combine
import Foundation
import ServiceManagement

@MainActor
final class AppState: ObservableObject {
    @Published var uiState: UIStateResponse?
    @Published var isLoading = false
    @Published var isBusy = false
    @Published var busyLabel = ""
    @Published var bannerMessage: String?
    @Published var bannerIsError = false
    @Published var popoverFeedback: String?
    @Published var popoverFeedbackIsError = false
    @Published var logs: [String] = []
    @Published var logFilePath: String = ""
    @Published var logFileExists = false
    @Published var actionHistory: [ActionLogEntry] = []
    @Published var selectedSection: DashboardSection = .accounts
    @Published var selectedSettingsTab: SettingsTab = .appearance
    @Published var showAddSheet = false
    @Published var showRecoverSheet = false
    @Published var lastRefreshAt: Date?
    @Published var nowTick = Date()
    @Published var launchAtLoginEnabled = false
    @Published var launchAtLoginStatusText = ""

    @Published var appearanceMode: AppAppearanceMode {
        didSet {
            UserDefaults.standard.set(appearanceMode.rawValue, forKey: Self.appearanceKey)
            onAppearanceChanged?(appearanceMode)
        }
    }
    @Published var menuBarDisplayMode: MenuBarDisplayMode {
        didSet {
            UserDefaults.standard.set(menuBarDisplayMode.rawValue, forKey: Self.menuBarModeKey)
        }
    }
    @Published var accountListStyle: AccountListStyle {
        didSet {
            UserDefaults.standard.set(accountListStyle.rawValue, forKey: Self.accountListStyleKey)
        }
    }
    @Published var globalHotKeysEnabled: Bool {
        didSet {
            UserDefaults.standard.set(globalHotKeysEnabled, forKey: Self.hotKeysKey)
            onHotKeysPreferenceChanged?(globalHotKeysEnabled)
        }
    }
    @Published var hideDockWhenClosed: Bool {
        didSet {
            UserDefaults.standard.set(hideDockWhenClosed, forKey: Self.hideDockKey)
            onHideDockPreferenceChanged?(hideDockWhenClosed)
        }
    }
    @Published var launchSilentlyInMenuBar: Bool {
        didSet {
            UserDefaults.standard.set(launchSilentlyInMenuBar, forKey: Self.silentLaunchKey)
        }
    }
    @Published var autoCheckUpdates: Bool {
        didSet {
            UserDefaults.standard.set(autoCheckUpdates, forKey: Self.autoCheckUpdatesKey)
        }
    }
    @Published var historyResponse: HistoryResponse?
    @Published var historyHours: Int = 24
    @Published var isCodexAppRunning: Bool = false
    @Published var postSwitchRestartHintAccount: String? = nil
    @Published var activeToast: ActiveToast? = nil
    @Published var toastTick = Date()

    private static let appearanceKey = "codex_switcher.appearance_mode"
    private static let menuBarModeKey = "codex_switcher.menu_bar_mode"
    private static let accountListStyleKey = "codex_switcher.account_list_style"
    private static let hotKeysKey = "codex_switcher.global_hotkeys"
    private static let hideDockKey = "codex_switcher.hide_dock_when_closed"
    private static let silentLaunchKey = "codex_switcher.launch_silently"
    private static let autoCheckUpdatesKey = "codex_switcher.auto_check_updates"

    let bridge = CoreBridge()
    let updater = UpdateManager()
    private var updaterCancellable: AnyCancellable?
    var onOpenDashboard: (() -> Void)?
    var onStatusUpdate: ((UIStateResponse?) -> Void)?
    var onHotKeysPreferenceChanged: ((Bool) -> Void)?
    var onHideDockPreferenceChanged: ((Bool) -> Void)?
    var onAppearanceChanged: ((AppAppearanceMode) -> Void)?
    var onToastVisibilityChanged: ((Bool) -> Void)?

    private var timer: Timer?
    private var toastPollTimer: Timer?
    private var activeObserver: NSObjectProtocol?
    private var bannerDismissTask: Task<Void, Never>?
    private var popoverDismissTask: Task<Void, Never>?
    private var lastCurrentRefreshAt: Date?
    private var isRefreshingCurrent = false
    private let refreshInterval: TimeInterval = 15
    private var lastSeenToastIDs: Set<String> = []
    private var lastToastFileMtime: Date = .distantPast
    private let toastPollCutoff: Double = Date().timeIntervalSince1970 - 3.0
    private let notifyEventsURL: URL = {
        let envHome = ProcessInfo.processInfo.environment["CODEX_SWITCHER_HOME"]
        let dir = envHome.map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".codex-switcher")
        return dir.appendingPathComponent("notify_events.jsonl")
    }()

    var hasPending: Bool { uiState?.pending != nil }
    var hasCorruptFiles: Bool {
        (uiState?.stateError != nil) || (uiState?.configError != nil)
    }
    var canMutate: Bool { !isBusy && !hasPending && !hasCorruptFiles }
    var isInstalledInApplications: Bool {
        Bundle.main.bundlePath.hasPrefix("/Applications/")
    }
    var hasDiagnosticsAlert: Bool {
        guard let state = uiState else { return false }
        if state.stateError != nil || state.configError != nil || state.pending != nil {
            return true
        }
        if !state.authStatus.leftoverTmpFiles.isEmpty {
            return true
        }
        if state.authStatus.exists && !state.authStatus.valid {
            return true
        }
        return false
    }
    var currentAccountSummary: AccountSummary? {
        uiState?.accounts.first(where: { $0.isCurrent })
    }
    var backupAccounts: [AccountSummary] {
        (uiState?.accounts ?? []).filter { !$0.isCurrent }
    }
    var shouldShowGlobalBanner: Bool {
        guard bannerMessage != nil else { return false }
        // 避免在「概览与账号」页把已渲染在「最近失败」卡片中的同一错误再重复弹出一次
        if bannerIsError && selectedSection == .accounts && uiState?.lastError != nil {
            return false
        }
        return true
    }

    init() {
        let savedAppearance = UserDefaults.standard.string(forKey: Self.appearanceKey) ?? ""
        self.appearanceMode = AppAppearanceMode(rawValue: savedAppearance) ?? .system
        let savedMode = UserDefaults.standard.string(forKey: Self.menuBarModeKey) ?? ""
        self.menuBarDisplayMode = MenuBarDisplayMode(rawValue: savedMode) ?? .compact
        let savedStyle = UserDefaults.standard.string(forKey: Self.accountListStyleKey) ?? ""
        self.accountListStyle = AccountListStyle(rawValue: savedStyle) ?? .cards
        if UserDefaults.standard.object(forKey: Self.hotKeysKey) == nil {
            self.globalHotKeysEnabled = true
        } else {
            self.globalHotKeysEnabled = UserDefaults.standard.bool(forKey: Self.hotKeysKey)
        }
        self.hideDockWhenClosed = UserDefaults.standard.bool(forKey: Self.hideDockKey)
        self.launchSilentlyInMenuBar = UserDefaults.standard.bool(forKey: Self.silentLaunchKey)
        if UserDefaults.standard.object(forKey: Self.autoCheckUpdatesKey) == nil {
            self.autoCheckUpdates = true
        } else {
            self.autoCheckUpdates = UserDefaults.standard.bool(forKey: Self.autoCheckUpdatesKey)
        }
        updaterCancellable = updater.objectWillChange.sink { [weak self] _ in
            self?.objectWillChange.send()
        }
        syncLaunchAtLoginStatus()
        startMonitoring()
    }

    deinit {
        timer?.invalidate()
        toastPollTimer?.invalidate()
        bannerDismissTask?.cancel()
        popoverDismissTask?.cancel()
        if let obs = activeObserver {
            NotificationCenter.default.removeObserver(obs)
        }
    }

    func startMonitoring() {
        Task { await refresh(silent: false) }
        if autoCheckUpdates {
            Task {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                await updater.checkForUpdates(silent: true)
            }
        }
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: refreshInterval, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            Task { @MainActor in
                self.nowTick = Date()
                self.refreshCodexAppRunningStatus()
                await self.refresh(silent: true)
                await self.maybeRefreshCurrentAccount()
            }
        }
        activeObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didBecomeActiveNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            guard let self = self else { return }
            Task { @MainActor in
                self.nowTick = Date()
                self.syncLaunchAtLoginStatus()
                self.refreshCodexAppRunningStatus()
                await self.refresh(silent: true)
            }
        }
        toastPollTimer?.invalidate()
        toastPollTimer = Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            Task { @MainActor in
                self.pollNotifyEvents()
            }
        }
    }

    private func pollNotifyEvents() {
        let now = Date()
        if let toast = activeToast {
            toastTick = now
            if now >= toast.expiresAt {
                activeToast = nil
                onToastVisibilityChanged?(false)
            }
        }
        let fm = FileManager.default
        guard fm.fileExists(atPath: notifyEventsURL.path),
              let attrs = try? fm.attributesOfItem(atPath: notifyEventsURL.path),
              let mtime = attrs[.modificationDate] as? Date,
              mtime > lastToastFileMtime else {
            return
        }
        lastToastFileMtime = mtime
        guard let raw = try? String(contentsOf: notifyEventsURL, encoding: .utf8) else { return }
        let decoder = JSONDecoder()
        var newest: ToastNotificationEvent?
        for line in raw.split(separator: "\n") {
            guard let data = String(line).data(using: .utf8),
                  let ev = try? decoder.decode(ToastNotificationEvent.self, from: data) else {
                continue
            }
            if ev.ts >= toastPollCutoff && !lastSeenToastIDs.contains(ev.id) {
                lastSeenToastIDs.insert(ev.id)
                newest = ev
            }
        }
        if lastSeenToastIDs.count > 200 {
            lastSeenToastIDs = Set(lastSeenToastIDs.prefix(100))
        }
        if let ev = newest {
            activeToast = ActiveToast(
                event: ev,
                shownAt: now,
                expiresAt: now.addingTimeInterval(ev.durationSeconds)
            )
            toastTick = now
            let soundName = (ev.kind == "switch_resume" || ev.kind == "switch" || ev.kind == "recovery") ? "Glass" : "Tink"
            NSSound(named: soundName)?.play()
            onToastVisibilityChanged?(true)
        }
    }

    func dismissToast() {
        activeToast = nil
        onToastVisibilityChanged?(false)
    }

    func openCodexApp(appName: String? = nil) {
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = true

        let regularByBid = NSRunningApplication.runningApplications(withBundleIdentifier: "com.openai.codex")
            .first(where: { $0.activationPolicy == .regular })
        let running = regularByBid ?? matchingCodexRunningApps().first(where: { $0.activationPolicy == .regular })
        if let app = running {
            if app.isHidden {
                app.unhide()
            }
            app.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
            if let url = app.bundleURL {
                NSWorkspace.shared.openApplication(at: url, configuration: cfg)
            }
            return
        }
        let target = (appName?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false)
            ? appName!.trimmingCharacters(in: .whitespacesAndNewlines)
            : codexTargetAppName
        if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.openai.codex") {
            NSWorkspace.shared.openApplication(at: url, configuration: cfg)
            return
        }
        let candidate = URL(fileURLWithPath: "/Applications/\(target).app")
        if FileManager.default.fileExists(atPath: candidate.path) {
            NSWorkspace.shared.openApplication(at: candidate, configuration: cfg)
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        p.arguments = ["-a", target]
        try? p.run()
    }

    func copyResumeAndOpenCodex(message: String, appName: String? = nil) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(message, forType: .string)
        openCodexApp(appName: appName)
        dismissToast()
    }

    func refresh(silent: Bool = false) async {
        if !silent { isLoading = true }
        defer {
            if !silent { isLoading = false }
        }
        do {
            let state = try await bridge.fetchUIState()
            uiState = state
            lastRefreshAt = Date()
            nowTick = Date()
            refreshCodexAppRunningStatus()
            onStatusUpdate?(state)
        } catch {
            if !silent {
                showBanner(error.localizedDescription, isError: true)
            }
            record(action: "刷新状态", success: false, detail: error.localizedDescription)
        }
    }

    func refreshLogs() async {
        do {
            let resp = try await bridge.fetchLogs(lines: 200)
            logs = resp.lines
            logFilePath = resp.path
            logFileExists = resp.exists
        } catch {
            showBanner(error.localizedDescription, isError: true)
        }
    }

    func refreshHistory(hours: Int? = nil) async {
        let targetHours = hours ?? historyHours
        historyHours = targetHours
        do {
            historyResponse = try await bridge.fetchHistory(hours: targetHours)
        } catch {
            showBanner(error.localizedDescription, isError: true)
        }
    }

    func setAccountMeta(name: String, plan: String?, group: String?, note: String?, autoSwitch: Bool?, pinned: Bool? = nil) async -> Bool {
        await perform(label: "更新 \(name) 信息") {
            try await bridge.setAccountMeta(name: name, plan: plan, group: group, note: note, autoSwitch: autoSwitch, pinned: pinned)
        }
    }

    func toggleAccountAutoSwitch(name: String, enabled: Bool) async {
        _ = await perform(label: enabled ? "恢复 \(name) 参与轮换" : "暂停 \(name) 参与轮换") {
            try await bridge.setAccountMeta(name: name, plan: nil, group: nil, note: nil, autoSwitch: enabled)
        }
    }

    func toggleAccountPinned(name: String, pinned: Bool) async {
        _ = await perform(label: pinned ? "置顶 \(name)" : "取消置顶 \(name)") {
            try await bridge.setAccountMeta(name: name, plan: nil, group: nil, note: nil, autoSwitch: nil, pinned: pinned)
        }
    }

    func exportDiagnosticsJSON() async throws -> String {
        try await bridge.exportDiagnostics()
    }

    func exportProfileJSON() async throws -> String {
        try await bridge.exportProfile()
    }

    func importProfileJSON(_ data: Data) async -> Bool {
        guard !isBusy else { return false }
        isBusy = true
        busyLabel = "导入配置备份"
        defer {
            isBusy = false
            busyLabel = ""
        }
        do {
            let res = try await bridge.importProfile(jsonData: data)
            let msg = "已导入配置 · 更新 \(res.updatedAccounts.count) 个账号" + (res.skippedAccounts.isEmpty ? "" : "（跳过未登记 \(res.skippedAccounts.count) 个）")
            record(action: "导入配置备份", success: true, detail: msg)
            showBanner(msg, isError: false)
            await refresh(silent: true)
            return true
        } catch {
            record(action: "导入配置备份", success: false, detail: error.localizedDescription)
            showBanner("导入失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    func refreshCurrentNow() async {
        guard canMutate, !isRefreshingCurrent else { return }
        isRefreshingCurrent = true
        defer { isRefreshingCurrent = false }
        do {
            let res = try await bridge.refreshCurrent()
            lastCurrentRefreshAt = Date()
            await refresh(silent: true)
            if res.updated == true {
                let src = res.source == "codex-cli" ? "官方客户端" : (res.source ?? "本机")
                let name = res.account ?? (uiState?.current ?? "当前号")
                showPopoverFeedback("已刷新 \(name)（\(src)）", isError: false)
            } else if res.skipped == "lock_busy" {
                showPopoverFeedback("后台正在刷新，稍候再试", isError: false)
            } else {
                showPopoverFeedback("暂无新样本更新", isError: false)
            }
            if res.needsAutoSwitch == true {
                await watchNow(forceOnline: false)
            }
        } catch {
            showPopoverFeedback(error.localizedDescription, isError: true)
        }
    }

    func showBanner(_ message: String, isError: Bool) {
        bannerDismissTask?.cancel()
        bannerMessage = message
        bannerIsError = isError
        if !isError {
            bannerDismissTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 3_500_000_000)
                guard !Task.isCancelled else { return }
                await MainActor.run {
                    if self?.bannerIsError == false {
                        self?.bannerMessage = nil
                    }
                }
            }
        }
    }

    func showPopoverFeedback(_ message: String, isError: Bool) {
        popoverDismissTask?.cancel()
        popoverFeedback = message
        popoverFeedbackIsError = isError
        let nanos: UInt64 = isError ? 5_000_000_000 : 2_500_000_000
        popoverDismissTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: nanos)
            guard !Task.isCancelled else { return }
            await MainActor.run {
                self?.popoverFeedback = nil
            }
        }
    }

    func dismissBanner() {
        bannerDismissTask?.cancel()
        bannerMessage = nil
    }

    func openDashboard(section: DashboardSection? = nil) {
        if let sec = section { selectedSection = sec }
        onOpenDashboard?()
    }

    func openUpdatesPage(autoCheck: Bool = false) {
        selectedSection = .settings
        selectedSettingsTab = .resumeAndBackup
        onOpenDashboard?()
        if autoCheck {
            Task { await updater.checkForUpdates(silent: false) }
        }
    }

    func openInFinder(path: String) {
        let url = URL(fileURLWithPath: path)
        if FileManager.default.fileExists(atPath: path) {
            var isDir: ObjCBool = false
            FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
            if isDir.boolValue {
                NSWorkspace.shared.open(url)
            } else {
                NSWorkspace.shared.activateFileViewerSelecting([url])
            }
        } else {
            let parent = url.deletingLastPathComponent()
            if FileManager.default.fileExists(atPath: parent.path) {
                NSWorkspace.shared.open(parent)
            } else {
                showBanner("路径尚不存在：\(path)", isError: false)
            }
        }
    }

    private func record(action: String, success: Bool, detail: String) {
        let entry = ActionLogEntry(timestamp: Date(), action: action, success: success, detail: detail)
        actionHistory.insert(entry, at: 0)
        if actionHistory.count > 120 {
            actionHistory.removeLast(actionHistory.count - 120)
        }
    }

    private func perform(label: String, _ work: () async throws -> CommandResult) async -> Bool {
        guard !isBusy else { return false }
        isBusy = true
        busyLabel = label
        defer {
            isBusy = false
            busyLabel = ""
        }
        do {
            let res = try await work()
            let detail = res.summaryText
            record(action: label, success: res.isSuccess, detail: detail)
            let msg = res.isSuccess ? "\(label)完成" : detail
            showBanner(msg, isError: !res.isSuccess)
            showPopoverFeedback(msg, isError: !res.isSuccess)
            await refresh(silent: true)
            return res.isSuccess
        } catch {
            record(action: label, success: false, detail: error.localizedDescription)
            showBanner(error.localizedDescription, isError: true)
            showPopoverFeedback(error.localizedDescription, isError: true)
            await refresh(silent: true)
            return false
        }
    }

    private var codexTargetAppName: String {
        let raw = (uiState?.config.codexAppName ?? "Codex").trimmingCharacters(in: .whitespacesAndNewlines)
        return raw.isEmpty ? "Codex" : raw
    }

    private func matchingCodexRunningApps() -> [NSRunningApplication] {
        let target = codexTargetAppName.lowercased()
        return NSWorkspace.shared.runningApplications.filter { app in
            let name = (app.localizedName ?? "").lowercased()
            let bundle = app.bundleURL?.deletingPathExtension().lastPathComponent.lowercased() ?? ""
            return name == target || bundle == target
        }
    }

    func refreshCodexAppRunningStatus() {
        let running = !matchingCodexRunningApps().isEmpty
        isCodexAppRunning = running
        if !running {
            postSwitchRestartHintAccount = nil
        }
    }

    func restartCodexDesktop() async {
        guard !isBusy else { return }
        let target = codexTargetAppName
        isBusy = true
        busyLabel = "重启 \(target)"
        defer {
            isBusy = false
            busyLabel = ""
            refreshCodexAppRunningStatus()
        }

        let runningApps = matchingCodexRunningApps()
        let appURL = runningApps.first?.bundleURL ?? NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.openai.codex") ?? {
            let candidate = URL(fileURLWithPath: "/Applications/\(target).app")
            return FileManager.default.fileExists(atPath: candidate.path) ? candidate : nil
        }()

        for app in runningApps {
            _ = app.terminate()
        }

        if !runningApps.isEmpty {
            var exited = false
            for _ in 0..<20 {
                try? await Task.sleep(nanoseconds: 200_000_000)
                if matchingCodexRunningApps().isEmpty {
                    exited = true
                    break
                }
            }
            if !exited {
                let errMsg = "\(target) 仍在退出中（可能存在未保存窗口），请手动退出后重新打开"
                record(action: "重启 \(target)", success: false, detail: errMsg)
                showBanner(errMsg, isError: true)
                showPopoverFeedback(errMsg, isError: true)
                return
            }
        }

        do {
            if let url = appURL {
                let cfg = NSWorkspace.OpenConfiguration()
                cfg.activates = true
                _ = try await NSWorkspace.shared.openApplication(at: url, configuration: cfg)
            } else {
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
                proc.arguments = ["-a", target]
                try proc.run()
                proc.waitUntilExit()
                guard proc.terminationStatus == 0 else {
                    throw CoreBridgeError.commandFailed("未能打开应用「\(target)」")
                }
            }
            postSwitchRestartHintAccount = nil
            let msg = "已重启 \(target) 桌面端"
            record(action: "重启 \(target)", success: true, detail: msg)
            showBanner(msg, isError: false)
            showPopoverFeedback(msg, isError: false)
        } catch {
            let errMsg = "重启 \(target) 失败：\(error.localizedDescription)"
            record(action: "重启 \(target)", success: false, detail: errMsg)
            showBanner(errMsg, isError: true)
            showPopoverFeedback(errMsg, isError: true)
        }
    }

    func switchAccount(_ name: String) async {
        let ok = await perform(label: "切换到 \(name)") {
            try await bridge.switchAccount(name: name)
        }
        if ok {
            refreshCodexAppRunningStatus()
            if isCodexAppRunning && (uiState?.config.restartApp == false) {
                postSwitchRestartHintAccount = name
            }
        }
    }

    func switchBest() async {
        let targetHint = uiState?.poolSummary?.bestCandidate
        let ok = await perform(label: "一键切到最优号") {
            try await bridge.switchBest()
        }
        if ok {
            refreshCodexAppRunningStatus()
            if isCodexAppRunning && (uiState?.config.restartApp == false) {
                postSwitchRestartHintAccount = uiState?.current ?? targetHint
            }
        }
    }

    func switchBestIfBetter() async {
        guard canMutate else { return }
        if let ps = uiState?.poolSummary, ps.bestCandidateImprovesCurrent != true {
            if let cur = currentAccountSummary, cur.isConfirmedCurrent,
               let pct = cur.primaryPercent, pct > (uiState?.config.thresholdPercent ?? 5) {
                let msg = "当前账号「\(cur.name)」已是最优，无需切换"
                showBanner(msg, isError: false)
                showPopoverFeedback(msg, isError: false)
                return
            }
        }
        await switchBest()
    }

    func clearWatchLogs() async {
        let ok = await perform(label: "清空巡检日志") {
            try await bridge.clearLogs()
        }
        if ok {
            await refreshLogs()
        }
    }

    func syncLaunchAtLoginStatus() {
        let status = SMAppService.mainApp.status
        switch status {
        case .enabled:
            launchAtLoginEnabled = true
            launchAtLoginStatusText = "已开启"
        case .requiresApproval:
            launchAtLoginEnabled = false
            launchAtLoginStatusText = "需在「系统设置 → 通用 → 登录项」中允许"
        case .notRegistered:
            launchAtLoginEnabled = false
            launchAtLoginStatusText = "未开启"
        case .notFound:
            launchAtLoginEnabled = false
            launchAtLoginStatusText = "需安装到「应用程序」目录后启用"
        @unknown default:
            launchAtLoginEnabled = false
            launchAtLoginStatusText = "未知状态"
        }
    }

    func setLaunchAtLogin(_ enabled: Bool) {
        do {
            if enabled {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
            syncLaunchAtLoginStatus()
            showBanner(enabled ? "已开启开机自动启动" : "已关闭开机自动启动", isError: false)
        } catch {
            syncLaunchAtLoginStatus()
            showBanner("设置开机自启失败：\(error.localizedDescription)（如未在「应用程序」目录运行请先安装）", isError: true)
        }
    }

    func addAccount(name: String, plan: String, forceRebind: Bool) async -> Bool {
        await perform(label: "登记账号 \(name)") {
            try await bridge.addAccount(name: name, plan: plan, forceRebind: forceRebind)
        }
    }

    func maybeRefreshCurrentAccount() async {
        guard canMutate, !isRefreshingCurrent else { return }
        guard let state = uiState, state.currentConfirmed, state.config.cliQuota else { return }
        let interval = TimeInterval(state.config.currentRefreshIntervalSeconds)
        guard interval > 0 else { return }
        if let last = lastCurrentRefreshAt, Date().timeIntervalSince(last) < interval {
            return
        }
        isRefreshingCurrent = true
        defer { isRefreshingCurrent = false }
        do {
            let res = try await bridge.refreshCurrent()
            lastCurrentRefreshAt = Date()
            if res.updated == true {
                await refresh(silent: true)
            }
            if res.needsAutoSwitch == true {
                await watchNow(forceOnline: false)
            }
        } catch {
            lastCurrentRefreshAt = Date()
        }
    }

    func watchNow(forceOnline: Bool = true) async {
        let ok = await perform(label: "执行巡检") {
            try await bridge.watchNow(forceOnline: forceOnline)
        }
        if ok {
            lastCurrentRefreshAt = Date()
        }
        await refreshLogs()
    }

    func igniteAccount(_ name: String) async {
        _ = await perform(label: "点火 \(name)") {
            try await bridge.igniteAccount(name: name, force: true)
        }
    }

    func igniteDueAll() async {
        _ = await perform(label: "点火到期账号") {
            try await bridge.igniteDueAll()
        }
    }

    func resetIgniteBackoff(name: String? = nil) async {
        let label = name.map { "重置 \($0) 点火退避" } ?? "重置全部点火退避"
        _ = await perform(label: label) {
            try await bridge.resetIgniteBackoff(name: name)
        }
    }

    func toggleIgniteEnabled() async {
        let current = uiState?.config.igniteEnabled ?? false
        let next = !current
        _ = await perform(label: next ? "开启点火开关" : "关闭点火开关") {
            try await bridge.updateConfig(patch: ["ignite_enabled": next])
        }
    }

    func toggleAutoSwitchEnabled() async {
        let current = uiState?.config.autoSwitchEnabled ?? true
        let next = !current
        _ = await perform(label: next ? "开启自动切号" : "关闭自动切号") {
            try await bridge.updateConfig(patch: ["auto_switch_enabled": next])
        }
    }

    func saveConfig(_ config: SwitcherConfig) async -> Bool {
        await perform(label: "保存配置") {
            try await bridge.updateConfig(patch: config.toPatchDictionary())
        }
    }

    func setPlan(name: String, plan: String) async -> Bool {
        await perform(label: "更新 \(name) 套餐") {
            try await bridge.setPlan(name: name, plan: plan)
        }
    }

    func removeAccount(name: String, force: Bool) async -> Bool {
        await perform(label: "删除账号 \(name)") {
            try await bridge.removeAccount(name: name, force: force)
        }
    }

    func recover(name: String?, register: Bool, forceRebind: Bool, clearNoLogin: Bool) async -> Bool {
        await perform(label: "执行人工恢复") {
            try await bridge.recover(name: name, register: register, forceRebind: forceRebind, clearNoLogin: clearNoLogin)
        }
    }

    func cleanTmp() async {
        _ = await perform(label: "清理残留临时文件") {
            try await bridge.cleanTmp()
        }
    }

    func clearError() async {
        _ = await perform(label: "清除最近失败提示") {
            try await bridge.clearError()
        }
    }

    func installLaunchd(interval: Int) async {
        _ = await perform(label: "安装后台巡检") {
            try await bridge.launchdInstall(interval: interval)
        }
        await refreshLogs()
    }

    func uninstallLaunchd() async {
        _ = await perform(label: "停用并卸载后台巡检") {
            try await bridge.launchdUninstall()
        }
    }
}
