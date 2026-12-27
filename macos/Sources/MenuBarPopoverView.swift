import AppKit
import SwiftUI

struct MenuBarPopoverView: View {
    @ObservedObject var appState: AppState
    let closePopover: () -> Void

    private var currentAccount: AccountSummary? { appState.currentAccountSummary }
    private var backupAccounts: [AccountSummary] { appState.backupAccounts }

    var body: some View {
        VStack(spacing: 0) {
            headerSection

            if let ps = appState.uiState?.poolSummary, ps.totalCount > 0 {
                Divider()
                poolSummaryStrip(ps)
            }

            if let msg = appState.popoverFeedback {
                HStack(spacing: 6) {
                    Image(systemName: appState.popoverFeedbackIsError ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                        .foregroundColor(appState.popoverFeedbackIsError ? .red : .green)
                        .font(.caption)
                    Text(msg)
                        .font(.caption)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background((appState.popoverFeedbackIsError ? Color.red : Color.green).opacity(0.12))
            }

            if appState.hasCorruptFiles || appState.hasPending || appState.uiState?.lastError != nil {
                Divider()
                alertSection
            }

            Divider()
            accountsBody
            Divider()
            controlsSection
            Divider()
            footerSection
        }
        .frame(width: 344)
        .background(Color(NSColor.windowBackgroundColor))
        .fixedSize(horizontal: false, vertical: true)
    }

    // 使用实底自适应背景，避免压在白色窗口上时文字发灰看不清
    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                if let acct = currentAccount {
                    Circle()
                        .fill(StatusPalette.swiftUIColor(for: acct.isConfirmedCurrent ? acct.primaryColor : "orange"))
                        .frame(width: 8, height: 8)
                    Text(acct.name)
                        .font(.headline)
                        .foregroundColor(.primary)
                        .lineLimit(1)
                    if !acct.plan.isEmpty {
                        Text(acct.plan.uppercased())
                            .font(.system(size: 9, weight: .semibold))
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(Color.accentColor.opacity(0.16))
                            .foregroundColor(.accentColor)
                            .clipShape(Capsule())
                    }
                    Spacer()
                    if appState.isBusy || appState.isLoading {
                        ProgressView().controlSize(.small)
                    } else if acct.isConfirmedCurrent {
                        HStack(spacing: 5) {
                            Button {
                                Task { await appState.refreshCurrentNow() }
                            } label: {
                                Image(systemName: "arrow.clockwise")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                            .buttonStyle(.borderless)
                            .help("立即刷新当前号额度")
                            .disabled(!appState.canMutate)

                            Text(StatusPalette.formatPercent(acct.primaryPercent))
                                .font(.title3.monospacedDigit().bold())
                                .foregroundColor(StatusPalette.swiftUIColor(for: acct.primaryColor))
                        }
                    } else {
                        Text("未确认")
                            .font(.caption.weight(.semibold))
                            .foregroundColor(.orange)
                    }
                } else {
                    Circle()
                        .fill(StatusPalette.swiftUIColor(for: appState.uiState?.menuBar.color ?? "gray"))
                        .frame(width: 8, height: 8)
                    Text(appState.uiState?.menuBar.title ?? "Codex --")
                        .font(.headline)
                        .foregroundColor(.primary)
                    Spacer()
                    if appState.isBusy || appState.isLoading {
                        ProgressView().controlSize(.small)
                    }
                }
            }

            if let acct = currentAccount, acct.isConfirmedCurrent {
                QuotaMiniBar(value: acct.primaryPercent, colorKey: acct.primaryColor)
                HStack {
                    Text(StatusPalette.compactResetText(ts: acct.primaryResetAt, fallback: acct.primaryResetText, now: appState.nowTick))
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                    Spacer()
                    if acct.isSingleWindow {
                        Text("\(acct.primaryLabel)单窗口")
                            .font(.caption2.weight(.medium))
                            .foregroundColor(.secondary)
                    } else {
                        Text("\(acct.weeklyLabel) \(StatusPalette.formatPercent(acct.effectiveWeekly))")
                            .font(.caption2.monospacedDigit())
                            .foregroundColor(StatusPalette.swiftUIColor(for: acct.weeklyColor))
                    }
                }
            } else if let state = appState.uiState, state.accounts.isEmpty {
                Text("尚未登记账号，打开面板或点击下方按钮登记。")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
        .background(Color(NSColor.controlBackgroundColor))
    }

    private func poolSummaryStrip(_ ps: PoolSummary) -> some View {
        HStack(spacing: 8) {
            Text("可用 \(ps.availableCount)/\(ps.totalCount)")
                .font(.caption2.weight(.semibold))
                .foregroundColor(ps.availableCount > 0 ? .green : .red)
            if let sr = ps.soonestResetText {
                Text("· 最快 \(sr)")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }
            Spacer()
            if ps.bestCandidateImprovesCurrent == true, let best = ps.bestCandidate {
                Button("切最优(\(best))") {
                    Task { await appState.switchBest() }
                }
                .controlSize(.mini)
                .buttonStyle(.borderedProminent)
                .disabled(!appState.canMutate)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(Color(NSColor.underPageBackgroundColor).opacity(0.45))
    }

    private var alertSection: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let sErr = appState.uiState?.stateError {
                Label("台账文件异常：\(sErr)", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(2)
            }
            if let cErr = appState.uiState?.configError {
                Label("配置文件异常：\(cErr)", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(2)
            }
            if appState.hasPending {
                HStack {
                    Label("需人工恢复后才可写入", systemImage: "lock.trianglebadge.exclamationmark.fill")
                        .font(.caption)
                        .foregroundColor(.red)
                    Spacer()
                    Button("去处理") {
                        closePopover()
                        appState.openDashboard(section: .accounts)
                        appState.showRecoverSheet = true
                    }
                    .controlSize(.mini)
                    .buttonStyle(.borderedProminent)
                    .tint(.red)
                }
            } else if let err = appState.uiState?.lastError {
                Text("最近失败：[\(err.stage)/\(err.code)] \(err.message)")
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(2)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(Color.red.opacity(0.10))
    }

    @ViewBuilder
    private var accountsBody: some View {
        if let state = appState.uiState, !state.accounts.isEmpty {
            if backupAccounts.isEmpty {
                HStack(spacing: 8) {
                    Image(systemName: "info.circle")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Text("仅登记 1 个账号，可打开面板添加备用号。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Spacer()
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
            } else {
                let rowHeight: CGFloat = 50
                let desiredHeight = min(CGFloat(backupAccounts.count) * rowHeight + 8, 256)
                ScrollView {
                    VStack(spacing: 3) {
                        ForEach(backupAccounts) { acct in
                            compactAccountRow(acct, igniteEnabled: state.config.igniteEnabled)
                        }
                    }
                    .padding(.vertical, 4)
                    .padding(.horizontal, 8)
                }
                .frame(height: desiredHeight)
            }
        } else {
            VStack(spacing: 8) {
                Button("登记当前登录") {
                    closePopover()
                    appState.openDashboard(section: .accounts)
                    appState.showAddSheet = true
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                .disabled(!appState.canMutate)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
        }
    }

    private func compactAccountRow(_ acct: AccountSummary, igniteEnabled: Bool) -> some View {
        HStack(spacing: 8) {
            Circle()
                .fill(StatusPalette.swiftUIColor(for: acct.primaryColor).opacity(acct.primaryPercent == nil ? 0.45 : 0.95))
                .frame(width: 7, height: 7)

            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    if acct.pinned {
                        Image(systemName: "star.fill")
                            .font(.system(size: 8.5))
                            .foregroundColor(.orange)
                    }
                    Text(acct.name)
                        .font(.callout.weight(.medium))
                        .foregroundColor(.primary)
                        .lineLimit(1)
                    if !acct.plan.isEmpty {
                        Text(acct.plan.uppercased())
                            .font(.system(size: 8.5, weight: .semibold))
                            .padding(.horizontal, 4)
                            .padding(.vertical, 0.5)
                            .background(Color.accentColor.opacity(0.16))
                            .foregroundColor(.accentColor)
                            .clipShape(Capsule())
                    }
                    if !acct.autoSwitchEnabled {
                        Text("仅手动")
                            .font(.system(size: 8.5, weight: .semibold))
                            .padding(.horizontal, 4)
                            .padding(.vertical, 0.5)
                            .background(Color.orange.opacity(0.16))
                            .foregroundColor(.orange)
                            .clipShape(Capsule())
                    }
                    if acct.authInvalid == true {
                        Text("凭证失效")
                            .font(.system(size: 8.5, weight: .semibold))
                            .padding(.horizontal, 4)
                            .padding(.vertical, 0.5)
                            .background(Color.red.opacity(0.16))
                            .foregroundColor(.red)
                            .clipShape(Capsule())
                    }
                }
                Text(StatusPalette.compactResetText(ts: acct.primaryResetAt, fallback: acct.primaryResetText, now: appState.nowTick))
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 4)

            VStack(alignment: .trailing, spacing: 2) {
                Text(StatusPalette.formatPercent(acct.primaryPercent))
                    .font(.caption.monospacedDigit().weight(.semibold))
                    .foregroundColor(StatusPalette.swiftUIColor(for: acct.primaryColor))
                if acct.isSingleWindow {
                    Text(acct.primaryLabel)
                        .font(.system(size: 10))
                        .foregroundColor(.secondary)
                } else {
                    Text("\(acct.weeklyLabel) \(StatusPalette.formatPercent(acct.effectiveWeekly))")
                        .font(.system(size: 10).monospacedDigit())
                        .foregroundColor(StatusPalette.swiftUIColor(for: acct.weeklyColor))
                }
            }

            if igniteEnabled && !acct.isSingleWindow {
                Button {
                    Task { await appState.igniteAccount(acct.name) }
                } label: {
                    Image(systemName: "flame.fill")
                        .font(.caption)
                }
                .buttonStyle(.borderless)
                .foregroundColor(.orange)
                .help("立即点火 \(acct.name)")
                .disabled(!appState.canMutate)
            }

            Button("切换") {
                Task { await appState.switchAccount(acct.name) }
            }
            .controlSize(.mini)
            .buttonStyle(.bordered)
            .disabled(!appState.canMutate)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: 7)
                .fill(Color(NSColor.controlBackgroundColor))
        )
    }

    private var controlsSection: some View {
        HStack(spacing: 12) {
            HStack(spacing: 5) {
                Label("自动切号", systemImage: "arrow.triangle.2.circlepath")
                    .font(.caption.weight(.medium))
                Toggle("", isOn: Binding(
                    get: { appState.uiState?.config.autoSwitchEnabled ?? true },
                    set: { _ in Task { await appState.toggleAutoSwitchEnabled() } }
                ))
                .toggleStyle(.switch)
                .controlSize(.mini)
                .labelsHidden()
                .disabled(!appState.canMutate)
            }
            Spacer()
            HStack(spacing: 5) {
                Label("点火", systemImage: "flame")
                    .font(.caption.weight(.medium))
                Toggle("", isOn: Binding(
                    get: { appState.uiState?.config.igniteEnabled ?? false },
                    set: { _ in Task { await appState.toggleIgniteEnabled() } }
                ))
                .toggleStyle(.switch)
                .controlSize(.mini)
                .labelsHidden()
                .disabled(!appState.canMutate)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(Color(NSColor.controlBackgroundColor).opacity(0.65))
    }

    private var footerSection: some View {
        HStack(spacing: 8) {
            Button {
                Task { await appState.watchNow() }
            } label: {
                Label("查额度", systemImage: "bolt.shield")
            }
            .controlSize(.small)
            .disabled(!appState.canMutate)

            Spacer()

            if let rel = appState.updater.availableRelease {
                Button("有更新") {
                    closePopover()
                    appState.openUpdatesPage(autoCheck: false)
                }
                .font(.system(size: 10, weight: .semibold))
                .buttonStyle(.borderedProminent)
                .controlSize(.mini)
                .help("发现新版本 \(rel.tagName)，点击前往更新")
            } else {
                Button("v\(appState.updater.currentVersion)") {
                    closePopover()
                    appState.openUpdatesPage(autoCheck: true)
                }
                .font(.caption2.monospacedDigit())
                .buttonStyle(.plain)
                .foregroundColor(.secondary)
                .help("点击检查更新")
            }

            Spacer()

            Button("打开面板") {
                closePopover()
                appState.openDashboard()
            }
            .controlSize(.small)
            .buttonStyle(.borderedProminent)

            Menu {
                Button {
                    Task { await appState.refresh(silent: false) }
                } label: {
                    Label("仅同步本地台账", systemImage: "arrow.clockwise")
                }

                Button {
                    Task { await appState.restartCodexDesktop() }
                } label: {
                    Label(appState.isCodexAppRunning ? "重启 Codex 桌面端（运行中）" : "打开 Codex 桌面端",
                          systemImage: "arrow.triangle.2.circlepath")
                }
                .disabled(appState.isBusy)

                Menu("菜单栏样式") {
                    ForEach(MenuBarDisplayMode.allCases) { mode in
                        Button {
                            appState.menuBarDisplayMode = mode
                        } label: {
                            HStack {
                                Text(mode.title)
                                if mode == appState.menuBarDisplayMode {
                                    Image(systemName: "checkmark")
                                }
                            }
                        }
                    }
                }

                Button {
                    closePopover()
                    appState.openUpdatesPage(autoCheck: true)
                } label: {
                    Label("检查更新…", systemImage: "arrow.down.circle")
                }

                Divider()

                Button("退出 Codex Switcher") {
                    NSApplication.shared.terminate(nil)
                }
                if appState.globalHotKeysEnabled {
                    Divider()
                    Text("快捷键：⌥⇧C 弹窗 · ⌥⇧S 切最优")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
            } label: {
                Image(systemName: "ellipsis.circle")
                    .font(.body)
                    .foregroundColor(.secondary)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .frame(width: 24)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .background(Color(NSColor.controlBackgroundColor))
    }
}

struct QuotaMiniBar: View {
    let value: Double?
    let colorKey: String

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule()
                    .fill(Color.primary.opacity(0.12))
                if let v = value {
                    Capsule()
                        .fill(StatusPalette.swiftUIColor(for: colorKey))
                        .frame(width: max(2, geo.size.width * CGFloat(min(100, max(0, v)) / 100.0)))
                }
            }
        }
        .frame(height: 6)
    }
}
