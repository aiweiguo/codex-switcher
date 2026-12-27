import SwiftUI

private enum LogLevelFilter: String, CaseIterable, Identifiable {
    case all = "全部"
    case switchEvent = "切换"
    case watchEvent = "巡检"
    case igniteEvent = "点火"
    case errorEvent = "异常"
    var id: String { rawValue }
}

private final class LogsAndWatchViewModel: ObservableObject {
    @Published var selectedInterval: Int = 300
    @Published var logTab: Int = 0
    @Published var initializedInterval = false
    @Published var searchText: String = ""
    @Published var levelFilter: LogLevelFilter = .all
    @Published var showClearConfirm = false
    @Published var showTechnicalPaths = false
}

struct LogsAndWatchView: View {
    @ObservedObject var appState: AppState
    @StateObject private var vm = LogsAndWatchViewModel()

    private let intervalOptions: [(label: String, seconds: Int)] = [
        ("每 1 分钟", 60),
        ("每 3 分钟", 180),
        ("每 5 分钟（推荐）", 300),
        ("每 10 分钟", 600),
        ("每 15 分钟", 900),
        ("每 30 分钟", 1800),
    ]

    private var filteredLogLines: [(index: Int, text: String)] {
        let query = vm.searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return appState.logs.enumerated().compactMap { idx, line in
            let matchesLevel: Bool
            switch vm.levelFilter {
            case .all:
                matchesLevel = true
            case .switchEvent:
                matchesLevel = line.contains("[switch]") || line.contains("已切换到")
            case .watchEvent:
                matchesLevel = line.contains("[watch]")
            case .igniteEvent:
                matchesLevel = line.contains("[ignite]")
            case .errorEvent:
                matchesLevel = line.contains("失败") || line.contains("错误") || line.contains("需人工恢复") || line.localizedCaseInsensitiveContains("error")
            }
            let matchesQuery = query.isEmpty || line.lowercased().contains(query)
            return (matchesLevel && matchesQuery) ? (idx, line) : nil
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            launchdCard
            logsPanel
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 16)
        .onAppear {
            if !vm.initializedInterval, let iv = appState.uiState?.launchd.interval {
                vm.selectedInterval = iv
                vm.initializedInterval = true
            }
            Task { await appState.refreshLogs() }
        }
        .alert("确认清空巡检日志？", isPresented: $vm.showClearConfirm) {
            Button("取消", role: .cancel) {}
            Button("清空日志", role: .destructive) {
                Task { await appState.clearWatchLogs() }
            }
        } message: {
            Text("将清空本地巡检日志（不影响账号台账与统计数据）。")
        }
    }

    private var launchdCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            let launchd = appState.uiState?.launchd
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("后台定时巡检")
                            .font(.headline)
                        if let l = launchd {
                            StatusBadge(
                                text: l.loaded ? "运行中" : (l.installed ? "已安装未加载" : "未安装"),
                                color: l.loaded ? .green : (l.installed ? .orange : .secondary),
                                icon: l.loaded ? "checkmark.circle.fill" : "pause.circle"
                            )
                        }
                    }
                    DisclosureGroup("查看技术路径", isExpanded: $vm.showTechnicalPaths) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Plist：\(launchd?.plistPath ?? "~/Library/LaunchAgents/com.aiweko.codex-switcher.plist")")
                                .font(.caption2.monospaced())
                                .foregroundColor(.secondary)
                                .textSelection(.enabled)
                            if let scriptPath = launchd?.scriptPath {
                                Text("目标脚本：\(scriptPath)")
                                    .font(.caption2.monospaced())
                                    .foregroundColor(.secondary)
                                    .textSelection(.enabled)
                            }
                        }
                        .padding(.top, 2)
                    }
                    .font(.caption2)
                    .foregroundColor(.secondary)
                }
                Spacer()
            }

            if !appState.isInstalledInApplications {
                HStack(spacing: 8) {
                    Image(systemName: "info.circle.fill")
                        .foregroundColor(.orange)
                    Text("当前应用未安装到「应用程序」目录；移动位置后请重新点击「更新并重载」。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                .padding(8)
                .background(Color.orange.opacity(0.10))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            HStack(spacing: 12) {
                Picker("巡检间隔", selection: $vm.selectedInterval) {
                    ForEach(intervalOptions, id: \.seconds) { opt in
                        Text(opt.label).tag(opt.seconds)
                    }
                }
                .frame(width: 240)

                Spacer()

                if launchd?.installed == true {
                    Button("停用并卸载", role: .destructive) {
                        Task { await appState.uninstallLaunchd() }
                    }
                    .disabled(appState.isBusy)
                }

                Button(launchd?.installed == true ? "更新并重载" : "安装并启用后台巡检") {
                    Task { await appState.installLaunchd(interval: vm.selectedInterval) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(appState.isBusy)
            }
        }
        .padding(16)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private var logsPanel: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Picker("日志类型", selection: $vm.logTab) {
                    Text("巡检日志").tag(0)
                    Text("操作记录（\(appState.actionHistory.count)）").tag(1)
                }
                .pickerStyle(.segmented)
                .frame(width: 290)

                Spacer()

                if vm.logTab == 0 {
                    Picker("筛选", selection: $vm.levelFilter) {
                        ForEach(LogLevelFilter.allCases) { f in
                            Text(f.rawValue).tag(f)
                        }
                    }
                    .labelsHidden()
                    .frame(width: 88)

                    TextField("搜索关键词…", text: $vm.searchText)
                        .textFieldStyle(.roundedBorder)
                        .controlSize(.small)
                        .frame(width: 170)

                    Button {
                        appState.openInFinder(path: appState.logFilePath.isEmpty ? (appState.uiState?.launchd.logPath ?? "") : appState.logFilePath)
                    } label: {
                        Image(systemName: "folder")
                    }
                    .controlSize(.small)
                    .help("在访达中显示日志")

                    Button {
                        Task { await appState.refreshLogs() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .controlSize(.small)
                    .help("刷新日志")

                    Button {
                        vm.showClearConfirm = true
                    } label: {
                        Image(systemName: "trash")
                    }
                    .controlSize(.small)
                    .help("清空巡检日志")
                    .disabled(appState.isBusy || (!appState.logFileExists && appState.logs.isEmpty))
                }
            }

            if vm.logTab == 0 {
                ScrollViewReader { proxy in
                    ZStack(alignment: .bottomTrailing) {
                        ScrollView {
                            let rows = filteredLogLines
                            if rows.isEmpty {
                                Text(appState.logs.isEmpty
                                     ? (appState.logFileExists ? "巡检日志为空。" : "尚无巡检日志（启用后台巡检或执行一次查额度后会生成）。")
                                     : "没有匹配当前筛选条件的日志行。")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(12)
                            } else {
                                LazyVStack(alignment: .leading, spacing: 3) {
                                    ForEach(rows, id: \.index) { row in
                                        Text(row.text)
                                            .font(.system(size: 11.5, design: .monospaced))
                                            .foregroundColor(colorForLogLine(row.text))
                                            .textSelection(.enabled)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                            .id(row.index)
                                    }
                                }
                                .padding(12)
                            }
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Color(NSColor.textBackgroundColor))
                        .overlay(
                            RoundedRectangle(cornerRadius: 10)
                                .stroke(Color.primary.opacity(0.10), lineWidth: 1)
                        )
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .onChange(of: appState.logs.count) { _, _ in
                            if let lastId = filteredLogLines.last?.index {
                                withAnimation(.easeOut(duration: 0.2)) {
                                    proxy.scrollTo(lastId, anchor: .bottom)
                                }
                            }
                        }

                        if let lastId = filteredLogLines.last?.index {
                            Button {
                                withAnimation(.easeOut(duration: 0.2)) {
                                    proxy.scrollTo(lastId, anchor: .bottom)
                                }
                            } label: {
                                Label("滚到底部", systemImage: "arrow.down.to.line")
                                    .font(.caption2)
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                            .padding(10)
                        }
                    }
                }
            } else {
                ScrollView {
                    if appState.actionHistory.isEmpty {
                        Text("本次启动后尚无操作记录。")
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                    } else {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(appState.actionHistory) { item in
                                HStack(alignment: .top, spacing: 8) {
                                    Image(systemName: item.success ? "checkmark.circle.fill" : "xmark.circle.fill")
                                        .foregroundColor(item.success ? .green : .red)
                                        .font(.caption)
                                    Text(StatusPalette.shortTime(item.timestamp))
                                        .font(.caption.monospaced())
                                        .foregroundColor(.secondary)
                                    Text(item.action)
                                        .font(.caption.weight(.semibold))
                                    Text(item.detail)
                                        .font(.caption)
                                        .foregroundColor(.secondary)
                                        .textSelection(.enabled)
                                    Spacer()
                                }
                                .padding(.vertical, 3)
                                Divider()
                            }
                        }
                        .padding(12)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color(NSColor.textBackgroundColor))
                .overlay(
                    RoundedRectangle(cornerRadius: 10)
                        .stroke(Color.primary.opacity(0.10), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
        .frame(maxHeight: .infinity)
    }

    private func colorForLogLine(_ line: String) -> Color {
        if line.contains("失败") || line.contains("错误") || line.contains("需人工恢复") || line.localizedCaseInsensitiveContains("error") {
            return .red
        }
        if line.contains("[switch]") || line.contains("已切换到") {
            return .blue
        }
        if line.contains("[ignite]") {
            return .orange
        }
        if line.contains("[watch]") {
            return .primary
        }
        return .secondary
    }
}
