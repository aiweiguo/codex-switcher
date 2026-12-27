import AppKit
import SwiftUI
import UniformTypeIdentifiers

private final class SettingsViewModel: ObservableObject {
    @Published var draft = SwitcherConfig()
    @Published var loadedOnce = false
    @Published var showCustomIgniteCommand = false
    @Published var showCustomResumeCommand = false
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
        ZStack(alignment: .bottom) {
            VStack(spacing: 0) {
                tabBar
                Divider()
                HStack(spacing: 0) {
                    Spacer(minLength: 0)
                    Form {
                        switch appState.selectedSettingsTab {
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
                    .contentMargins(.bottom, isDirty ? 72 : 12, for: .scrollContent)
                    Spacer(minLength: 0)
                }
            }

            if isDirty {
                unsavedBar
                    .padding(.bottom, 16)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.18), value: isDirty)
        .onAppear { syncFromState() }
        .onChange(of: appState.uiState?.config) { _, _ in
            if !isDirty { syncFromState() }
        }
    }

    private var tabBar: some View {
        HStack {
            Spacer(minLength: 0)
            Picker("设置分组", selection: $appState.selectedSettingsTab) {
                ForEach(SettingsTab.allCases) { tab in
                    Text(tab.title).tag(tab)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(maxWidth: 460)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 10)
        .background(Color(NSColor.controlBackgroundColor).opacity(0.45))
    }

    private var unsavedBar: some View {
        HStack(spacing: 12) {
            Image(systemName: "pencil.circle.fill")
                .foregroundColor(.orange)
            Text("有未保存的设置修改")
                .font(.callout.weight(.medium))
            Spacer(minLength: 16)
            Button("重置") {
                syncFromState()
            }
            .controlSize(.small)
            .disabled(appState.isBusy)

            Button("保存设置") {
                Task {
                    if await appState.saveConfig(vm.draft) {
                        syncFromState()
                    }
                }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(!appState.canMutate)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .frame(maxWidth: 520)
        .background(.regularMaterial)
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.orange.opacity(0.35), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .shadow(color: .black.opacity(0.14), radius: 10, y: 4)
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
            Text("紧凑模式可防止刘海屏遮挡图标，悬停可查看完整信息。")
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
                settingLabel("开机自动启动", sub: "状态：\(appState.launchAtLoginStatusText)")
            }
            Toggle(isOn: $appState.globalHotKeysEnabled) {
                settingLabel("全局快捷键", sub: "⌥⇧C 唤出菜单栏 · ⌥⇧S 切到最优号")
            }
            Toggle(isOn: $appState.launchSilentlyInMenuBar) {
                settingLabel("启动时仅驻留菜单栏", sub: "启动时不自动弹出主窗口。")
            }
            Toggle(isOn: $appState.hideDockWhenClosed) {
                settingLabel("关闭窗口后隐藏程序坞图标", sub: "点菜单栏「打开面板」时自动恢复。")
            }
        }
    }

    @ViewBuilder
    private var switchingSection: some View {
        Section("自动切换策略") {
            Toggle(isOn: $vm.draft.autoSwitchEnabled) {
                settingLabel("启用自动切号", sub: "关闭后仅刷新额度与提醒，不自动切换。")
            }
            Toggle(isOn: $vm.draft.allowFreeFallback) {
                settingLabel("允许降级到免费账号", sub: "关闭时不会在付费号耗尽后切回免费号。")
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
                Picker("选号轮换策略", selection: $vm.draft.rotationStrategy) {
                    Text("均衡优先（5 小时剩余）").tag("balanced")
                    Text("周额度优先").tag("weekly_first")
                    Text("快重置优先").tag("soonest_reset")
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
                settingLabel("官方客户端实时查额（推荐）", sub: "通过官方接口读取当前号额度，安全稳定。")
            }
            Picker("当前号自动刷新", selection: $vm.draft.currentRefreshIntervalSeconds) {
                Text("关闭").tag(0)
                Text("每 30 秒").tag(30)
                Text("每 60 秒（推荐）").tag(60)
                Text("每 2 分钟").tag(120)
                Text("每 5 分钟").tag(300)
            }
            .disabled(!vm.draft.cliQuota)

            Toggle(isOn: $vm.draft.onlineQuota) {
                settingLabel("启用备用号在线查额", sub: "同步查看备用号实时额度（非公开接口，按需开启）。")
            }
            Picker("备用号刷新冷却", selection: $vm.draft.onlineQuotaIntervalSeconds) {
                Text("每 1 分钟").tag(60)
                Text("每 3 分钟").tag(180)
                Text("每 5 分钟（推荐）").tag(300)
                Text("每 10 分钟").tag(600)
                Text("每 15 分钟").tag(900)
            }
            .disabled(!vm.draft.onlineQuota)

            Stepper(value: $vm.draft.quotaMaxAgeSeconds, in: 60...86400, step: 60) {
                HStack {
                    Text("额度缓存有效期")
                    Spacer()
                    Text("\(Int(vm.draft.quotaMaxAgeSeconds)) 秒（\(Int(vm.draft.quotaMaxAgeSeconds / 60)) 分钟）")
                        .monospacedDigit()
                }
            }
        }
        .disabled(!appState.canMutate)

        Section("系统通知") {
            Toggle(isOn: $vm.draft.notifyOnEvents) {
                settingLabel("开启关键事件通知", sub: "关闭后静音所有系统通知。")
            }
            Group {
                Toggle("自动切换完成时通知", isOn: $vm.draft.notifyOnSwitch)
                Toggle("账号池全部耗尽时告警", isOn: $vm.draft.notifyOnExhausted)
                Toggle("备用号额度恢复时通知", isOn: $vm.draft.notifyOnRecovery)
            }
            .disabled(!vm.draft.notifyOnEvents)

            Stepper(value: $vm.draft.preResetNotifyMinutes, in: 0...60, step: 5) {
                HStack {
                    Text("重置前提前提醒")
                    Spacer()
                    Text(vm.draft.preResetNotifyMinutes == 0 ? "关闭" : "提前 \(vm.draft.preResetNotifyMinutes) 分钟")
                        .monospacedDigit()
                }
            }
            .disabled(!vm.draft.notifyOnEvents)
        }
        .disabled(!appState.canMutate)

        Section("切号后动作") {
            Toggle("切号后自动重启 Codex", isOn: $vm.draft.restartApp)
            TextField("Codex 应用名称", text: $vm.draft.codexAppName)
            Toggle("切号后自动续跑", isOn: $vm.draft.autoResume)
            TextField("续跑提示词", text: $vm.draft.resumeMessage)
                .disabled(!vm.draft.autoResume)

            DisclosureGroup("高级：自定义续跑命令", isExpanded: $vm.showCustomResumeCommand) {
                CommandListEditor(
                    title: "",
                    hint: "留空时仅重启应用并发送系统提醒。",
                    items: $vm.draft.resumeCommand
                )
            }
        }
        .disabled(!appState.canMutate)

        Section {
            HStack(spacing: 6) {
                Image(systemName: "exclamationmark.shield")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                Text("风险提示：自动轮换、点火与在线查额涉及非公开接口，可能触发限流或风控，开启即自行承担风险。")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder
    private var igniteSection: some View {
        Section("自动点火策略") {
            Toggle("启用自动点火", isOn: $vm.draft.igniteEnabled)
            HStack(spacing: 8) {
                TextField("点火模型", text: $vm.draft.igniteModel)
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
            Text("填写模型代号（如 gpt-6.3-astra，勿含空格）；修改保存后自动解除退避。")
                .font(.caption)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if vm.draft.igniteModel.rangeOfCharacter(from: .whitespacesAndNewlines) != nil {
                Label("模型代号不能包含空格，请改为小写连字符格式。", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack {
                Picker("静默开始", selection: $vm.draft.quietStartHour) {
                    ForEach(0..<24, id: \.self) { h in Text("\(h):00").tag(h) }
                }
                Picker("静默结束", selection: $vm.draft.quietEndHour) {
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

        Section {
            DisclosureGroup("高级：自定义点火命令", isExpanded: $vm.showCustomIgniteCommand) {
                CommandListEditor(
                    title: "",
                    hint: "留空则使用内置请求；按程序与参数逐项填写。",
                    items: $vm.draft.igniteCommand
                )
            }
        }
        .disabled(!appState.canMutate)
    }

    @ViewBuilder
    private var resumeAndBackupSection: some View {
        Section("应用更新") {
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

            Toggle("启动时自动检查新版本", isOn: $appState.autoCheckUpdates)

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

        Section("配置备份与恢复") {
            Text("包含策略设置及账号套餐、分组、备注和置顶信息，不含任何登录凭证。")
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

    private var updateStatusSummary: String {
        switch appState.updater.status {
        case .idle:
            return "校验签名与完整性后自动覆盖安装并重启。"
        case .checking:
            return "正在检查最新版本…"
        case .upToDate(let latest):
            if latest == appState.updater.currentVersion {
                return "已是最新版本（v\(latest)）"
            }
            return "已是最新版本"
        case .available(let info):
            return "发现新版本 v\(info.version)，可一键覆盖更新。"
        case .downloading(let msg):
            return msg
        case .installing:
            return "校验通过，正在覆盖安装并重启…"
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
            return "优先选择周剩余最高的账号。"
        case "soonest_reset":
            return "优先消耗即将重置的 5 小时窗口。"
        default:
            return "优先选择 5 小时剩余最多的账号。"
        }
    }

    private func syncFromState() {
        guard let cfg = appState.uiState?.config else { return }
        vm.draft = cfg
        if !cfg.igniteCommand.isEmpty { vm.showCustomIgniteCommand = true }
        if !cfg.resumeCommand.isEmpty { vm.showCustomResumeCommand = true }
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
            if !title.isEmpty {
                Text(title)
                    .font(.callout.weight(.medium))
            }
            if !hint.isEmpty {
                Text(hint)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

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
