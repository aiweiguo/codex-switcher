import AppKit
import Charts
import SwiftUI
import UniformTypeIdentifiers

private final class AnalyticsViewModel: ObservableObject {
    @Published var selectedAccountFilter: String = "__ALL__"
}

struct AnalyticsView: View {
    @ObservedObject var appState: AppState
    @StateObject private var vm = AnalyticsViewModel()

    private let ranges: [(label: String, hours: Int)] = [
        ("6小时", 6),
        ("24小时", 24),
        ("7天", 168),
    ]

    private var filteredPoints: [HistoryPoint] {
        let pts = appState.historyResponse?.points ?? []
        if vm.selectedAccountFilter == "__ALL__" {
            return pts
        }
        return pts.filter { $0.account == vm.selectedAccountFilter }
    }

    private var thresholdValue: Double {
        appState.uiState?.config.thresholdPercent ?? 5
    }

    private var currentEstimateText: String {
        guard let cur = appState.uiState?.current,
              let br = appState.historyResponse?.stats.burnRates[cur] else {
            return "样本积累中"
        }
        if let mins = br.estMinutesToThreshold {
            if mins <= 0 { return "已达阈值" }
            if mins < 60 { return "约 \(mins) 分钟" }
            return "约 \(mins / 60)h\(String(format: "%02d", mins % 60))m"
        }
        return String(format: "%.1f%%/h", br.pctPerHour)
    }

    private var currentBurnSubtext: String {
        guard let cur = appState.uiState?.current,
              let br = appState.historyResponse?.stats.burnRates[cur] else {
            return "开启后台巡检后自动积累"
        }
        return String(format: "消耗速率 %.1f%%/小时", br.pctPerHour)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                headerControls
                kpiGrid
                weeklyComparisonCard
                chartCard
                eventsCard
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 16)
        }
        .onAppear {
            Task { await appState.refreshHistory() }
        }
    }

    private var headerControls: some View {
        HStack(spacing: 12) {
            Picker("时间范围", selection: Binding(
                get: { appState.historyHours },
                set: { h in Task { await appState.refreshHistory(hours: h) } }
            )) {
                ForEach(ranges, id: \.hours) { r in
                    Text(r.label).tag(r.hours)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(width: 196)

            Picker("账号筛选", selection: $vm.selectedAccountFilter) {
                Text("全部账号").tag("__ALL__")
                ForEach(appState.uiState?.accounts ?? []) { acct in
                    Text(acct.name).tag(acct.name)
                }
            }
            .frame(width: 170)

            Spacer()

            Button {
                exportCSV()
            } label: {
                Label("导出 CSV…", systemImage: "square.and.arrow.up")
            }
            .controlSize(.small)
            .disabled(filteredPoints.isEmpty)

            Button {
                Task { await appState.refreshHistory() }
            } label: {
                Label("刷新统计", systemImage: "arrow.clockwise")
            }
            .controlSize(.small)
        }
    }

    private var kpiGrid: some View {
        let stats = appState.historyResponse?.stats
        let rotatable = appState.uiState?.poolSummary?.rotatableAvailableCount ?? appState.uiState?.poolSummary?.availableCount ?? 0
        let total = appState.uiState?.poolSummary?.totalCount ?? 0
        return LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
            kpiCard(
                title: "24 小时切换",
                value: "\(stats?.switches24h ?? 0)",
                subtitle: "7 天共 \(stats?.switches7d ?? 0) 次",
                color: .blue
            )
            kpiCard(
                title: "7 天点火",
                value: "\(stats?.ignites7d ?? 0)",
                subtitle: "仅统计成功触发记录",
                color: .orange
            )
            kpiCard(
                title: "可轮换可用号",
                value: "\(rotatable)/\(total)",
                subtitle: "不含「仅手动」保护账号",
                color: rotatable > 0 ? .green : .red
            )
            kpiCard(
                title: "当前号预计可用",
                value: currentEstimateText,
                subtitle: currentBurnSubtext,
                color: .accentColor
            )
        }
    }

    private func kpiCard(title: String, value: String, subtitle: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.caption)
                .foregroundColor(.secondary)
            Text(value)
                .font(.title3.monospacedDigit().bold())
                .foregroundColor(color)
                .lineLimit(1)
            Text(subtitle)
                .font(.caption2)
                .foregroundColor(.secondary)
                .lineLimit(1)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(NSColor.controlBackgroundColor))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private var weeklyComparisonCard: some View {
        let multiAccounts = (appState.uiState?.accounts ?? []).filter { acct in
            let matchesFilter = (vm.selectedAccountFilter == "__ALL__") || (acct.name == vm.selectedAccountFilter)
            return matchesFilter && !acct.isSingleWindow && acct.effectiveWeekly != nil
        }
        return Group {
            if !multiAccounts.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("各账号周额度对比")
                            .font(.headline)
                        Spacer()
                        Text(vm.selectedAccountFilter == "__ALL__" ? "仅展示多窗口账号" : "已按筛选过滤")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                    Chart {
                        ForEach(multiAccounts) { acct in
                            let wk = acct.effectiveWeekly ?? 0
                            BarMark(
                                x: .value("账号", acct.name),
                                y: .value("周剩余%", wk)
                            )
                            .foregroundStyle(StatusPalette.swiftUIColor(for: acct.weeklyColor).opacity(0.85))
                            .cornerRadius(5)
                            .annotation(position: .top) {
                                Text("\(Int(wk.rounded()))%")
                                    .font(.caption2.monospacedDigit())
                                    .foregroundColor(.secondary)
                            }
                        }
                    }
                    .chartYScale(domain: 0...100)
                    .chartYAxis {
                        AxisMarks(values: [0, 50, 100]) { val in
                            AxisGridLine()
                            AxisValueLabel {
                                if let d = val.as(Double.self) {
                                    Text("\(Int(d))%").font(.caption2)
                                }
                            }
                        }
                    }
                    .frame(height: 160)
                }
                .padding(16)
                .background(Color(NSColor.controlBackgroundColor))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(Color.primary.opacity(0.08), lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 12))
            }
        }
    }

    private func exportCSV() {
        let rows = filteredPoints
        guard !rows.isEmpty else { return }
        let iso = ISO8601DateFormatter()
        var lines = ["timestamp_iso,account,primary_percent,weekly_percent"]
        for pt in rows {
            let escapedAcct = pt.account.replacingOccurrences(of: "\"", with: "\"\"")
            let wk = pt.weeklyPercent.map { String(format: "%.2f", $0) } ?? ""
            lines.append("\(iso.string(from: pt.date)),\"\(escapedAcct)\",\(String(format: "%.2f", pt.primaryPercent)),\(wk)")
        }
        let csv = lines.joined(separator: "\n") + "\n"
        let panel = NSSavePanel()
        let df = DateFormatter()
        df.dateFormat = "yyyyMMdd-HHmm"
        panel.nameFieldStringValue = "codex-switcher-history-\(df.string(from: Date())).csv"
        panel.allowedContentTypes = [.commaSeparatedText]
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try csv.write(to: url, atomically: true, encoding: .utf8)
                appState.showBanner("已导出 CSV：\(url.lastPathComponent)", isError: false)
            } catch {
                appState.showBanner("导出 CSV 失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    private var chartCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("主窗口额度变化趋势")
                    .font(.headline)
                Spacer()
                Text("红虚线：自动切换阈值（≤\(Int(thresholdValue))%）")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }

            if filteredPoints.count < 2 {
                VStack(spacing: 8) {
                    Image(systemName: "chart.line.uptrend.xyaxis")
                        .font(.system(size: 32))
                        .foregroundColor(.secondary)
                    Text("历史采样点不足（当前 \(filteredPoints.count) 个）")
                        .font(.callout.weight(.medium))
                    Text("每次查额度或后台巡检会自动记录趋势点（不含凭证）。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: 460)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 44)
            } else {
                Chart {
                    ForEach(filteredPoints) { pt in
                        LineMark(
                            x: .value("时间", pt.date),
                            y: .value("剩余%", pt.primaryPercent)
                        )
                        .foregroundStyle(by: .value("账号", pt.account))
                        .interpolationMethod(.catmullRom)

                        PointMark(
                            x: .value("时间", pt.date),
                            y: .value("剩余%", pt.primaryPercent)
                        )
                        .foregroundStyle(by: .value("账号", pt.account))
                        .symbolSize(18)
                    }

                    RuleMark(y: .value("阈值", thresholdValue))
                        .foregroundStyle(Color.red.opacity(0.75))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [5, 4]))
                }
                .chartYScale(domain: 0...100)
                .chartYAxis {
                    AxisMarks(values: [0, 25, 50, 75, 100]) { val in
                        AxisGridLine()
                        AxisValueLabel {
                            if let d = val.as(Double.self) {
                                Text("\(Int(d))%").font(.caption2)
                            }
                        }
                    }
                }
                .frame(height: 240)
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

    private var eventsCard: some View {
        let events = appState.historyResponse?.events ?? []
        return VStack(alignment: .leading, spacing: 10) {
            Text("近期切换与点火时间线（\(events.count)）")
                .font(.headline)

            if events.isEmpty {
                Text("当前时间范围内尚无切换或点火事件。")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .padding(.vertical, 2)
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(events.prefix(30).enumerated()), id: \.element.id) { idx, ev in
                        HStack(spacing: 10) {
                            Image(systemName: ev.kind == "switch" ? "arrow.left.arrow.right.circle.fill" : "flame.circle.fill")
                                .foregroundColor(ev.kind == "switch" ? .blue : .orange)
                            Text(StatusPalette.formatTimestamp(ev.ts))
                                .font(.caption.monospaced())
                                .foregroundColor(.secondary)
                                .frame(width: 140, alignment: .leading)
                            if ev.kind == "switch" {
                                Text("切换：\(ev.from ?? "无") → \(ev.to ?? "?")")
                                    .font(.callout)
                            } else {
                                Text("点火：\(ev.account ?? "?")")
                                    .font(.callout)
                            }
                            Spacer()
                        }
                        .padding(.vertical, 7)
                        if idx < min(events.count, 30) - 1 {
                            Divider()
                        }
                    }
                }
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
}
