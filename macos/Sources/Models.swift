import AppKit
import Foundation
import SwiftUI

enum AppAppearanceMode: String, CaseIterable, Identifiable {
    case system
    case light
    case dark

    var id: String { rawValue }

    var title: String {
        switch self {
        case .system: return "跟随系统"
        case .light: return "浅色"
        case .dark: return "深色"
        }
    }
}

enum MenuBarDisplayMode: String, CaseIterable, Identifiable {
    case compact
    case standard
    case iconOnly

    var id: String { rawValue }

    var title: String {
        switch self {
        case .compact: return "紧凑（图标 + 百分比）"
        case .standard: return "标准（图标 + 账号名 + 百分比）"
        case .iconOnly: return "仅图标"
        }
    }

    var shortTitle: String {
        switch self {
        case .compact: return "紧凑"
        case .standard: return "标准"
        case .iconOnly: return "仅图标"
        }
    }
}

enum AccountListStyle: String, CaseIterable, Identifiable {
    case cards
    case compact

    var id: String { rawValue }

    var title: String {
        switch self {
        case .cards: return "卡片"
        case .compact: return "紧凑列表"
        }
    }
}

enum DashboardSection: String, CaseIterable, Identifiable {
    case accounts
    case analytics
    case settings
    case watchAndLogs
    case diagnostics

    var id: String { rawValue }

    var title: String {
        switch self {
        case .accounts: return "概览与账号"
        case .analytics: return "趋势与统计"
        case .settings: return "自动化与设置"
        case .watchAndLogs: return "后台巡检与日志"
        case .diagnostics: return "安全与诊断"
        }
    }

    var systemImage: String {
        switch self {
        case .accounts: return "person.2.badge.gearshape"
        case .analytics: return "chart.xyaxis.line"
        case .settings: return "slider.horizontal.3"
        case .watchAndLogs: return "clock.arrow.circlepath"
        case .diagnostics: return "shield.lefthalf.filled"
        }
    }
}

enum SettingsTab: String, CaseIterable, Identifiable {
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

struct CodexModelOption: Codable, Identifiable, Equatable {
    let slug: String
    let displayName: String

    var id: String { slug }

    enum CodingKeys: String, CodingKey {
        case slug
        case displayName = "display_name"
    }
}

struct PoolSummary: Codable {
    let totalCount: Int
    let availableCount: Int
    let rotatableAvailableCount: Int?
    let exhaustedCount: Int
    let unknownCount: Int
    let bestCandidate: String?
    let bestCandidateImprovesCurrent: Bool?
    let igniteDueCount: Int?
    let igniteCappedCount: Int?
    let soonestResetAccount: String?
    let soonestResetAt: Double?
    let soonestResetText: String?

    enum CodingKeys: String, CodingKey {
        case totalCount = "total_count"
        case availableCount = "available_count"
        case rotatableAvailableCount = "rotatable_available_count"
        case exhaustedCount = "exhausted_count"
        case unknownCount = "unknown_count"
        case bestCandidate = "best_candidate"
        case bestCandidateImprovesCurrent = "best_candidate_improves_current"
        case igniteDueCount = "ignite_due_count"
        case igniteCappedCount = "ignite_capped_count"
        case soonestResetAccount = "soonest_reset_account"
        case soonestResetAt = "soonest_reset_at"
        case soonestResetText = "soonest_reset_text"
    }
}

struct UIStateResponse: Codable {
    let ok: Bool
    let schemaVersion: Int?
    let service: String?
    let now: Double
    let paths: PathsInfo
    let stateError: String?
    let configError: String?
    let pending: PendingInfo?
    let lastError: LastErrorInfo?
    let current: String?
    let currentConfirmed: Bool
    let manualHoldLowAccount: String?
    let currentSince: Double?
    let lastSwitchAt: Double?
    let lastOnlineQuotaAt: Double?
    let authStatus: AuthStatusInfo
    let config: SwitcherConfig
    let poolSummary: PoolSummary?
    let availableModels: [CodexModelOption]?
    let igniteSchedule: [IgniteScheduleItem]?
    let accounts: [AccountSummary]
    let launchd: LaunchdStatus
    let menuBar: MenuBarSummary

    enum CodingKeys: String, CodingKey {
        case ok, service, now, paths, pending, current, config, accounts, launchd
        case schemaVersion = "schema_version"
        case stateError = "state_error"
        case configError = "config_error"
        case lastError = "last_error"
        case currentConfirmed = "current_confirmed"
        case manualHoldLowAccount = "manual_hold_low_account"
        case currentSince = "current_since"
        case lastSwitchAt = "last_switch_at"
        case lastOnlineQuotaAt = "last_online_quota_at"
        case authStatus = "auth_status"
        case poolSummary = "pool_summary"
        case availableModels = "available_models"
        case igniteSchedule = "ignite_schedule"
        case menuBar = "menu_bar"
    }
}

struct ProfileImportResponse: Codable {
    let ok: Bool
    let configUpdated: Bool
    let updatedAccounts: [String]
    let skippedAccounts: [String]

    enum CodingKeys: String, CodingKey {
        case ok
        case configUpdated = "config_updated"
        case updatedAccounts = "updated_accounts"
        case skippedAccounts = "skipped_accounts"
    }
}

struct RefreshCurrentResponse: Codable {
    let ok: Bool
    let updated: Bool?
    let skipped: String?
    let account: String?
    let source: String?
    let remainingPercent: Double?
    let needsAutoSwitch: Bool?

    enum CodingKeys: String, CodingKey {
        case ok, updated, skipped, account, source
        case remainingPercent = "remaining_percent"
        case needsAutoSwitch = "needs_auto_switch"
    }
}

struct IgniteScheduleItem: Codable, Identifiable {
    let account: String
    let resetsAt: Double?
    let plannedAt: Double?
    let offsetMinutes: Int
    let delayedByQuiet: Bool
    let inBackoff: Bool
    let alreadyIgnited: Bool
    let statusText: String

    var id: String { account }

    enum CodingKeys: String, CodingKey {
        case account
        case resetsAt = "resets_at"
        case plannedAt = "planned_at"
        case offsetMinutes = "offset_minutes"
        case delayedByQuiet = "delayed_by_quiet"
        case inBackoff = "in_backoff"
        case alreadyIgnited = "already_ignited"
        case statusText = "status_text"
    }
}

struct PathsInfo: Codable {
    let homeDir: String
    let codexHome: String
    let authPath: String
    let statePath: String
    let configPath: String
    let pendingPath: String
    let lastErrorPath: String
    let scriptPath: String

    enum CodingKeys: String, CodingKey {
        case homeDir = "home_dir"
        case codexHome = "codex_home"
        case authPath = "auth_path"
        case statePath = "state_path"
        case configPath = "config_path"
        case pendingPath = "pending_path"
        case lastErrorPath = "last_error_path"
        case scriptPath = "script_path"
    }
}

struct PendingInfo: Codable {
    let phase: String
    let from: String?
    let to: String?
    let hadAuth: Bool?
    let startedAt: Double?

    enum CodingKeys: String, CodingKey {
        case phase, from, to
        case hadAuth = "had_auth"
        case startedAt = "started_at"
    }
}

struct LastErrorInfo: Codable {
    let stage: String
    let code: String
    let message: String
    let at: Double?
}

struct AuthStatusInfo: Codable {
    let exists: Bool
    let valid: Bool
    let authMode: String?
    let accountId: String?
    let error: String?
    let matchesCurrentLedger: Bool?
    let leftoverTmpFiles: [String]
    let accessTokenExpiresAt: Double?
    let accessTokenExpired: Bool?

    enum CodingKeys: String, CodingKey {
        case exists, valid, error
        case authMode = "auth_mode"
        case accountId = "account_id"
        case matchesCurrentLedger = "matches_current_ledger"
        case leftoverTmpFiles = "leftover_tmp_files"
        case accessTokenExpiresAt = "access_token_expires_at"
        case accessTokenExpired = "access_token_expired"
    }
}

struct SwitcherConfig: Codable, Equatable {
    var thresholdPercent: Double
    var igniteEnabled: Bool
    var igniteModel: String
    var igniteCommand: [String]
    var onlineQuota: Bool
    var cliQuota: Bool
    var restartApp: Bool
    var quietStartHour: Int
    var quietEndHour: Int
    var autoResume: Bool
    var resumeCommand: [String]
    var resumeMessage: String
    var quotaMaxAgeSeconds: Double
    var currentRefreshIntervalSeconds: Int
    var onlineQuotaIntervalSeconds: Int
    var igniteMaxFailures: Int
    var igniteBackoffSeconds: Double
    var igniteStaggerMinutes: Int
    var notifyOnEvents: Bool
    var notifyOnSwitch: Bool
    var notifyOnExhausted: Bool
    var notifyOnRecovery: Bool
    var codexAppName: String
    var preResetNotifyMinutes: Int
    var autoSwitchEnabled: Bool
    var allowFreeFallback: Bool
    var rotationStrategy: String

    enum CodingKeys: String, CodingKey {
        case thresholdPercent = "threshold_percent"
        case igniteEnabled = "ignite_enabled"
        case igniteModel = "ignite_model"
        case igniteCommand = "ignite_command"
        case onlineQuota = "online_quota"
        case cliQuota = "cli_quota"
        case restartApp = "restart_app"
        case quietStartHour = "quiet_start_hour"
        case quietEndHour = "quiet_end_hour"
        case autoResume = "auto_resume"
        case resumeCommand = "resume_command"
        case resumeMessage = "resume_message"
        case quotaMaxAgeSeconds = "quota_max_age_seconds"
        case currentRefreshIntervalSeconds = "current_refresh_interval_seconds"
        case onlineQuotaIntervalSeconds = "online_quota_interval_seconds"
        case igniteMaxFailures = "ignite_max_failures"
        case igniteBackoffSeconds = "ignite_backoff_seconds"
        case igniteStaggerMinutes = "ignite_stagger_minutes"
        case notifyOnEvents = "notify_on_events"
        case notifyOnSwitch = "notify_on_switch"
        case notifyOnExhausted = "notify_on_exhausted"
        case notifyOnRecovery = "notify_on_recovery"
        case codexAppName = "codex_app_name"
        case preResetNotifyMinutes = "pre_reset_notify_minutes"
        case autoSwitchEnabled = "auto_switch_enabled"
        case allowFreeFallback = "allow_free_fallback"
        case rotationStrategy = "rotation_strategy"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        thresholdPercent = try c.decodeIfPresent(Double.self, forKey: .thresholdPercent) ?? 5
        igniteEnabled = try c.decodeIfPresent(Bool.self, forKey: .igniteEnabled) ?? false
        igniteModel = try c.decodeIfPresent(String.self, forKey: .igniteModel) ?? ""
        igniteCommand = Self.decodeCommandList(container: c, key: .igniteCommand)
        onlineQuota = try c.decodeIfPresent(Bool.self, forKey: .onlineQuota) ?? false
        cliQuota = try c.decodeIfPresent(Bool.self, forKey: .cliQuota) ?? true
        restartApp = try c.decodeIfPresent(Bool.self, forKey: .restartApp) ?? false
        quietStartHour = try c.decodeIfPresent(Int.self, forKey: .quietStartHour) ?? 23
        quietEndHour = try c.decodeIfPresent(Int.self, forKey: .quietEndHour) ?? 7
        autoResume = try c.decodeIfPresent(Bool.self, forKey: .autoResume) ?? false
        resumeCommand = Self.decodeCommandList(container: c, key: .resumeCommand)
        resumeMessage = try c.decodeIfPresent(String.self, forKey: .resumeMessage) ?? "继续"
        quotaMaxAgeSeconds = try c.decodeIfPresent(Double.self, forKey: .quotaMaxAgeSeconds) ?? 900
        currentRefreshIntervalSeconds = try c.decodeIfPresent(Int.self, forKey: .currentRefreshIntervalSeconds) ?? 60
        onlineQuotaIntervalSeconds = try c.decodeIfPresent(Int.self, forKey: .onlineQuotaIntervalSeconds) ?? 300
        igniteMaxFailures = try c.decodeIfPresent(Int.self, forKey: .igniteMaxFailures) ?? 3
        igniteBackoffSeconds = try c.decodeIfPresent(Double.self, forKey: .igniteBackoffSeconds) ?? 900
        igniteStaggerMinutes = try c.decodeIfPresent(Int.self, forKey: .igniteStaggerMinutes) ?? 0
        notifyOnEvents = try c.decodeIfPresent(Bool.self, forKey: .notifyOnEvents) ?? true
        notifyOnSwitch = try c.decodeIfPresent(Bool.self, forKey: .notifyOnSwitch) ?? true
        notifyOnExhausted = try c.decodeIfPresent(Bool.self, forKey: .notifyOnExhausted) ?? true
        notifyOnRecovery = try c.decodeIfPresent(Bool.self, forKey: .notifyOnRecovery) ?? true
        codexAppName = try c.decodeIfPresent(String.self, forKey: .codexAppName) ?? "Codex"
        preResetNotifyMinutes = try c.decodeIfPresent(Int.self, forKey: .preResetNotifyMinutes) ?? 0
        autoSwitchEnabled = try c.decodeIfPresent(Bool.self, forKey: .autoSwitchEnabled) ?? true
        allowFreeFallback = try c.decodeIfPresent(Bool.self, forKey: .allowFreeFallback) ?? false
        rotationStrategy = try c.decodeIfPresent(String.self, forKey: .rotationStrategy) ?? "balanced"
    }

    init(
        thresholdPercent: Double = 5,
        igniteEnabled: Bool = false,
        igniteModel: String = "",
        igniteCommand: [String] = [],
        onlineQuota: Bool = false,
        cliQuota: Bool = true,
        restartApp: Bool = false,
        quietStartHour: Int = 23,
        quietEndHour: Int = 7,
        autoResume: Bool = false,
        resumeCommand: [String] = [],
        resumeMessage: String = "继续",
        quotaMaxAgeSeconds: Double = 900,
        currentRefreshIntervalSeconds: Int = 60,
        onlineQuotaIntervalSeconds: Int = 300,
        igniteMaxFailures: Int = 3,
        igniteBackoffSeconds: Double = 900,
        igniteStaggerMinutes: Int = 0,
        notifyOnEvents: Bool = true,
        notifyOnSwitch: Bool = true,
        notifyOnExhausted: Bool = true,
        notifyOnRecovery: Bool = true,
        codexAppName: String = "Codex",
        preResetNotifyMinutes: Int = 0,
        autoSwitchEnabled: Bool = true,
        allowFreeFallback: Bool = false,
        rotationStrategy: String = "balanced"
    ) {
        self.thresholdPercent = thresholdPercent
        self.igniteEnabled = igniteEnabled
        self.igniteModel = igniteModel
        self.igniteCommand = igniteCommand
        self.onlineQuota = onlineQuota
        self.cliQuota = cliQuota
        self.restartApp = restartApp
        self.quietStartHour = quietStartHour
        self.quietEndHour = quietEndHour
        self.autoResume = autoResume
        self.resumeCommand = resumeCommand
        self.resumeMessage = resumeMessage
        self.quotaMaxAgeSeconds = quotaMaxAgeSeconds
        self.currentRefreshIntervalSeconds = currentRefreshIntervalSeconds
        self.onlineQuotaIntervalSeconds = onlineQuotaIntervalSeconds
        self.igniteMaxFailures = igniteMaxFailures
        self.igniteBackoffSeconds = igniteBackoffSeconds
        self.igniteStaggerMinutes = igniteStaggerMinutes
        self.notifyOnEvents = notifyOnEvents
        self.notifyOnSwitch = notifyOnSwitch
        self.notifyOnExhausted = notifyOnExhausted
        self.notifyOnRecovery = notifyOnRecovery
        self.codexAppName = codexAppName
        self.preResetNotifyMinutes = preResetNotifyMinutes
        self.autoSwitchEnabled = autoSwitchEnabled
        self.allowFreeFallback = allowFreeFallback
        self.rotationStrategy = rotationStrategy
    }

    private static func decodeCommandList(container: KeyedDecodingContainer<CodingKeys>, key: CodingKeys) -> [String] {
        if let list = try? container.decode([String].self, forKey: key) {
            return list
        }
        return []
    }

    func toPatchDictionary() -> [String: Any] {
        let trimmedApp = codexAppName.trimmingCharacters(in: .whitespacesAndNewlines)
        return [
            "threshold_percent": thresholdPercent,
            "ignite_enabled": igniteEnabled,
            "ignite_model": igniteModel.trimmingCharacters(in: .whitespacesAndNewlines),
            "ignite_command": igniteCommand.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty },
            "online_quota": onlineQuota,
            "cli_quota": cliQuota,
            "restart_app": restartApp,
            "quiet_start_hour": quietStartHour,
            "quiet_end_hour": quietEndHour,
            "auto_resume": autoResume,
            "resume_command": resumeCommand.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty },
            "resume_message": resumeMessage,
            "quota_max_age_seconds": quotaMaxAgeSeconds,
            "current_refresh_interval_seconds": currentRefreshIntervalSeconds,
            "online_quota_interval_seconds": onlineQuotaIntervalSeconds,
            "ignite_max_failures": igniteMaxFailures,
            "ignite_backoff_seconds": igniteBackoffSeconds,
            "ignite_stagger_minutes": igniteStaggerMinutes,
            "notify_on_events": notifyOnEvents,
            "notify_on_switch": notifyOnSwitch,
            "notify_on_exhausted": notifyOnExhausted,
            "notify_on_recovery": notifyOnRecovery,
            "codex_app_name": trimmedApp.isEmpty ? "Codex" : trimmedApp,
            "pre_reset_notify_minutes": preResetNotifyMinutes,
            "auto_switch_enabled": autoSwitchEnabled,
            "allow_free_fallback": allowFreeFallback,
            "rotation_strategy": rotationStrategy,
        ]
    }
}

struct AccountSummary: Codable, Identifiable {
    let name: String
    let plan: String
    let group: String
    let note: String
    let autoSwitchEnabled: Bool
    let pinned: Bool
    let accountId: String?
    let isCurrent: Bool
    let isConfirmedCurrent: Bool
    let isSingleWindow: Bool
    let primaryPercent: Double?
    let primaryLabel: String
    let primaryColor: String
    let primaryResetText: String
    let effectiveFive: Double?
    let effectiveWeekly: Double?
    let weeklyLabel: String
    let fiveColor: String
    let weeklyColor: String
    let resetsAt: Double?
    let weeklyResetsAt: Double?
    let fiveResetText: String
    let weeklyResetText: String
    let quotaPendingRefresh: Bool
    let weeklyPendingRefresh: Bool
    let igniteFailures: Int
    let igniteNextRetryAt: Double?
    let igniteDueNow: Bool
    let igniteInBackoff: Bool
    let igniteCapped: Bool?
    let lastIgniteFor: Double?
    let updatedAt: Double?
    let authInvalid: Bool?
    let authInvalidReason: String?
    let quotaSource: String?

    var id: String { name }

    var primaryResetAt: Double? {
        isSingleWindow ? weeklyResetsAt : resetsAt
    }

    enum CodingKeys: String, CodingKey {
        case name, plan, group, note
        case autoSwitchEnabled = "auto_switch_enabled"
        case pinned
        case accountId = "account_id"
        case isCurrent = "is_current"
        case isConfirmedCurrent = "is_confirmed_current"
        case isSingleWindow = "is_single_window"
        case primaryPercent = "primary_percent"
        case primaryLabel = "primary_label"
        case primaryColor = "primary_color"
        case primaryResetText = "primary_reset_text"
        case effectiveFive = "effective_five"
        case effectiveWeekly = "effective_weekly"
        case weeklyLabel = "weekly_label"
        case fiveColor = "five_color"
        case weeklyColor = "weekly_color"
        case resetsAt = "resets_at"
        case weeklyResetsAt = "weekly_resets_at"
        case fiveResetText = "five_reset_text"
        case weeklyResetText = "weekly_reset_text"
        case quotaPendingRefresh = "quota_pending_refresh"
        case weeklyPendingRefresh = "weekly_pending_refresh"
        case igniteFailures = "ignite_failures"
        case igniteNextRetryAt = "ignite_next_retry_at"
        case igniteDueNow = "ignite_due_now"
        case igniteInBackoff = "ignite_in_backoff"
        case igniteCapped = "ignite_capped"
        case lastIgniteFor = "last_ignite_for"
        case updatedAt = "updated_at"
        case authInvalid = "auth_invalid"
        case authInvalidReason = "auth_invalid_reason"
        case quotaSource = "quota_source"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        plan = try c.decodeIfPresent(String.self, forKey: .plan) ?? ""
        group = try c.decodeIfPresent(String.self, forKey: .group) ?? ""
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
        autoSwitchEnabled = try c.decodeIfPresent(Bool.self, forKey: .autoSwitchEnabled) ?? true
        pinned = try c.decodeIfPresent(Bool.self, forKey: .pinned) ?? false
        accountId = try c.decodeIfPresent(String.self, forKey: .accountId)
        isCurrent = try c.decodeIfPresent(Bool.self, forKey: .isCurrent) ?? false
        isConfirmedCurrent = try c.decodeIfPresent(Bool.self, forKey: .isConfirmedCurrent) ?? false
        effectiveFive = try c.decodeIfPresent(Double.self, forKey: .effectiveFive)
        effectiveWeekly = try c.decodeIfPresent(Double.self, forKey: .effectiveWeekly)
        fiveColor = try c.decodeIfPresent(String.self, forKey: .fiveColor) ?? "gray"
        weeklyColor = try c.decodeIfPresent(String.self, forKey: .weeklyColor) ?? "gray"
        resetsAt = try c.decodeIfPresent(Double.self, forKey: .resetsAt)
        weeklyResetsAt = try c.decodeIfPresent(Double.self, forKey: .weeklyResetsAt)
        fiveResetText = try c.decodeIfPresent(String.self, forKey: .fiveResetText) ?? "重置 --"
        weeklyResetText = try c.decodeIfPresent(String.self, forKey: .weeklyResetText) ?? "重置 --"
        isSingleWindow = try c.decodeIfPresent(Bool.self, forKey: .isSingleWindow) ?? false
        primaryPercent = try c.decodeIfPresent(Double.self, forKey: .primaryPercent) ?? effectiveFive
        primaryLabel = try c.decodeIfPresent(String.self, forKey: .primaryLabel) ?? (isSingleWindow ? "30天" : "5h")
        primaryColor = try c.decodeIfPresent(String.self, forKey: .primaryColor) ?? fiveColor
        primaryResetText = try c.decodeIfPresent(String.self, forKey: .primaryResetText) ?? (isSingleWindow ? weeklyResetText : fiveResetText)
        weeklyLabel = try c.decodeIfPresent(String.self, forKey: .weeklyLabel) ?? "周"
        quotaPendingRefresh = try c.decodeIfPresent(Bool.self, forKey: .quotaPendingRefresh) ?? false
        weeklyPendingRefresh = try c.decodeIfPresent(Bool.self, forKey: .weeklyPendingRefresh) ?? false
        igniteFailures = try c.decodeIfPresent(Int.self, forKey: .igniteFailures) ?? 0
        igniteNextRetryAt = try c.decodeIfPresent(Double.self, forKey: .igniteNextRetryAt)
        igniteDueNow = try c.decodeIfPresent(Bool.self, forKey: .igniteDueNow) ?? false
        igniteInBackoff = try c.decodeIfPresent(Bool.self, forKey: .igniteInBackoff) ?? false
        igniteCapped = try c.decodeIfPresent(Bool.self, forKey: .igniteCapped)
        lastIgniteFor = try c.decodeIfPresent(Double.self, forKey: .lastIgniteFor)
        updatedAt = try c.decodeIfPresent(Double.self, forKey: .updatedAt)
        authInvalid = try c.decodeIfPresent(Bool.self, forKey: .authInvalid)
        authInvalidReason = try c.decodeIfPresent(String.self, forKey: .authInvalidReason)
        quotaSource = try c.decodeIfPresent(String.self, forKey: .quotaSource)
    }
}

struct HistoryResponse: Codable {
    let ok: Bool
    let hours: Int
    let points: [HistoryPoint]
    let events: [HistoryEvent]
    let stats: HistoryStats
}

struct HistoryPoint: Codable, Identifiable {
    let ts: Double
    let account: String
    let primaryPercent: Double
    let weeklyPercent: Double?

    var id: String { "\(account)-\(ts)" }
    var date: Date { Date(timeIntervalSince1970: ts) }

    enum CodingKeys: String, CodingKey {
        case ts, account
        case primaryPercent = "primary_percent"
        case weeklyPercent = "weekly_percent"
    }
}

struct HistoryEvent: Codable, Identifiable {
    let ts: Double
    let kind: String
    let from: String?
    let to: String?
    let account: String?

    var id: String { "\(kind)-\(ts)-\(to ?? account ?? "")" }
    var date: Date { Date(timeIntervalSince1970: ts) }
}

struct BurnRateInfo: Codable {
    let pctPerHour: Double
    let estMinutesToThreshold: Int?

    enum CodingKeys: String, CodingKey {
        case pctPerHour = "pct_per_hour"
        case estMinutesToThreshold = "est_minutes_to_threshold"
    }
}

struct HistoryStats: Codable {
    let switches24h: Int
    let switches7d: Int
    let ignites7d: Int
    let switchesByAccount: [String: Int]
    let burnRates: [String: BurnRateInfo]

    enum CodingKeys: String, CodingKey {
        case switches24h = "switches_24h"
        case switches7d = "switches_7d"
        case ignites7d = "ignites_7d"
        case switchesByAccount = "switches_by_account"
        case burnRates = "burn_rates"
    }
}

struct LaunchdStatus: Codable {
    let installed: Bool
    let loaded: Bool
    let interval: Int
    let scriptPath: String?
    let plistPath: String
    let logPath: String

    enum CodingKeys: String, CodingKey {
        case installed, loaded, interval
        case scriptPath = "script_path"
        case plistPath = "plist_path"
        case logPath = "log_path"
    }
}

struct MenuBarSummary: Codable {
    let title: String
    let color: String
    let statusKind: String

    enum CodingKeys: String, CodingKey {
        case title, color
        case statusKind = "status_kind"
    }
}

struct LogsResponse: Codable {
    let ok: Bool
    let path: String
    let exists: Bool
    let lines: [String]
}

struct ActionLogEntry: Identifiable {
    let id = UUID()
    let timestamp: Date
    let action: String
    let success: Bool
    let detail: String
}

enum StatusPalette {
    static func swiftUIColor(for key: String) -> Color {
        switch key {
        case "green": return .green
        case "orange": return .orange
        case "red": return .red
        default: return .secondary
        }
    }

    static func nsColor(for key: String) -> NSColor {
        switch key {
        case "green": return .systemGreen
        case "orange": return .systemOrange
        case "red": return .systemRed
        default: return .systemGray
        }
    }

    static func formatPercent(_ value: Double?) -> String {
        guard let v = value else { return "未知/待刷新" }
        return "\(Int(v.rounded()))%"
    }

    static func formatTimestamp(_ ts: Double?) -> String {
        guard let ts = ts else { return "--" }
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return df.string(from: Date(timeIntervalSince1970: ts))
    }

    static func shortTime(_ date: Date) -> String {
        let df = DateFormatter()
        df.dateFormat = "HH:mm:ss"
        return df.string(from: date)
    }

    static func shortAccountId(_ id: String?) -> String {
        guard let id = id, !id.isEmpty else { return "--" }
        if id.count <= 14 { return id }
        return "\(id.prefix(6))…\(id.suffix(6))"
    }

    static func liveResetText(ts: Double?, fallback: String, now: Date) -> String {
        if fallback.hasPrefix("已点火") { return fallback }
        guard let ts = ts else { return fallback }
        let df = DateFormatter()
        df.dateFormat = "MM-dd HH:mm"
        let when = df.string(from: Date(timeIntervalSince1970: ts))
        let nowTs = now.timeIntervalSince1970
        if ts <= nowTs {
            return "已到重置时间（\(when)，待刷新）"
        }
        let secs = Int(ts - nowTs)
        let left: String
        if secs < 60 {
            left = "<1m"
        } else if secs < 3600 {
            left = "\(secs / 60)m"
        } else {
            left = "\(secs / 3600)h\(String(format: "%02d", (secs % 3600) / 60))m"
        }
        return "重置 \(when)（\(left)后）"
    }

    static func compactResetText(ts: Double?, fallback: String, now: Date) -> String {
        if fallback.hasPrefix("已点火") { return "已点火·待刷新" }
        guard let ts = ts else { return "重置 --" }
        let date = Date(timeIntervalSince1970: ts)
        let cal = Calendar.current
        let df = DateFormatter()
        df.dateFormat = cal.isDate(date, inSameDayAs: now) ? "HH:mm" : "MM-dd HH:mm"
        let when = df.string(from: date)
        let nowTs = now.timeIntervalSince1970
        if ts <= nowTs {
            return "\(when) 已到·待刷新"
        }
        let secs = Int(ts - nowTs)
        let left: String
        if secs < 60 {
            left = "<1m"
        } else if secs < 3600 {
            left = "\(secs / 60)m"
        } else {
            left = "\(secs / 3600)h\(String(format: "%02d", (secs % 3600) / 60))m"
        }
        return "\(when) 重置·\(left)"
    }
}
