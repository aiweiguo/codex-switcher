import SwiftUI

struct DashboardView: View {
    @ObservedObject var appState: AppState

    var body: some View {
        NavigationSplitView {
            List(DashboardSection.allCases, selection: $appState.selectedSection) { section in
                HStack(spacing: 8) {
                    Label(section.title, systemImage: section.systemImage)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    sidebarBadge(for: section)
                }
                .tag(section)
            }
            .navigationSplitViewColumnWidth(min: 168, ideal: 184, max: 205)
            .safeAreaInset(edge: .bottom) {
                sidebarFooter
            }
        } detail: {
            ZStack(alignment: .bottomTrailing) {
                VStack(spacing: 0) {
                    if appState.shouldShowGlobalBanner && appState.bannerIsError,
                       let msg = appState.bannerMessage {
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundColor(.red)
                            Text(msg)
                                .font(.caption)
                                .lineLimit(2)
                            Spacer()
                            if appState.selectedSection != .accounts && appState.uiState?.lastError != nil {
                                Button("去查看") {
                                    appState.selectedSection = .accounts
                                }
                                .controlSize(.mini)
                            }
                            Button {
                                appState.dismissBanner()
                            } label: {
                                Image(systemName: "xmark")
                                    .font(.caption2)
                            }
                            .buttonStyle(.borderless)
                        }
                        .padding(.horizontal, 16)
                        .padding(.vertical, 8)
                        .background(Color.red.opacity(0.10))
                        Divider()
                    }

                    Group {
                        switch appState.selectedSection {
                        case .accounts:
                            AccountsView(appState: appState)
                        case .analytics:
                            AnalyticsView(appState: appState)
                        case .settings:
                            SettingsView(appState: appState)
                        case .watchAndLogs:
                            LogsAndWatchView(appState: appState)
                        case .diagnostics:
                            DiagnosticsView(appState: appState)
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }

                // 轻量成功悬浮 Toast（3.5 秒自动收起）
                if let msg = appState.bannerMessage, !appState.bannerIsError {
                    HStack(spacing: 8) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundColor(.green)
                        Text(msg)
                            .font(.caption.weight(.medium))
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(.regularMaterial)
                    .overlay(
                        Capsule().stroke(Color.green.opacity(0.35), lineWidth: 1)
                    )
                    .clipShape(Capsule())
                    .shadow(color: .black.opacity(0.14), radius: 8, y: 3)
                    .padding(18)
                    .onTapGesture {
                        appState.dismissBanner()
                    }
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
            .animation(.easeInOut(duration: 0.2), value: appState.bannerMessage)
            .toolbar {
                ToolbarItemGroup(placement: .automatic) {
                    if appState.isBusy {
                        HStack(spacing: 5) {
                            ProgressView().controlSize(.small)
                            Text(appState.busyLabel)
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                        .padding(.trailing, 4)
                    }

                    Button {
                        Task { await appState.refresh(silent: false) }
                    } label: {
                        Label("同步", systemImage: "arrow.clockwise")
                            .labelStyle(.titleAndIcon)
                    }
                    .help("仅同步本地台账 state.json（不读取 Keychain、不请求网络）")
                    .disabled(appState.isLoading)

                    Button {
                        Task { await appState.watchNow() }
                    } label: {
                        Label("查额度", systemImage: "bolt.shield")
                            .labelStyle(.titleAndIcon)
                    }
                    .help("核实当前身份并刷新所有账号最新额度（watch）")
                    .disabled(!appState.canMutate)

                    Button {
                        appState.showAddSheet = true
                    } label: {
                        Label("登记账号", systemImage: "plus")
                            .labelStyle(.titleAndIcon)
                    }
                    .buttonStyle(.borderedProminent)
                    .help("把当前 ~/.codex/auth.json 保存到 macOS Keychain")
                    .disabled(!appState.canMutate)
                }
            }
            .navigationTitle(appState.selectedSection.title)
        }
        .frame(minWidth: 840, minHeight: 580)
    }

    @ViewBuilder
    private func sidebarBadge(for section: DashboardSection) -> some View {
        switch section {
        case .accounts:
            if appState.hasPending || appState.hasCorruptFiles {
                Circle()
                    .fill(Color.red)
                    .frame(width: 7, height: 7)
            } else if let count = appState.uiState?.accounts.count, count > 0 {
                Text("\(count)")
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(Color.primary.opacity(0.08))
                    .foregroundColor(.secondary)
                    .clipShape(Capsule())
            }
        case .analytics:
            if let sw = appState.historyResponse?.stats.switches24h, sw > 0 {
                Text("\(sw)")
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(Color.accentColor.opacity(0.14))
                    .foregroundColor(.accentColor)
                    .clipShape(Capsule())
            }
        case .settings:
            if appState.uiState?.config.igniteEnabled == true {
                Image(systemName: "flame.fill")
                    .font(.system(size: 10))
                    .foregroundColor(.orange)
            }
        case .watchAndLogs:
            if let l = appState.uiState?.launchd {
                Circle()
                    .fill(l.loaded ? Color.green : (l.installed ? Color.orange : Color.secondary.opacity(0.4)))
                    .frame(width: 7, height: 7)
            }
        case .diagnostics:
            if appState.hasDiagnosticsAlert {
                Circle()
                    .fill(appState.hasPending || appState.hasCorruptFiles ? Color.red : Color.orange)
                    .frame(width: 7, height: 7)
            }
        }
    }

    private var appVersionText: String {
        let ver = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.3.0"
        return "Codex Switcher v\(ver)"
    }

    private var sidebarFooter: some View {
        VStack(alignment: .leading, spacing: 3) {
            Divider()
            HStack(spacing: 6) {
                Circle()
                    .fill(StatusPalette.swiftUIColor(for: appState.uiState?.menuBar.color ?? "gray"))
                    .frame(width: 7, height: 7)
                Text(appVersionText)
                    .font(.caption2.weight(.semibold))
                    .foregroundColor(.secondary)
                Spacer()
                if let rel = appState.updater.availableRelease {
                    Button("v\(rel.version)") {
                        appState.selectedSection = .settings
                    }
                    .font(.system(size: 9.5, weight: .semibold))
                    .buttonStyle(.borderedProminent)
                    .controlSize(.mini)
                    .help("发现新版本 \(rel.tagName)，点击前往更新")
                }
            }
            Text("关闭窗口后仍常驻菜单栏")
                .font(.system(size: 10))
                .foregroundColor(.secondary)
        }
        .padding(.horizontal, 12)
        .padding(.bottom, 10)
    }
}
