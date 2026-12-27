import AppKit
import SwiftUI
import UniformTypeIdentifiers

private enum SettingsTab: String, CaseIterable, Identifiable {
    case appearance
    case switching
    case ignite
    case resumeAndBackup

    var id: String { rawValue }

    var title: String {
        switch self {
        case .appearance: return "外观与热键"
        case .switching: return "切号与刷新"
        case .ignite: return "自动点火"
        case .resumeAndBackup: return "更新与备份"
        }
    }
}

private final class SettingsViewModel: ObservableObject {
    @Published var draft = SwitcherConfig()
    @Published var loadedOnce = false
    @Published var selectedTab: SettingsTab = .appearance
}

struct SettingsView: View {
    @ObservedObject var appState: AppState
    @StateObject private var vm = SettingsViewModel()

    private var savedConfig: SwitcherConfig {
        appState.uiState?.config ?? SwitcherConfig()
    }
    private var isDirty: Bool {
        vm.loadedOnce && vm.draft != savedConfig
    }

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            tabBar
            Divider()
            HStack(spacing: 0) {
                Spacer(minLength: 0)
                Form {
                    switch vm.selectedTab {
                    case .appearance:
                        appearanceSection
                    case .switching:
                        switchingSection
                    case .ignite:
                        igniteSection
                    case .resumeAndBackup:
                        resumeAndBackupSection
                    }
                }
                .formStyle(.grouped)
                .frame(maxWidth: 740)
                Spacer(minLength: 0)
            }
        }
        .onAppear { syncFromState() }
        .onChange(of: appState.uiState?.config) { _, _ in
            if !isDirty { syncFromState() }
        }
    }

    private var tabBar: some View {
        HStack {
            Picker("设置分组", selection: $vm.selectedTab) {
                ForEach(SettingsTab.allCases) { tab in
                    Text(tab.title).tag(tab)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(maxWidth: 480)
            Spacer()
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 8)
        .background(Color(NSColor.controlBackgroundColor).opacity(0.45))
    }

    @ViewBuilder
    private var appearanceSection: some View {
        Section("界面与外观（即时生效）") {
            Picker("外观主题", selection: $appState.appearanceMode) {
                ForEach(AppAppearanceMode.allCases) { mode in
                    Text(mode.title).tag(mode)
                }
            }
            Picker("菜单栏显示样式", selection: $appState.menuBarDisplayMode) {
                ForEach(MenuBarDisplayMode.allCases) { mode in
                    Text(mode.title).tag(mode)
                }
            }
            Picker("备用账号默认视图", selection: $appState.accountListStyle) {
                ForEach(AccountListStyle.allCases) { style in
                    Text(style.title).tag(style)
                }
            }
            Text("紧凑模式可防止 MacBook 刘海屏挤掉图标；悬停可查看完整账号名、账号池健康与重置倒计时。")
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 2)
        }

        Section("常驻与快捷键（即时生效）") {
            Toggle(isOn: Binding(
                get: { appState.launchAtLoginEnabled },
                set: { appState.setLaunchAtLogin($0) }
            )) {
                settingLabel("登录 macOS 时自动启动（开机自启）", sub: "状态：\(appState.launchAtLoginStatusText)")
            }
            Toggle(isOn: $appState.globalHotKeysEnabled) {
                settingLabel("启用全局快捷键", sub: "⌥⇧C 唤出/收起菜单栏 · ⌥⇧S 智能切到最优号（无需辅助功能权限）")
            }
            Toggle(isOn: $appState.launchSilentlyInMenuBar) {
                settingLabel("启动时静默驻留菜单栏", sub: "开启后下次启动/开机自启不自动弹出主窗口，仅在右上角菜单栏驻留。")
            }
            Toggle(isOn: $appState.hideDockWhenClosed) {
                settingLabel("关闭主窗口后自动隐藏 Dock 图标", sub: "纯菜单栏模式，点菜单栏「打开面板」时自动恢复 Dock 图标。")
            }
        }
    }

    @ViewBuilder
    private var switchingSection: some View {
        Section {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "exclamationmark.shield.fill")
                    .foregroundColor(.orange)
                    .font(.title3)
                Text("合规风险提示：多账号轮换、自动切换、窗口重置后点火以及在线额度查询（内部非公开接口）可能违反 OpenAI 服务条款中禁止规避用量限制的规定，存在限流或封禁风险。点火与在线额度默认关闭，开启即代表由使用者自行承担风险。")
                    .font(.caption)
                    .foregroundColor(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, 4)
        }

        Section("自动切换策略") {
            Toggle(isOn: $vm.draft.autoSwitchEnabled) {
                settingLabel("启用自动切号（auto_switch_enabled）", sub: "关闭后后台巡检只刷新额度与通知，绝不自动切换当前账号。")
            }
            Toggle(isOn: $vm.draft.allowFreeFallback) {
                settingLabel("允许自动降级到 Free 单窗口账号（allow_free_fallback）", sub: "默认关闭，避免付费 Plus/Pro 账号冷却时静默切回 Free 主号。")
            }

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("自动切换阈值")
                    Spacer()
                    Text("≤ \(Int(vm.draft.thresholdPercent))%")
                        .monospacedDigit()
                        .foregroundColor(.accentColor)
                        .fontWeight(.semibold)
                }
                Slider(value: $vm.draft.thresholdPercent, in: 0...100, step: 1)
            }
            .padding(.vertical, 2)

            VStack(alignment: .leading, spacing: 4) {
                Picker("选号轮换策略（rotation_strategy）", selection: $vm.draft.rotationStrategy) {
                    Text("默认均衡（5h 剩余优先）").tag("balanced")
                    Text("周额度均衡（周剩余优先）").tag("weekly_first")
                    Text("快重置优先（先用即将重置窗口）").tag("soonest_reset")
                }
                Text(rotationStrategyHint(vm.draft.rotationStrategy))
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, 2)
        }
        .disabled(!appState.canMutate)

        Section("双频刷新与额度源") {
            Toggle(isOn: $vm.draft.cliQuota) {
                settingLabel("官方 Codex CLI 实时查额（cli_quota，推荐）", sub: "通过官方 codex app-server 读取当前活跃号精准 5h/周额度，零内部接口风险。")
            }
            Picker("当前号高频刷新（官方 CLI）", selection: $vm.draft.currentRefreshIntervalSeconds) {
                Text("关闭").tag(0)
                Text("每 30 秒").tag(30)
                Text("每 60 秒（推荐）").tag(60)
                Text("每 2 分钟").tag(120)
                Text("每 5 分钟").tag(300)
            }
            .disabled(!vm.draft.cliQuota)

            Toggle(isOn: $vm.draft.onlineQuota) {
                settingLabel("启用在线额度查询（online_quota）", sub: "调用 chatgpt.com/backend-api/wham/usage 内部接口，备用号台账更准；未实机保证长期可用。")
            }
            Picker("备用号在线查额冷却（online_quota）", selection: $vm.draft.onlineQuotaIntervalSeconds) {
                Text("每 1 分钟").tag(60)
                Text("每 3 分钟").tag(180)
                Text("每 5 分钟（推荐）").tag(300)
                Text("每 10 分钟").tag(600)
                Text("每 15 分钟").tag(900)
            }
            .disabled(!vm.draft.onlineQuota)

            HStack {
                Text("额度样本最大有效期（秒）")
                Spacer()
                Stepper(value: $vm.draft.quotaMaxAgeSeconds, in: 60...86400, step: 60) {
                    Text("\(Int(vm.draft.quotaMaxAgeSeconds)) 秒（\(Int(vm.draft.quotaMaxAgeSeconds / 60)) 分钟）")
                        .monospacedDigit()
                }
            }
        }
        .disabled(!appState.canMutate)

        Section("系统通知（细粒度控制）") {
            Toggle(isOn: $vm.draft.notifyOnEvents) {
                settingLabel("启用关键事件系统通知（总开关）", sub: "关闭后所有 macOS 事件通知静音。")
            }
            Group {
                Toggle("自动切换完成时通知", isOn: $vm.draft.notifyOnSwitch)
                Toggle("账号池全部耗尽时告警", isOn: $vm.draft.notifyOnExhausted)
                Toggle("备用号额度恢复时通知", isOn: $vm.draft.notifyOnRecovery)
            }
            .disabled(!vm.draft.notifyOnEvents)

            Stepper(value: $vm.draft.preResetNotifyMinutes, in: 0...60, step: 5) {
                HStack {
                    Text("重置前提前预警")
                    Spacer()
                    Text(vm.draft.preResetNotifyMinutes == 0 ? "关闭" : "提前 \(vm.draft.preResetNotifyMinutes) 分钟")
                        .monospacedDigit()
                }
            }
            .disabled(!vm.draft.notifyOnEvents)
        }
        .disabled(!appState.canMutate)
    }

    @ViewBuilder
    private var igniteSection: some View {
        Section("自动点火策略") {
            Toggle("启用点火总开关（ignite_enabled）", isOn: $vm.draft.igniteEnabled)
            HStack(spacing: 8) {
                TextField("点火模型名称（ignite_model）", text: $vm.draft.igniteModel)
                    .disabled(!vm.draft.igniteEnabled)
                if let models = appState.uiState?.availableModels, !models.isEmpty {
                    Menu {
                        ForEach(models) { m in
                            Button {
                                vm.draft.igniteModel = m.slug
                            } label: {
                                if m.displayName == m.slug {
                                    Text(m.slug)
                                } else {
                                    Text("\(m.slug)（\(m.displayName)）")
                                }
                            }
                        }
                    } label: {
                        Label("从本机模型选", systemImage: "chevron.down.circle")
                            .font(.caption)
                    }
                    .fixedSize()
                    .disabled(!vm.draft.igniteEnabled)
                }
            }
            Text("须填 API 模型 slug，如 gpt-6.3-astra（小写连字符，不能含空格）；修改后保存会自动解除既有退避。")
                .font(.caption)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if vm.draft.igniteModel.rangeOfCharacter(from: .whitespacesAndNewlines) != nil {
                Label("当前模型名称包含空格，请求会被拒绝，请改为小写连字符 slug（如 gpt-6.3-astra）", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack {
                Picker("静默开始时间（时）", selection: $vm.draft.quietStartHour) {
                    ForEach(0..<24, id: \.self) { h in Text("\(h):00").tag(h) }
                }
                Picker("静默结束时间（时）", selection: $vm.draft.quietEndHour) {
                    ForEach(0..<24, id: \.self) { h in Text("\(h):00").tag(h) }
                }
            }

            Stepper(value: $vm.draft.igniteMaxFailures, in: 1...10) {
                HStack {
                    Text("单窗口最大失败次数")
                    Spacer()
                    Text("\(vm.draft.igniteMaxFailures) 次").monospacedDigit()
                }
            }

            Stepper(value: $vm.draft.igniteBackoffSeconds, in: 0...86400, step: 60) {
                HStack {
                    Text("失败基础退避时间")
                    Spacer()
                    Text("\(Int(vm.draft.igniteBackoffSeconds)) 秒（\(Int(vm.draft.igniteBackoffSeconds / 60)) 分钟）")
                        .monospacedDigit()
                }
            }

            Picker("多号错峰点火间隔", selection: $vm.draft.igniteStaggerMinutes) {
                Text("关闭（同时点火）").tag(0)
                Text("错开 30 分钟").tag(30)
                Text("错开 60 分钟").tag(60)
                Text("错开 90 分钟").tag(90)
                Text("错开 120 分钟").tag(120)
            }
        }
        .disabled(!appState.canMutate)

        if let sched = appState.uiState?.igniteSchedule, !sched.isEmpty {
            Section("下一轮点火排程预览") {
                ForEach(sched) { item in
                    HStack(spacing: 10) {
                        Text(item.account)
                            .font(.callout.weight(.medium))
                            .frame(width: 72, alignment: .leading)
                        if item.offsetMinutes > 0 {
                            Text("+\(item.offsetMinutes)m")
                                .font(.caption2.monospacedDigit())
                                .foregroundColor(.secondary)
                        }
                        Text(item.statusText)
                            .font(.caption)
                            .foregroundColor(item.inBackoff ? .orange : (item.delayedByQuiet ? .secondary : .primary))
                        Spacer()
                    }
                }
            }
        }

        Section("自定义点火命令") {
            CommandListEditor(
                title: "自定义点火命令（ignite_command，参数列表）",
                hint: "留空则使用内置请求；优先于 ignite_model。严禁 shell 字符串，按程序+参数逐项填写。",
                items: $vm.draft.igniteCommand
            )
        }
        .disabled(!appState.canMutate)
    }

    @ViewBuilder
    private var resumeAndBackupSection: some View {
        Section("应用更新（GitHub Releases）") {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("当前版本：v\(appState.updater.currentVersion)")
                        .font(.callout.weight(.medium))
                    Text(updateStatusSummary)
                        .font(.caption2)
                        .foregroundColor(updateStatusColor)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                Button {
                    Task { await appState.updater.checkForUpdates(silent: false) }
                } label: {
                    if case .checking = appState.updater.status {
                        ProgressView().controlSize(.small)
                    } else {
                        Text("检查更新")
                    }
                }
                .disabled(appState.updater.isBusy)
            }

            Toggle("启动时自动检查 GitHub Releases 新版本", isOn: $appState.autoCheckUpdates)

            if let rel = appState.updater.availableRelease {
                VStack(alignment: .leading, spacing: 8) {
                    Text("发现新版本：\(rel.tagName)")
                        .font(.callout.weight(.semibold))
                        .foregroundColor(.accentColor)
                    if !rel.notes.isEmpty {
                        Text(rel.notes)
                            .font(.caption2)
                            .foregroundColor(.secondary)
                            .lineLimit(6)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    HStack(spacing: 10) {
                        Button {
                            Task { await appState.updater.downloadAndInstall(rel) }
                        } label: {
                            Label("下载并覆盖更新", systemImage: "arrow.down.circle.fill")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(appState.updater.isBusy)

                        Button("在 GitHub 查看") {
                            NSWorkspace.shared.open(rel.htmlURL)
                        }
                    }
                }
                .padding(.vertical, 4)
            }
        }

        Section("自动切换后续跑") {
            Toggle("自动切换后重启 Codex 桌面版（restart_app）", isOn: $vm.draft.restartApp)
            TextField("Codex 桌面版应用名（codex_app_name）", text: $vm.draft.codexAppName)
            Toggle("自动切换后执行续跑（auto_resume）", isOn: $vm.draft.autoResume)
            TextField("续跑提示词（resume_message）", text: $vm.draft.resumeMessage)

            CommandListEditor(
                title: "自定义续跑命令（resume_command，参数列表）",
                hint: "未配置时将尝试重启桌面版并发送系统通知提醒手动发送续跑消息。",
                items: $vm.draft.resumeCommand
            )
        }
        .disabled(!appState.canMutate)

        Section("脱敏配置备份与恢复") {
            Text("导出内容包含 config.json 策略与各账号的套餐、分组、备注、仅手动、置顶标签；严格不含任何 Keychain 凭据或 account_id，换机重装可秒还原。")
                .font(.caption)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 2)

            HStack(spacing: 12) {
                Button {
                    exportProfile()
                } label: {
                    Label("导出脱敏配置…", systemImage: "square.and.arrow.up")
                }

                Button {
                    importProfile()
                } label: {
                    Label("导入配置备份…", systemImage: "square.and.arrow.down")
                }
                .disabled(!appState.canMutate)
            }
            .padding(.vertical, 2)
        }
    }

    private func settingLabel(_ title: String, sub: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
            Text(sub)
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 2)
    }

    private var headerBar: some View {
        HStack {
            Text("自动化策略经严格类型校验并原子写入 ~/.codex-switcher/config.json（保留未知字段）。")
                .font(.caption)
                .foregroundColor(.secondary)
            Spacer()
            if isDirty {
                StatusBadge(text: "有未保存修改", color: .orange, icon: "pencil.circle.fill")
            }
            Button("重置") {
                syncFromState()
            }
            .disabled(!isDirty || appState.isBusy)

            Button("保存设置") {
                Task {
                    if await appState.saveConfig(vm.draft) {
                        syncFromState()
                    }
                }
            }
            .buttonStyle(.borderedProminent)
            .disabled(!isDirty || !appState.canMutate)
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 10)
    }

    private var updateStatusSummary: String {
        switch appState.updater.status {
        case .idle:
            return "通过 SHA-256 与代码签名校验后自动覆盖安装并重启。"
        case .checking:
            return "正在检查 GitHub Releases 最新版本…"
        case .upToDate(let latest):
            return "已是最新版本（最新：v\(latest)）"
        case .available(let info):
            return "发现可用新版本 v\(info.version)，可一键校验并覆盖更新。"
        case .downloading(let msg):
            return msg
        case .installing:
            return "校验通过，正在退出旧版并覆盖安装重启…"
        case .failed(let err):
            return err
        }
    }

    private var updateStatusColor: Color {
        switch appState.updater.status {
        case .failed: return .red
        case .available: return .accentColor
        case .upToDate: return .green
        default: return .secondary
        }
    }

    private func rotationStrategyHint(_ strategy: String) -> String {
        switch strategy {
        case "weekly_first":
            return "优先切换周剩余最高的同档账号，防止单个账号周额度过早耗尽。"
        case "soonest_reset":
            return "优先消耗即将重置但仍有余额的 5 小时窗口，避免额度过期浪费。"
        default:
            return "优先选择 5 小时剩余最多的同档账号，同分再看周剩余更高与账号名正序。"
        }
    }

    private func syncFromState() {
        guard let cfg = appState.uiState?.config else { return }
        vm.draft = cfg
        vm.loadedOnce = true
    }

    private func exportProfile() {
        Task {
            do {
                let json = try await appState.exportProfileJSON()
                let panel = NSSavePanel()
                let df = DateFormatter()
                df.dateFormat = "yyyyMMdd-HHmm"
                panel.nameFieldStringValue = "codex-switcher-profile-\(df.string(from: Date())).json"
                panel.allowedContentTypes = [.json]
                if panel.runModal() == .OK, let url = panel.url {
                    try json.write(to: url, atomically: true, encoding: .utf8)
                    appState.showBanner("已导出脱敏配置：\(url.lastPathComponent)", isError: false)
                }
            } catch {
                appState.showBanner("导出失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    private func importProfile() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            do {
                let data = try Data(contentsOf: url)
                Task {
                    if await appState.importProfileJSON(data) {
                        syncFromState()
                    }
                }
            } catch {
                appState.showBanner("读取备份文件失败：\(error.localizedDescription)", isError: true)
            }
        }
    }
}

private final class CommandListEditorVM: ObservableObject {
    @Published var newArg = ""
}

struct CommandListEditor: View {
    let title: String
    let hint: String
    @Binding var items: [String]
    @StateObject private var vm = CommandListEditorVM()

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.callout.weight(.medium))
            Text(hint)
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            if items.isEmpty {
                Text("（未配置）")
                    .font(.caption)
                    .foregroundColor(.secondary)
            } else {
                ForEach(items.indices, id: \.self) { idx in
                    HStack(spacing: 6) {
                        Text("[\(idx)]")
                            .font(.caption.monospaced())
                            .foregroundColor(.secondary)
                            .frame(width: 28, alignment: .leading)
                        TextField("参数", text: $items[idx])
                            .font(.system(.caption, design: .monospaced))
                            .textFieldStyle(.roundedBorder)
                        Button {
                            items.remove(at: idx)
                        } label: {
                            Image(systemName: "minus.circle.fill")
                                .foregroundColor(.red)
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }

            HStack(spacing: 6) {
                TextField("添加参数（例如 /usr/bin/python3）", text: $vm.newArg)
                    .font(.system(.caption, design: .monospaced))
                    .textFieldStyle(.roundedBorder)
                Button("添加") {
                    let trimmed = vm.newArg.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !trimmed.isEmpty else { return }
                    items.append(trimmed)
                    vm.newArg = ""
                }
                .controlSize(.small)
                .disabled(vm.newArg.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(.vertical, 4)
    }
}
