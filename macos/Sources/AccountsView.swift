import SwiftUI

private final class AccountsViewModel: ObservableObject {
    @Published var editingPlanAccount: AccountSummary?
    @Published var pendingDeleteAccount: AccountSummary?
    @Published var backupFilter: String = "__all__"
}

struct AccountsView: View {
    @ObservedObject var appState: AppState
    @StateObject private var vm = AccountsViewModel()

    private var state: UIStateResponse? { appState.uiState }
    private var currentAccount: AccountSummary? { appState.currentAccountSummary }
    private var backupAccounts: [AccountSummary] { appState.backupAccounts }
    private var availableGroups: [String] {
        let gs = Set(backupAccounts.map { $0.group.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty })
        return gs.sorted()
    }
    private var filteredBackupAccounts: [AccountSummary] {
        let threshold = state?.config.thresholdPercent ?? 5
        switch vm.backupFilter {
        case "__all__":
            return backupAccounts
        case "__available__":
            return backupAccounts.filter { acct in
                guard let p = acct.primaryPercent else { return false }
                return p > threshold && (acct.isSingleWindow || (acct.effectiveWeekly ?? 1) > 0)
            }
        case "__exhausted__":
            return backupAccounts.filter { acct in
                guard let p = acct.primaryPercent else { return false }
                return p <= threshold || (!acct.isSingleWindow && (acct.effectiveWeekly ?? 1) <= 0)
            }
        case "__manual__":
            return backupAccounts.filter { !$0.autoSwitchEnabled }
        default:
            if vm.backupFilter.hasPrefix("group:") {
                let target = String(vm.backupFilter.dropFirst("group:".count))
                return backupAccounts.filter { $0.group.trimmingCharacters(in: .whitespacesAndNewlines) == target }
            }
            return backupAccounts
        }
    }
    private var isEmptyAccounts: Bool {
        (state?.accounts.isEmpty ?? true) && state?.stateError == nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                bannersSection

                if isEmptyAccounts {
                    onboardingCard
                } else {
                    if let ps = state?.poolSummary, ps.totalCount > 0 {
                        poolSummaryBanner(ps)
                    }
                    if let cur = currentAccount {
                        heroCard(cur)
                    } else if let state = state {
                        unselectedHeroCard(state)
                    }
                    backupAccountsSection
                }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 16)
        }
        .sheet(isPresented: $appState.showAddSheet) {
            AddAccountSheet(appState: appState)
        }
        .sheet(isPresented: $appState.showRecoverSheet) {
            RecoverSheet(appState: appState)
        }
        .sheet(item: $vm.editingPlanAccount) { acct in
            EditAccountSheet(appState: appState, account: acct)
        }
        .alert(
            "确认删除账号「\(vm.pendingDeleteAccount?.name ?? "")」？",
            isPresented: Binding(
                get: { vm.pendingDeleteAccount != nil },
                set: { if !$0 { vm.pendingDeleteAccount = nil } }
            ),
            presenting: vm.pendingDeleteAccount
        ) { acct in
            Button("取消", role: .cancel) {}
            Button(acct.isCurrent ? "强制删除" : "删除", role: .destructive) {
                Task { _ = await appState.removeAccount(name: acct.name, force: acct.isCurrent) }
            }
        } message: { acct in
            if acct.isCurrent {
                Text("这是当前台账账号。删除会同时移除系统钥匙串中的快照和台账条目，并清空当前号确认状态（不影响本地登录状态）。")
            } else {
                Text("删除会同时移除该账号在系统钥匙串中的快照和台账条目，操作不可撤销。")
            }
        }
    }

    private var refreshPolicyTooltip: String {
        let cliPart: String = {
            guard let cfg = state?.config, cfg.cliQuota, cfg.currentRefreshIntervalSeconds > 0 else {
                return "当前号自动刷新已关闭"
            }
            return "当前号每 \(cfg.currentRefreshIntervalSeconds) 秒刷新"
        }()
        let oqPart: String = {
            guard let cfg = state?.config, cfg.onlineQuota else {
                return "备用号在线查额已关闭"
            }
            let mins = max(1, cfg.onlineQuotaIntervalSeconds / 60)
            return "备用号每 \(mins) 分钟刷新"
        }()
        return "\(cliPart) · \(oqPart) · 未知额度不推算"
    }

    @ViewBuilder
    private var bannersSection: some View {
        if let state = state {
            if let sErr = state.stateError {
                AlertBannerCard(
                    title: "台账文件异常（已停止写入）",
                    message: sErr,
                    tint: .red,
                    systemImage: "exclamationmark.octagon.fill",
                    actionTitle: "打开目录"
                ) {
                    appState.openInFinder(path: state.paths.homeDir)
                }
            }

            if let cErr = state.configError {
                AlertBannerCard(
                    title: "配置文件异常（已停止写入）",
                    message: cErr,
                    tint: .red,
                    systemImage: "exclamationmark.octagon.fill",
                    actionTitle: "打开目录"
                ) {
                    appState.openInFinder(path: state.paths.homeDir)
                }
            }

            if let pending = state.pending {
                pendingRecoveryCard(pending: pending, auth: state.authStatus)
            }

            if let err = state.lastError {
                AlertBannerCard(
                    title: "最近失败：[\(err.stage) / \(err.code)]",
                    message: "\(err.message)\(err.at != nil ? "（\(StatusPalette.formatTimestamp(err.at))）" : "")",
                    tint: .red,
                    systemImage: "xmark.circle.fill",
                    actionTitle: state.pending == nil ? "忽略并清除" : nil
                ) {
                    Task { await appState.clearError() }
                }
            }

            if state.pending == nil && state.current != nil && !state.currentConfirmed {
                AlertBannerCard(
                    title: "当前账号尚未确认",
                    message: "台账记录「\(state.current ?? "")」尚未与本地登录完成核对。",
                    tint: .orange,
                    systemImage: "questionmark.circle.fill",
                    actionTitle: "立即巡检核实"
                ) {
                    Task { await appState.watchNow() }
                }
            }

            if let hintAcct = appState.postSwitchRestartHintAccount, appState.isCodexAppRunning {
                HStack(spacing: 10) {
                    Image(systemName: "arrow.triangle.2.circlepath.circle.fill")
                        .foregroundColor(.accentColor)
                    Text("已切到「\(hintAcct)」，Codex 桌面端仍在运行，需重启桌面端后才会加载新账号。")
                        .font(.caption)
                        .foregroundColor(.primary)
                        .lineLimit(2)
                    Spacer()
                    Button("立即重启 Codex") {
                        Task { await appState.restartCodexDesktop() }
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(appState.isBusy)
                    Button {
                        appState.postSwitchRestartHintAccount = nil
                    } label: {
                        Image(systemName: "xmark")
                            .font(.caption2)
                    }
                    .buttonStyle(.borderless)
                    .foregroundColor(.secondary)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(Color.accentColor.opacity(0.10))
                .overlay(
                    RoundedRectangle(cornerRadius: 10)
                        .stroke(Color.accentColor.opacity(0.28), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
    }

    private func pendingRecoveryCard(pending: PendingInfo, auth: AuthStatusInfo) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: "lock.trianglebadge.exclamationmark.fill")
                    .font(.title3)
                    .foregroundColor(.red)
                VStack(alignment: .leading, spacing: 2) {
                    Text("需人工恢复：上次切换未完成")
                        .font(.headline)
                        .foregroundColor(.red)
                    Text("阶段：\(pending.phase) · 从「\(pending.from ?? "无")」→「\(pending.to ?? "无")」· 开始时间：\(StatusPalette.formatTimestamp(pending.startedAt))")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                Spacer()
                Button("打开人工恢复") {
                    appState.showRecoverSheet = true
                }
                .buttonStyle(.borderedProminent)
                .tint(.red)
            }

            if !auth.leftoverTmpFiles.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "doc.badge.ellipsis")
                        .foregroundColor(.orange)
                    Text("检测到 \(auth.leftoverTmpFiles.count) 个残留临时文件：\(auth.leftoverTmpFiles.joined(separator: ", "))")
                        .font(.caption)
                        .foregroundColor(.primary)
                    Spacer()
                    Button("清理残留文件") {
                        Task { await appState.cleanTmp() }
                    }
                    .controlSize(.small)
                }
                .padding(8)
                .background(Color.orange.opacity(0.12))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
        }
        .padding(14)
        .background(Color.red.opacity(0.08))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.red.opacity(0.35), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    // 合并后的单张空态引导卡：消除旧版两个重复卡片与重复主按钮
    private var onboardingCard: some View {
        VStack(spacing: 18) {
            Image(systemName: "bolt.horizontal.circle.fill")
                .font(.system(size: 46))
                .foregroundStyle(Color.accentColor, Color.accentColor.opacity(0.18))

            VStack(spacing: 6) {
                Text("开始登记你的第一个 Codex 账号")
                    .font(.title3.bold())
                Text("凭证加密保存在系统钥匙串，后台同步不读取任何令牌。")
                    .font(.callout)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 460)
            }

            if let auth = state?.authStatus {
                HStack(spacing: 12) {
                    Image(systemName: auth.valid ? "checkmark.shield.fill" : (auth.exists ? "exclamationmark.triangle.fill" : "person.crop.circle.badge.questionmark"))
                        .font(.title3)
                        .foregroundColor(auth.valid ? .green : .orange)
                    VStack(alignment: .leading, spacing: 2) {
                        if auth.valid {
                            Text("已检测到有效登录（\(auth.authMode ?? "file")）· \(StatusPalette.shortAccountId(auth.accountId))")
                                .font(.callout.weight(.semibold))
                            Text("可直接保存为「主力号」，之后切到备用号再登记即可开启自动轮换。")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        } else if !auth.exists {
                            Text("未检测到 Codex 本地登录")
                                .font(.callout.weight(.semibold))
                                .foregroundColor(.orange)
                            Text("请先在 Codex 登录账号，再点击下方按钮登记。")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        } else {
                            Text(auth.error ?? "当前登录文件身份无法确认")
                                .font(.callout.weight(.semibold))
                                .foregroundColor(.orange)
                        }
                    }
                    Spacer()
                }
                .padding(14)
                .frame(maxWidth: 520)
                .background(Color(NSColor.windowBackgroundColor).opacity(0.75))
                .overlay(
                    RoundedRectangle(cornerRadius: 10)
                        .stroke((auth.valid ? Color.green : Color.orange).opacity(0.30), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }

            HStack(spacing: 12) {
                Button {
                    appState.showAddSheet = true
                } label: {
                    Label("登记当前登录", systemImage: "plus")
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(!appState.canMutate)

                Button {
                    appState.selectedSection = .diagnostics
                } label: {
                    Label("查看安全诊断", systemImage: "shield")
                }
                .controlSize(.large)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 40)
        .padding(.horizontal, 24)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func unselectedHeroCard(_ state: UIStateResponse) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 4) {
                Text("当前活跃账号：未选定 / 未确认")
                    .font(.headline)
                Text("台账已有 \(state.accounts.count) 个账号，请点击下方备用账号「切换」或先执行巡检确认身份。")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
            Spacer()
            Button("立即巡检") {
                Task { await appState.watchNow() }
            }
            .disabled(!appState.canMutate)
        }
        .padding(16)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.orange.opacity(0.35), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func poolSummaryBanner(_ ps: PoolSummary) -> some View {
        VStack(spacing: 8) {
            HStack(spacing: 12) {
                Label("账号池：可用 \(ps.availableCount)/\(ps.totalCount)", systemImage: ps.availableCount > 0 ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                    .font(.callout.weight(.semibold))
                    .foregroundColor(ps.availableCount > 0 ? .green : .red)

                if let allAccts = state?.accounts, !allAccts.isEmpty {
                    HStack(spacing: 3) {
                        ForEach(allAccts) { a in
                            RoundedRectangle(cornerRadius: 2.5)
                                .fill(StatusPalette.swiftUIColor(for: a.primaryColor).opacity(a.primaryPercent == nil ? 0.45 : 0.92))
                                .frame(width: a.isCurrent ? 14 : 10, height: 10)
                                .overlay(
                                    RoundedRectangle(cornerRadius: 2.5)
                                        .stroke(a.isCurrent ? Color.primary.opacity(0.65) : Color.clear, lineWidth: 1)
                                )
                                .help("\(a.name)\(a.isCurrent ? "（当前）" : "") · \(StatusPalette.formatPercent(a.primaryPercent)) · \(a.primaryResetText)")
                        }
                    }
                }

                Text("耗尽 \(ps.exhaustedCount) · 未知 \(ps.unknownCount)")
                    .font(.caption)
                    .foregroundColor(.secondary)

                if let sr = ps.soonestResetText {
                    Text("· 最快恢复：\(sr)")
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }

                Spacer()

                if let capped = ps.igniteCappedCount, capped > 0 {
                    Button {
                        Task { await appState.resetIgniteBackoff(name: nil) }
                    } label: {
                        Label("重置退避（\(capped)）", systemImage: "arrow.counterclockwise")
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .controlSize(.small)
                    .disabled(!appState.canMutate)
                }

                if state?.config.igniteEnabled == true, let dueCount = ps.igniteDueCount, dueCount > 0 {
                    Button {
                        Task { await appState.igniteDueAll() }
                    } label: {
                        Label("点火到期号（\(dueCount)）", systemImage: "flame.fill")
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .controlSize(.small)
                    .disabled(!appState.canMutate)
                }

                if ps.bestCandidateImprovesCurrent == true, let best = ps.bestCandidate {
                    Button {
                        Task { await appState.switchBest() }
                    } label: {
                        Label("一键切到最优号（\(best)）", systemImage: "sparkles")
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(!appState.canMutate)
                } else if let cur = currentAccount, cur.isConfirmedCurrent,
                          let pct = cur.primaryPercent, pct > (state?.config.thresholdPercent ?? 5) {
                    Label("当前已是最优号", systemImage: "checkmark.seal.fill")
                        .font(.caption.weight(.medium))
                        .foregroundColor(.green)
                }
            }

            Divider()

            HStack(spacing: 14) {
                HStack(spacing: 5) {
                    Image(systemName: "clock")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    if let last = appState.lastRefreshAt {
                        Text("同步 \(StatusPalette.shortTime(last))")
                            .font(.caption2.monospacedDigit())
                            .foregroundColor(.secondary)
                    } else {
                        Text("正在同步…")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                }
                .help(refreshPolicyTooltip)

                Spacer()

                HStack(spacing: 5) {
                    Label("自动切号", systemImage: "arrow.triangle.2.circlepath")
                        .font(.caption2.weight(.medium))
                        .foregroundColor(.secondary)
                    Toggle("", isOn: Binding(
                        get: { state?.config.autoSwitchEnabled ?? true },
                        set: { _ in Task { await appState.toggleAutoSwitchEnabled() } }
                    ))
                    .toggleStyle(.switch)
                    .controlSize(.mini)
                    .labelsHidden()
                    .disabled(!appState.canMutate)
                }

                HStack(spacing: 5) {
                    Label("自动点火", systemImage: "flame")
                        .font(.caption2.weight(.medium))
                        .foregroundColor(.secondary)
                    Toggle("", isOn: Binding(
                        get: { state?.config.igniteEnabled ?? false },
                        set: { _ in Task { await appState.toggleIgniteEnabled() } }
                    ))
                    .toggleStyle(.switch)
                    .controlSize(.mini)
                    .labelsHidden()
                    .disabled(!appState.canMutate)
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    // 当前活跃号集中在 Hero 卡内管理（不再在下方列表重复出现）
    private func heroCard(_ acct: AccountSummary) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("当前活跃账号")
                        .font(.caption.weight(.semibold))
                        .foregroundColor(.secondary)

                    HStack(spacing: 8) {
                        Text(acct.name)
                            .font(.system(size: 26, weight: .bold))
                        if acct.isConfirmedCurrent {
                            StatusBadge(text: "已确认", color: .green, icon: "checkmark.seal.fill")
                        } else {
                            StatusBadge(text: "未确认", color: .orange, icon: "questionmark.circle.fill")
                        }
                        if !acct.plan.isEmpty {
                            StatusBadge(text: acct.plan.uppercased(), color: .accentColor, icon: "sparkles")
                        }
                        if !acct.group.isEmpty {
                            StatusBadge(text: acct.group, color: .secondary, icon: "folder")
                        }
                        if !acct.autoSwitchEnabled {
                            StatusBadge(text: "仅手动", color: .orange, icon: "hand.raised.fill")
                        }
                        if acct.authInvalid == true {
                            StatusBadge(text: "凭证失效", color: .red, icon: "exclamationmark.shield.fill")
                        }
                        if state?.manualHoldLowAccount == acct.name {
                            StatusBadge(text: "手动锁定（恢复后自动解除）", color: .orange, icon: "lock.fill")
                        }
                    }

                    if acct.authInvalid == true, let reason = acct.authInvalidReason, !reason.isEmpty {
                        Text(reason)
                            .font(.caption)
                            .foregroundColor(.red)
                    }

                    if !acct.note.isEmpty {
                        Text(acct.note)
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }

                    HStack(spacing: 8) {
                        Text("编号：\(StatusPalette.shortAccountId(acct.accountId))")
                            .font(.caption.monospaced())
                            .foregroundColor(.secondary)
                        if let src = acct.quotaSource, !src.isEmpty {
                            let label: String = {
                                switch src {
                                case "codex-cli": return "来源：官方客户端"
                                case "online": return "来源：在线接口"
                                case "session": return "来源：本地会话"
                                default: return "来源：\(src)"
                                }
                            }()
                            Text("· \(label)")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                        Text("·")
                            .foregroundColor(.secondary)
                        if let cfg = state?.config {
                            Button("自动切换阈值 ≤\(Int(cfg.thresholdPercent))%") {
                                appState.selectedSection = .settings
                                appState.selectedSettingsTab = .switching
                            }
                            .buttonStyle(.link)
                            .font(.caption)
                        }
                    }
                }

                Spacer()

                VStack(alignment: .trailing, spacing: 8) {
                    HStack(spacing: 10) {
                        if let l = state?.launchd {
                            Button {
                                appState.selectedSection = .watchAndLogs
                            } label: {
                                StatusBadge(
                                    text: l.loaded ? "巡检运行中" : (l.installed ? "巡检未加载" : "未开后台巡检"),
                                    color: l.loaded ? .green : (l.installed ? .orange : .secondary),
                                    icon: l.loaded ? "checkmark.circle.fill" : "clock"
                                )
                            }
                            .buttonStyle(.plain)
                        }

                        if appState.isCodexAppRunning {
                            Button {
                                Task { await appState.restartCodexDesktop() }
                            } label: {
                                Image(systemName: "arrow.triangle.2.circlepath.circle")
                                    .font(.body)
                            }
                            .buttonStyle(.borderless)
                            .foregroundColor(.secondary)
                            .help("重启 Codex 桌面端以加载当前账号")
                            .disabled(appState.isBusy)
                        }

                        Button {
                            vm.editingPlanAccount = acct
                        } label: {
                            Image(systemName: "pencil.circle")
                                .font(.body)
                        }
                        .buttonStyle(.borderless)
                        .foregroundColor(.secondary)
                        .help("编辑 \(acct.name) 信息")
                        .disabled(!appState.canMutate)

                        accountActionsMenu(acct)
                    }

                    if state?.config.igniteEnabled == true && !acct.isSingleWindow && acct.igniteDueNow {
                        Button {
                            Task { await appState.igniteAccount(acct.name) }
                        } label: {
                            Label("点火", systemImage: "flame.fill")
                        }
                        .buttonStyle(.bordered)
                        .tint(.orange)
                        .controlSize(.small)
                        .disabled(!appState.canMutate)
                    }
                }
            }

            if acct.isSingleWindow {
                QuotaMetricBox(
                    title: "\(acct.primaryLabel)窗口剩余（单窗口套餐）",
                    value: acct.isConfirmedCurrent ? acct.primaryPercent : nil,
                    colorKey: acct.isConfirmedCurrent ? acct.primaryColor : "gray",
                    subtitle: acct.isConfirmedCurrent ? StatusPalette.liveResetText(ts: acct.primaryResetAt, fallback: acct.primaryResetText, now: appState.nowTick) : "身份未确认，不展示额度"
                )
            } else {
                HStack(spacing: 14) {
                    QuotaMetricBox(
                        title: "5 小时窗口剩余",
                        value: acct.isConfirmedCurrent ? acct.effectiveFive : nil,
                        colorKey: acct.isConfirmedCurrent ? acct.fiveColor : "gray",
                        subtitle: acct.isConfirmedCurrent ? StatusPalette.liveResetText(ts: acct.resetsAt, fallback: acct.fiveResetText, now: appState.nowTick) : "身份未确认，不展示额度"
                    )
                    QuotaMetricBox(
                        title: "\(acct.weeklyLabel)窗口剩余",
                        value: acct.isConfirmedCurrent ? acct.effectiveWeekly : nil,
                        colorKey: acct.isConfirmedCurrent ? acct.weeklyColor : "gray",
                        subtitle: acct.isConfirmedCurrent ? StatusPalette.liveResetText(ts: acct.weeklyResetsAt, fallback: acct.weeklyResetText, now: appState.nowTick) : "身份未确认，不展示额度"
                    )
                }
            }

            if acct.igniteCapped == true {
                HStack(spacing: 8) {
                    Text("点火已达失败上限（\(acct.igniteFailures) 次），需重置退避后再试")
                        .font(.caption)
                        .foregroundColor(.orange)
                    Button("重置退避") {
                        Task { await appState.resetIgniteBackoff(name: acct.name) }
                    }
                    .controlSize(.mini)
                    .buttonStyle(.bordered)
                    .disabled(!appState.canMutate)
                }
            } else if acct.igniteInBackoff {
                HStack(spacing: 8) {
                    Text("点火退避中（失败 \(acct.igniteFailures) 次，可重试：\(StatusPalette.formatTimestamp(acct.igniteNextRetryAt))）")
                        .font(.caption)
                        .foregroundColor(.orange)
                    Button("重置退避") {
                        Task { await appState.resetIgniteBackoff(name: acct.name) }
                    }
                    .controlSize(.mini)
                    .buttonStyle(.bordered)
                    .disabled(!appState.canMutate)
                }
            } else if acct.igniteDueNow && !acct.isSingleWindow {
                Text("当前账号已到点火窗口")
                    .font(.caption)
                    .foregroundColor(.orange)
            }
        }
        .padding(18)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(acct.isConfirmedCurrent ? Color.green.opacity(0.35) : Color.orange.opacity(0.35), lineWidth: 1.2)
        )
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var backupAccountsSection: some View {
        let displayed = filteredBackupAccounts
        let showFilter = backupAccounts.count >= 3 || !availableGroups.isEmpty
        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Text("备用账号（\(showFilter && vm.backupFilter != "__all__" ? "\(displayed.count)/\(backupAccounts.count)" : "\(backupAccounts.count)")）")
                    .font(.headline)
                Spacer()
                if showFilter {
                    Picker("筛选", selection: $vm.backupFilter) {
                        Text("全部").tag("__all__")
                        Text("可用").tag("__available__")
                        Text("耗尽").tag("__exhausted__")
                        Text("仅手动").tag("__manual__")
                        if !availableGroups.isEmpty {
                            Divider()
                            ForEach(availableGroups, id: \.self) { g in
                                Text("分组：\(g)").tag("group:\(g)")
                            }
                        }
                    }
                    .labelsHidden()
                    .frame(width: 120)
                }
                if !backupAccounts.isEmpty {
                    Picker("视图", selection: $appState.accountListStyle) {
                        ForEach(AccountListStyle.allCases) { style in
                            Text(style.title).tag(style)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .frame(width: 140)
                }
            }

            if backupAccounts.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "person.badge.plus")
                        .foregroundColor(.secondary)
                    Text("已登记 1 个账号；在 Codex 登录其他账号后，点右上角「+ 登记账号」添加备用号。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Spacer()
                }
                .padding(14)
                .background(Color(NSColor.controlBackgroundColor).opacity(0.6))
                .overlay(
                    RoundedRectangle(cornerRadius: 10)
                        .stroke(Color.primary.opacity(0.06), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 10))
            } else if displayed.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "line.3.horizontal.decrease.circle")
                        .foregroundColor(.secondary)
                    Text("当前筛选条件下没有备用账号。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Spacer()
                    Button("显示全部") { vm.backupFilter = "__all__" }
                        .controlSize(.small)
                }
                .padding(14)
                .background(Color(NSColor.controlBackgroundColor).opacity(0.6))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            } else if appState.accountListStyle == .cards {
                let igniteOn = state?.config.igniteEnabled == true
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 320), spacing: 14)], spacing: 14) {
                    ForEach(displayed) { acct in
                        backupCard(acct, igniteEnabled: igniteOn)
                    }
                }
            } else {
                let igniteOn = state?.config.igniteEnabled == true
                VStack(spacing: 0) {
                    ForEach(Array(displayed.enumerated()), id: \.element.id) { idx, acct in
                        compactBackupRow(acct, igniteEnabled: igniteOn)
                        if idx < displayed.count - 1 {
                            Divider().padding(.leading, 14)
                        }
                    }
                }
                .background(Color(NSColor.controlBackgroundColor))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(Color.primary.opacity(0.08), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 12))
            }
        }
    }

    private func backupCard(_ acct: AccountSummary, igniteEnabled: Bool) -> some View {
        HoverAccountCardContainer(accentColor: StatusPalette.swiftUIColor(for: acct.primaryColor)) {
            VStack(alignment: .leading, spacing: 11) {
                HStack(spacing: 7) {
                    Circle()
                        .fill(StatusPalette.swiftUIColor(for: acct.primaryColor).opacity(acct.primaryPercent == nil ? 0.5 : 0.9))
                        .frame(width: 8, height: 8)
                    if acct.pinned {
                        Image(systemName: "star.fill")
                            .font(.caption2)
                            .foregroundColor(.orange)
                            .help("已置顶")
                    }
                    Text(acct.name)
                        .font(.headline)
                        .lineLimit(1)
                    if !acct.plan.isEmpty {
                        StatusBadge(text: acct.plan.uppercased(), color: .accentColor, icon: nil)
                    }
                    if !acct.group.isEmpty {
                        StatusBadge(text: acct.group, color: .secondary, icon: nil)
                    }
                    if !acct.autoSwitchEnabled {
                        StatusBadge(text: "仅手动", color: .orange, icon: "hand.raised.fill")
                    }
                    if acct.authInvalid == true {
                        StatusBadge(text: "凭证失效", color: .red, icon: "exclamationmark.shield.fill")
                    }
                    Spacer()
                    Button {
                        vm.editingPlanAccount = acct
                    } label: {
                        Image(systemName: "pencil")
                            .font(.caption)
                    }
                    .buttonStyle(.borderless)
                    .foregroundColor(.secondary)
                    .help("编辑 \(acct.name) 备注/分组/置顶")
                    .disabled(!appState.canMutate)
                    accountActionsMenu(acct)
                }

            if acct.authInvalid == true, let reason = acct.authInvalidReason, !reason.isEmpty {
                Text(reason)
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(1)
            }

            if !acct.note.isEmpty {
                Text(acct.note)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }

            VStack(spacing: 7) {
                HStack {
                    Text(acct.primaryLabel)
                        .font(.caption.weight(.semibold))
                        .foregroundColor(.secondary)
                        .frame(width: 32, alignment: .leading)
                    QuotaMiniBar(value: acct.primaryPercent, colorKey: acct.primaryColor)
                    Text(StatusPalette.formatPercent(acct.primaryPercent))
                        .font(.caption.monospacedDigit().weight(.semibold))
                        .foregroundColor(StatusPalette.swiftUIColor(for: acct.primaryColor))
                        .frame(width: 78, alignment: .trailing)
                }
                if !acct.isSingleWindow {
                    HStack {
                        Text(acct.weeklyLabel)
                            .font(.caption.weight(.semibold))
                            .foregroundColor(.secondary)
                            .frame(width: 32, alignment: .leading)
                        QuotaMiniBar(value: acct.effectiveWeekly, colorKey: acct.weeklyColor)
                        Text(StatusPalette.formatPercent(acct.effectiveWeekly))
                            .font(.caption.monospacedDigit().weight(.semibold))
                            .foregroundColor(StatusPalette.swiftUIColor(for: acct.weeklyColor))
                            .frame(width: 78, alignment: .trailing)
                    }
                } else {
                    HStack {
                        Text("单窗口套餐")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                        Spacer()
                    }
                    .frame(height: 16)
                }
            }

            Spacer(minLength: 4)

            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(StatusPalette.liveResetText(ts: acct.primaryResetAt, fallback: acct.primaryResetText, now: appState.nowTick))
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                    if acct.igniteCapped == true {
                        Text("点火已达失败上限（\(acct.igniteFailures) 次）")
                            .font(.caption2)
                            .foregroundColor(.orange)
                    } else if acct.igniteInBackoff {
                        Text("点火退避中（失败 \(acct.igniteFailures) 次）")
                            .font(.caption2)
                            .foregroundColor(.orange)
                    } else if acct.igniteDueNow && !acct.isSingleWindow {
                        Text("已到点火窗口")
                            .font(.caption2)
                            .foregroundColor(.orange)
                    }
                }
                Spacer()
                if igniteEnabled && !acct.isSingleWindow {
                    Button {
                        Task { await appState.igniteAccount(acct.name) }
                    } label: {
                        Image(systemName: "flame.fill")
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .controlSize(.small)
                    .help("立即点火 \(acct.name)")
                    .disabled(!appState.canMutate)
                }
                Button("切换") {
                    Task { await appState.switchAccount(acct.name) }
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                .disabled(!appState.canMutate)
            }
            }
            .padding(.vertical, 14)
            .padding(.leading, 15)
            .padding(.trailing, 14)
            .frame(maxHeight: .infinity, alignment: .top)
        }
        .onTapGesture(count: 2) {
            if appState.canMutate {
                vm.editingPlanAccount = acct
            }
        }
    }

    private func compactBackupRow(_ acct: AccountSummary, igniteEnabled: Bool) -> some View {
        HStack(spacing: 12) {
            Circle()
                .fill(StatusPalette.swiftUIColor(for: acct.primaryColor).opacity(acct.primaryPercent == nil ? 0.45 : 0.9))
                .frame(width: 8, height: 8)

            HStack(spacing: 6) {
                if acct.pinned {
                    Image(systemName: "star.fill")
                        .font(.system(size: 9))
                        .foregroundColor(.orange)
                }
                Text(acct.name)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                if !acct.plan.isEmpty {
                    Text(acct.plan.uppercased())
                        .font(.system(size: 9, weight: .semibold))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(Color.accentColor.opacity(0.14))
                        .foregroundColor(.accentColor)
                        .clipShape(Capsule())
                }
                if !acct.autoSwitchEnabled {
                    Text("仅手动")
                        .font(.system(size: 9, weight: .semibold))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(Color.orange.opacity(0.15))
                        .foregroundColor(.orange)
                        .clipShape(Capsule())
                }
                if acct.authInvalid == true {
                    Text("凭证失效")
                        .font(.system(size: 9, weight: .semibold))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(Color.red.opacity(0.15))
                        .foregroundColor(.red)
                        .clipShape(Capsule())
                }
                if !acct.group.isEmpty {
                    Text(acct.group)
                        .font(.system(size: 9))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }
            }
            .frame(minWidth: 120, maxWidth: 180, alignment: .leading)

            QuotaMiniBar(value: acct.primaryPercent, colorKey: acct.primaryColor)
                .frame(minWidth: 70, maxWidth: 130)

            Text("\(acct.primaryLabel) \(StatusPalette.formatPercent(acct.primaryPercent))")
                .font(.caption.monospacedDigit().weight(.semibold))
                .foregroundColor(StatusPalette.swiftUIColor(for: acct.primaryColor))
                .frame(width: 96, alignment: .trailing)

            if acct.isSingleWindow {
                Text("单窗口")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .frame(width: 86, alignment: .trailing)
            } else {
                Text("\(acct.weeklyLabel) \(StatusPalette.formatPercent(acct.effectiveWeekly))")
                    .font(.caption.monospacedDigit())
                    .foregroundColor(StatusPalette.swiftUIColor(for: acct.weeklyColor))
                    .frame(width: 86, alignment: .trailing)
            }

            Text(StatusPalette.liveResetText(ts: acct.primaryResetAt, fallback: acct.primaryResetText, now: appState.nowTick))
                .font(.caption2)
                .foregroundColor(.secondary)
                .lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)

            if igniteEnabled && !acct.isSingleWindow {
                Button {
                    Task { await appState.igniteAccount(acct.name) }
                } label: {
                    Image(systemName: "flame.fill")
                }
                .buttonStyle(.borderless)
                .foregroundColor(.orange)
                .help("立即点火 \(acct.name)")
                .disabled(!appState.canMutate)
            }

            Button("切换") {
                Task { await appState.switchAccount(acct.name) }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(!appState.canMutate)

            accountActionsMenu(acct)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    private func accountActionsMenu(_ acct: AccountSummary) -> some View {
        Menu {
            if acct.isCurrent && !acct.isConfirmedCurrent {
                Button {
                    Task { await appState.switchAccount(acct.name) }
                } label: {
                    Label("核实并回存此账号", systemImage: "checkmark.shield")
                }
                .disabled(!appState.canMutate)
                Divider()
            }

            Button {
                Task { await appState.toggleAccountPinned(name: acct.name, pinned: !acct.pinned) }
            } label: {
                Label(acct.pinned ? "取消置顶" : "置顶到最前",
                      systemImage: acct.pinned ? "star.slash" : "star")
            }
            .disabled(!appState.canMutate)

            if state?.config.igniteEnabled == true && !acct.isSingleWindow {
                Button {
                    Task { await appState.igniteAccount(acct.name) }
                } label: {
                    Label("立即点火", systemImage: "flame.fill")
                }
                .disabled(!appState.canMutate)
            }

            Button {
                Task { await appState.toggleAccountAutoSwitch(name: acct.name, enabled: !acct.autoSwitchEnabled) }
            } label: {
                Label(acct.autoSwitchEnabled ? "设为仅手动（保护不轮换）" : "恢复参与自动轮换",
                      systemImage: acct.autoSwitchEnabled ? "hand.raised" : "arrow.triangle.2.circlepath")
            }
            .disabled(!appState.canMutate)

            if acct.igniteCapped == true || acct.igniteInBackoff || acct.igniteFailures > 0 {
                Button {
                    Task { await appState.resetIgniteBackoff(name: acct.name) }
                } label: {
                    Label("重置点火退避", systemImage: "arrow.counterclockwise")
                }
                .disabled(!appState.canMutate)
            }

            if acct.isCurrent && appState.isCodexAppRunning {
                Button {
                    Task { await appState.restartCodexDesktop() }
                } label: {
                    Label("重启 Codex 桌面端", systemImage: "arrow.triangle.2.circlepath")
                }
                .disabled(appState.isBusy)
            }

            Button {
                vm.editingPlanAccount = acct
            } label: {
                Label("编辑账号信息（套餐/分组/备注）…", systemImage: "slider.horizontal.3")
            }
            .disabled(!appState.canMutate)

            Divider()

            Button(role: .destructive) {
                vm.pendingDeleteAccount = acct
            } label: {
                Label("删除账号…", systemImage: "trash")
            }
            .disabled(!appState.canMutate)
        } label: {
            Image(systemName: "ellipsis.circle")
                .font(.body)
                .foregroundColor(.secondary)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .frame(width: 24)
    }
}

struct QuotaMetricBox: View {
    let title: String
    let value: Double?
    let colorKey: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title)
                    .font(.caption)
                    .foregroundColor(.secondary)
                Spacer()
                Text(StatusPalette.formatPercent(value))
                    .font(.title3.monospacedDigit().bold())
                    .foregroundColor(StatusPalette.swiftUIColor(for: colorKey))
            }
            QuotaMiniBar(value: value, colorKey: colorKey)
            Text(subtitle)
                .font(.caption2)
                .foregroundColor(.secondary)
                .lineLimit(1)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(NSColor.windowBackgroundColor).opacity(0.65))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

struct StatusBadge: View {
    let text: String
    let color: Color
    let icon: String?

    var body: some View {
        HStack(spacing: 4) {
            if let icon = icon {
                Image(systemName: icon)
                    .font(.system(size: 10))
            }
            Text(text)
                .font(.system(size: 11, weight: .semibold))
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(color.opacity(0.14))
        .foregroundColor(color)
        .clipShape(Capsule())
    }
}

struct AlertBannerCard: View {
    let title: String
    let message: String
    let tint: Color
    let systemImage: String
    let actionTitle: String?
    let action: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: systemImage)
                .font(.title3)
                .foregroundColor(tint)
            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundColor(tint)
                Text(message)
                    .font(.caption)
                    .foregroundColor(.primary)
            }
            Spacer()
            if let actionTitle = actionTitle {
                Button(actionTitle, action: action)
                    .controlSize(.small)
            }
        }
        .padding(12)
        .background(tint.opacity(0.09))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(tint.opacity(0.30), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - Sheets

private final class AddAccountViewModel: ObservableObject {
    @Published var name = ""
    @Published var plan = ""
    @Published var forceRebind = false
    @Published var localError: String?
}

struct AddAccountSheet: View {
    @ObservedObject var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @StateObject private var vm = AddAccountViewModel()

    private let plans: [(label: String, value: String)] = [
        ("不指定", ""),
        ("Plus", "plus"),
        ("Pro", "pro"),
        ("Business", "business"),
        ("Team", "team"),
        ("Free", "free"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("登记当前 Codex 登录")
                .font(.title3.bold())

            if let auth = appState.uiState?.authStatus {
                HStack(spacing: 10) {
                    Image(systemName: auth.valid ? "checkmark.shield.fill" : "exclamationmark.triangle.fill")
                        .foregroundColor(auth.valid ? .green : .orange)
                    VStack(alignment: .leading, spacing: 2) {
                        if auth.valid {
                            Text("已检测到有效登录（\(auth.authMode ?? "file")）")
                                .font(.callout.weight(.medium))
                            Text("编号：\(StatusPalette.shortAccountId(auth.accountId))")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        } else if !auth.exists {
                            Text("未检测到本地登录，请先在 Codex 登录账号")
                                .font(.callout.weight(.medium))
                                .foregroundColor(.orange)
                        } else {
                            Text(auth.error ?? "当前登录文件无法确认身份")
                                .font(.callout.weight(.medium))
                                .foregroundColor(.orange)
                        }
                    }
                    Spacer()
                }
                .padding(10)
                .background(Color(NSColor.controlBackgroundColor))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            Form {
                TextField("账号别名（如：主力号）", text: $vm.name)
                Picker("套餐档位", selection: $vm.plan) {
                    ForEach(plans, id: \.value) { item in
                        Text(item.label).tag(item.value)
                    }
                }
                Toggle("强制重绑已有别名", isOn: $vm.forceRebind)
                Text("仅同名别名需改绑新账号时勾选，会清空旧窗口记录。")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
            .formStyle(.grouped)

            if let localError = vm.localError {
                Text(localError)
                    .font(.caption)
                    .foregroundColor(.red)
            }

            HStack {
                Spacer()
                Button("取消") { dismiss() }
                Button("保存账号") {
                    let trimmed = vm.name.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !trimmed.isEmpty else {
                        vm.localError = "请输入账号别名"
                        return
                    }
                    vm.localError = nil
                    Task {
                        if await appState.addAccount(name: trimmed, plan: vm.plan, forceRebind: vm.forceRebind) {
                            dismiss()
                        }
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(appState.isBusy || !(appState.uiState?.authStatus.valid ?? false))
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}

private final class RecoverViewModel: ObservableObject {
    @Published var mode: RecoverSheet.Mode = .confirmExisting
    @Published var selectedName = ""
    @Published var forceRebind = false
    @Published var localError: String?
}

struct RecoverSheet: View {
    @ObservedObject var appState: AppState
    @Environment(\.dismiss) private var dismiss

    enum Mode: String, CaseIterable, Identifiable {
        case confirmExisting = "确认已有账号"
        case registerCurrent = "登记当前登录并解除"
        case clearNoLogin = "确认当前无登录"
        var id: String { rawValue }
    }

    @StateObject private var vm = RecoverViewModel()

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("人工恢复", systemImage: "wrench.and.screwdriver.fill")
                .font(.title3.bold())

            Text("核对 Codex 实际登录账号后选择对应操作；如有残留临时文件请先清理。")
                .font(.caption)
                .foregroundColor(.secondary)

            Picker("恢复方式", selection: $vm.mode) {
                ForEach(Mode.allCases) { m in
                    Text(m.rawValue).tag(m)
                }
            }
            .pickerStyle(.segmented)

            if vm.mode == .confirmExisting {
                let names = appState.uiState?.accounts.map(\.name) ?? []
                if names.isEmpty {
                    Text("台账暂无账号，请选择「登记当前登录并解除」或「确认当前无登录」。")
                        .font(.caption)
                        .foregroundColor(.orange)
                } else {
                    Picker("当前实际登录账号", selection: $vm.selectedName) {
                        ForEach(names, id: \.self) { n in
                            Text(n).tag(n)
                        }
                    }
                }
            } else if vm.mode == .registerCurrent {
                TextField("要绑定/登记的账号名", text: $vm.selectedName)
                Toggle("强制重绑已有别名", isOn: $vm.forceRebind)
            } else {
                Text("仅在确认本地无登录文件时可用，将清空当前号确认状态。")
                    .font(.caption)
                    .foregroundColor(.orange)
            }

            if let localError = vm.localError {
                Text(localError)
                    .font(.caption)
                    .foregroundColor(.red)
            }

            HStack {
                Spacer()
                Button("取消") { dismiss() }
                Button("执行恢复") {
                    vm.localError = nil
                    if vm.mode != .clearNoLogin && vm.selectedName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        vm.localError = "请先指定账号名"
                        return
                    }
                    Task {
                        let ok = await appState.recover(
                            name: vm.mode == .clearNoLogin ? nil : vm.selectedName.trimmingCharacters(in: .whitespacesAndNewlines),
                            register: vm.mode == .registerCurrent,
                            forceRebind: vm.forceRebind,
                            clearNoLogin: vm.mode == .clearNoLogin
                        )
                        if ok { dismiss() }
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(.red)
                .disabled(appState.isBusy)
            }
        }
        .padding(20)
        .frame(width: 480)
        .onAppear {
            if let cur = appState.uiState?.current {
                vm.selectedName = cur
            } else if let first = appState.uiState?.accounts.first?.name {
                vm.selectedName = first
            }
        }
    }
}

private final class EditAccountViewModel: ObservableObject {
    @Published var plan: String = ""
    @Published var group: String = ""
    @Published var note: String = ""
    @Published var autoSwitchEnabled: Bool = true
    @Published var pinned: Bool = false
}

struct EditAccountSheet: View {
    @ObservedObject var appState: AppState
    @Environment(\.dismiss) private var dismiss
    let account: AccountSummary

    @StateObject private var vm = EditAccountViewModel()

    private let plans: [(label: String, value: String)] = [
        ("不指定", ""),
        ("Plus", "plus"),
        ("Pro", "pro"),
        ("Business", "business"),
        ("Team", "team"),
        ("Free", "free"),
    ]
    private let groupPresets = ["主力池", "备用池", "个人", "测试"]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("编辑账号：\(account.name)")
                .font(.title3.bold())

            Form {
                Picker("套餐档位", selection: $vm.plan) {
                    ForEach(plans, id: \.value) { item in
                        Text(item.label).tag(item.value)
                    }
                }
                TextField("分组标签（最多 32 字）", text: $vm.group)
                HStack(spacing: 6) {
                    Text("快捷分组：")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    ForEach(groupPresets, id: \.self) { g in
                        Button(g) { vm.group = g }
                            .controlSize(.mini)
                            .buttonStyle(.bordered)
                    }
                }
                TextField("备注（最多 120 字）", text: $vm.note)
                Toggle("参与自动轮换与「一键切最优号」", isOn: $vm.autoSwitchEnabled)
                Text("关闭后标为「仅手动」，自动切号与一键最优都会跳过它，仍可手动切换。")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Toggle("置顶到备用列表最前", isOn: $vm.pinned)
            }
            .formStyle(.grouped)

            HStack {
                Spacer()
                Button("取消") { dismiss() }
                Button("保存") {
                    Task {
                        let ok = await appState.setAccountMeta(
                            name: account.name,
                            plan: vm.plan,
                            group: String(vm.group.prefix(32)),
                            note: String(vm.note.prefix(120)),
                            autoSwitch: vm.autoSwitchEnabled,
                            pinned: vm.pinned
                        )
                        if ok { dismiss() }
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(appState.isBusy)
            }
        }
        .padding(20)
        .frame(width: 440)
        .onAppear {
            vm.plan = account.plan.lowercased()
            vm.group = account.group
            vm.note = account.note
            vm.autoSwitchEnabled = account.autoSwitchEnabled
            vm.pinned = account.pinned
        }
    }
}

private final class HoverCardVM: ObservableObject {
    @Published var isHovered = false
}

struct HoverAccountCardContainer<Content: View>: View {
    let accentColor: Color
    let content: () -> Content
    @StateObject private var vm = HoverCardVM()

    init(accentColor: Color, @ViewBuilder content: @escaping () -> Content) {
        self.accentColor = accentColor
        self.content = content
    }

    var body: some View {
        ZStack(alignment: .leading) {
            content()
            Rectangle()
                .fill(accentColor.opacity(vm.isHovered ? 0.9 : 0.6))
                .frame(width: 3)
        }
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(vm.isHovered ? accentColor.opacity(0.45) : Color.primary.opacity(0.08), lineWidth: vm.isHovered ? 1.2 : 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .onHover { hovering in
            vm.isHovered = hovering
        }
        .animation(.easeInOut(duration: 0.14), value: vm.isHovered)
    }
}
