import AppKit
import SwiftUI
import UniformTypeIdentifiers

private final class DiagnosticsViewModel: ObservableObject {
    @Published var showUninstallGuide = false
}

struct DiagnosticsView: View {
    @ObservedObject var appState: AppState
    @StateObject private var vm = DiagnosticsViewModel()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("凭证加密保存在系统钥匙串，后台同步不读取任何令牌。")
                    .font(.caption)
                    .foregroundColor(.secondary)

                if let state = appState.uiState {
                    authHealthCard(state.authStatus, authPath: state.paths.authPath)
                    fileHealthCard(state)
                    pathsCard(state.paths)
                } else {
                    Text("尚未取得状态数据。")
                        .foregroundColor(.secondary)
                }

                uninstallGuideCard
            }
            .padding(22)
        }
    }

    private func authHealthCard(_ auth: AuthStatusInfo, authPath: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Codex 登录文件健康状态")
                    .font(.headline)
                Spacer()
                StatusBadge(
                    text: auth.valid ? "有效" : (auth.exists ? "身份异常" : "不存在"),
                    color: auth.valid ? .green : (auth.exists ? .red : .orange),
                    icon: auth.valid ? "checkmark.shield.fill" : "exclamationmark.triangle.fill"
                )
            }

            diagRow("文件路径", authPath)
            diagRow("凭证模式", auth.authMode ?? "--")
            diagRow("账号编号", StatusPalette.shortAccountId(auth.accountId))
            if let exp = auth.accessTokenExpiresAt {
                let expired = auth.accessTokenExpired == true
                HStack(alignment: .top) {
                    Text("登录令牌有效期")
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .frame(width: 120, alignment: .leading)
                    Text(StatusPalette.formatTimestamp(exp))
                        .font(.caption.monospaced())
                    StatusBadge(
                        text: expired ? "已过期（切回后自动刷新）" : "有效",
                        color: expired ? .orange : .green,
                        icon: expired ? "clock.badge.exclamationmark" : "checkmark.circle"
                    )
                    Spacer()
                }
            }
            if let matches = auth.matchesCurrentLedger {
                diagRow("与台账当前号匹配", matches ? "一致" : "不一致（请核对或重新登记）")
            }
            if let err = auth.error {
                diagRow("检查结果", err)
            }

            Divider()

            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("残留临时文件")
                        .font(.subheadline.weight(.medium))
                    if auth.leftoverTmpFiles.isEmpty {
                        Text("未发现残留临时文件。")
                            .font(.caption)
                            .foregroundColor(.green)
                    } else {
                        Text("发现 \(auth.leftoverTmpFiles.count) 个：\(auth.leftoverTmpFiles.joined(separator: ", "))")
                            .font(.caption)
                            .foregroundColor(.orange)
                    }
                }
                Spacer()
                Button("清理残留临时文件") {
                    Task { await appState.cleanTmp() }
                }
                .disabled(auth.leftoverTmpFiles.isEmpty || appState.isBusy)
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

    private func fileHealthCard(_ state: UIStateResponse) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("核心文件与事务锁检查")
                .font(.headline)

            statusLine("state.json", ok: state.stateError == nil, detail: state.stateError ?? "严格类型校验通过")
            statusLine("config.json", ok: state.configError == nil, detail: state.configError ?? "严格类型校验通过")
            statusLine("pending.json", ok: state.pending == nil, detail: state.pending == nil ? "无未完成事务" : "存在未完成记录，需人工恢复")
            statusLine("last_error.json", ok: state.lastError == nil, detail: state.lastError.map { "[\($0.stage)/\($0.code)] \($0.message)" } ?? "无最近错误")
            statusLine("安装位置", ok: appState.isInstalledInApplications, detail: Bundle.main.bundlePath)
        }
        .padding(16)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func pathsCard(_ paths: PathsInfo) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("本机目录与快捷入口")
                .font(.headline)
            diagRow("数据目录", paths.homeDir)
            diagRow("Codex 目录", paths.codexHome)
            diagRow("核心引擎", paths.scriptPath)
            diagRow("Python 解释器", appState.bridge.pythonPath ?? "未找到")

            HStack(spacing: 10) {
                Button {
                    appState.openInFinder(path: paths.homeDir)
                } label: {
                    Label("打开数据目录", systemImage: "folder")
                }
                Button {
                    appState.openInFinder(path: paths.codexHome)
                } label: {
                    Label("打开 Codex 目录", systemImage: "folder")
                }
                Spacer()
                Button {
                    exportDiagnosticsReport()
                } label: {
                    Label("导出脱敏诊断报告…", systemImage: "square.and.arrow.up")
                }
            }
            .padding(.top, 4)
        }
        .padding(16)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private var uninstallGuideCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("安全边界")
                .font(.headline)
            Text("• 凭证快照加密保存在系统钥匙串（服务名：com.aiweko.codex-switcher），不通过命令行参数传递。")
                .font(.caption)
                .foregroundColor(.secondary)
            Text("• 切换账号时采用原子替换写入；仅强制断电或异常中断可能残留临时文件。")
                .font(.caption)
                .foregroundColor(.secondary)

            DisclosureGroup("彻底卸载说明", isExpanded: $vm.showUninstallGuide) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("1. 先在「后台巡检与日志」停用并卸载后台巡检。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Text("2. 删除应用与数据目录：/Applications/Codex Switcher.app、~/.codex-switcher")
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .textSelection(.enabled)
                    Text("3. 如需同时清理系统钥匙串记录，可在终端执行：")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Text("security delete-generic-password -a <账号名> -s com.aiweko.codex-switcher")
                        .font(.caption2.monospaced())
                        .padding(8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                        .textSelection(.enabled)
                }
                .padding(.top, 4)
            }
            .font(.caption.weight(.medium))
            .foregroundColor(.secondary)
        }
        .padding(16)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func diagRow(_ key: String, _ value: String) -> some View {
        HStack(alignment: .top) {
            Text(key)
                .font(.caption)
                .foregroundColor(.secondary)
                .frame(width: 120, alignment: .leading)
            Text(value)
                .font(.caption.monospaced())
                .textSelection(.enabled)
            Spacer()
        }
    }

    private func statusLine(_ name: String, ok: Bool, detail: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                .foregroundColor(ok ? .green : .orange)
                .font(.caption)
            Text(name)
                .font(.caption.monospaced().weight(.semibold))
                .frame(width: 112, alignment: .leading)
            Text(detail)
                .font(.caption)
                .foregroundColor(ok ? .secondary : .primary)
                .textSelection(.enabled)
            Spacer()
        }
    }

    private func exportDiagnosticsReport() {
        Task {
            do {
                let json = try await appState.exportDiagnosticsJSON()
                let panel = NSSavePanel()
                let df = DateFormatter()
                df.dateFormat = "yyyyMMdd-HHmm"
                panel.nameFieldStringValue = "codex-switcher-diag-\(df.string(from: Date())).json"
                panel.allowedContentTypes = [.json]
                if panel.runModal() == .OK, let url = panel.url {
                    try json.write(to: url, atomically: true, encoding: .utf8)
                    appState.showBanner("已导出脱敏诊断报告：\(url.lastPathComponent)", isError: false)
                }
            } catch {
                appState.showBanner("导出失败：\(error.localizedDescription)", isError: true)
            }
        }
    }
}
