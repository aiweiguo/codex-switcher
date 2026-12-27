import Foundation

struct CommandResult {
    let exitCode: Int32
    let stdout: String
    let stderr: String

    var isSuccess: Bool { exitCode == 0 }

    var summaryText: String {
        let out = stdout.trimmingCharacters(in: .whitespacesAndNewlines)
        let err = stderr.trimmingCharacters(in: .whitespacesAndNewlines)
        if !err.isEmpty && !isSuccess { return err }
        if !out.isEmpty { return out }
        if !err.isEmpty { return err }
        return isSuccess ? "完成" : "失败（退出码 \(exitCode)）"
    }
}

enum CoreBridgeError: LocalizedError {
    case pythonNotFound
    case scriptNotFound
    case invalidPayload(String)
    case commandFailed(String)

    var errorDescription: String? {
        switch self {
        case .pythonNotFound:
            return "未找到可用的 python3（已检查 /usr/bin/python3 与 Homebrew 路径）"
        case .scriptNotFound:
            return "未找到内置核心引擎 codex_switcher.py"
        case .invalidPayload(let msg):
            return "解析核心引擎返回失败：\(msg)"
        case .commandFailed(let msg):
            return msg
        }
    }
}

final class CoreBridge {
    let pythonPath: String?
    let scriptPath: String?

    init() {
        pythonPath = Self.locatePython()
        scriptPath = Self.locateScript()
    }

    private static func locatePython() -> String? {
        let candidates = [
            "/usr/bin/python3",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
        ]
        let fm = FileManager.default
        for c in candidates where fm.isExecutableFile(atPath: c) {
            return c
        }
        return nil
    }

    private static func locateScript() -> String? {
        let fm = FileManager.default
        if let resURL = Bundle.main.resourceURL {
            let bundled = resURL.appendingPathComponent("core/codex_switcher.py").path
            if fm.fileExists(atPath: bundled) { return bundled }
        }
        if let envPath = ProcessInfo.processInfo.environment["CODEX_SWITCHER_SCRIPT"],
           !envPath.isEmpty, fm.fileExists(atPath: envPath) {
            return envPath
        }
        let homeScript = (NSHomeDirectory() as NSString).appendingPathComponent("codex-switcher/codex_switcher.py")
        if fm.fileExists(atPath: homeScript) { return homeScript }
        let cwdScript = URL(fileURLWithPath: fm.currentDirectoryPath).appendingPathComponent("codex_switcher.py").path
        if fm.fileExists(atPath: cwdScript) { return cwdScript }
        return nil
    }

    func run(args: [String], stdinData: Data? = nil) async throws -> CommandResult {
        guard let py = pythonPath else { throw CoreBridgeError.pythonNotFound }
        guard let script = scriptPath else { throw CoreBridgeError.scriptNotFound }

        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: py)
                proc.arguments = [script] + args
                var env = ProcessInfo.processInfo.environment
                env["PYTHONUTF8"] = "1"
                env["PYTHONIOENCODING"] = "utf-8"
                proc.environment = env

                let outPipe = Pipe()
                let errPipe = Pipe()
                proc.standardOutput = outPipe
                proc.standardError = errPipe

                let inPipe = Pipe()
                if stdinData != nil {
                    proc.standardInput = inPipe
                }

                let group = DispatchGroup()
                var outData = Data()
                var errData = Data()

                do {
                    try proc.run()
                } catch {
                    continuation.resume(throwing: CoreBridgeError.commandFailed("启动核心引擎失败：\(error.localizedDescription)"))
                    return
                }

                if let data = stdinData {
                    inPipe.fileHandleForWriting.write(data)
                    try? inPipe.fileHandleForWriting.close()
                }

                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }
                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }

                proc.waitUntilExit()
                group.wait()

                let outStr = String(data: outData, encoding: .utf8) ?? ""
                let errStr = String(data: errData, encoding: .utf8) ?? ""
                continuation.resume(returning: CommandResult(exitCode: proc.terminationStatus, stdout: outStr, stderr: errStr))
            }
        }
    }

    func fetchUIState() async throws -> UIStateResponse {
        let res = try await run(args: ["ui-state"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        guard let data = res.stdout.data(using: .utf8) else {
            throw CoreBridgeError.invalidPayload("非 UTF-8 输出")
        }
        do {
            return try JSONDecoder().decode(UIStateResponse.self, from: data)
        } catch {
            throw CoreBridgeError.invalidPayload(error.localizedDescription)
        }
    }

    func switchAccount(name: String) async throws -> CommandResult {
        try await run(args: ["switch", name])
    }

    func switchBest() async throws -> CommandResult {
        try await run(args: ["switch-best"])
    }

    func addAccount(name: String, plan: String, forceRebind: Bool) async throws -> CommandResult {
        var args = ["add", name]
        let trimmedPlan = plan.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedPlan.isEmpty {
            args += ["--plan", trimmedPlan]
        }
        if forceRebind {
            args.append("--force-rebind")
        }
        return try await run(args: args)
    }

    func watchNow(forceOnline: Bool = true) async throws -> CommandResult {
        let args = forceOnline ? ["watch", "--force-online"] : ["watch"]
        return try await run(args: args)
    }

    func refreshCurrent() async throws -> RefreshCurrentResponse {
        let res = try await run(args: ["refresh-current"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        guard let data = res.stdout.data(using: .utf8) else {
            throw CoreBridgeError.invalidPayload("refresh-current 非 UTF-8 输出")
        }
        return try JSONDecoder().decode(RefreshCurrentResponse.self, from: data)
    }

    func igniteAccount(name: String, force: Bool = true) async throws -> CommandResult {
        var args = ["ignite", name]
        if force { args.append("--force") }
        args.append("--fail-on-error")
        return try await run(args: args)
    }

    func igniteDueAll() async throws -> CommandResult {
        try await run(args: ["ignite", "--fail-on-error"])
    }

    func resetIgniteBackoff(name: String?) async throws -> CommandResult {
        var args = ["reset-ignite"]
        if let name = name, !name.isEmpty {
            args.append(name)
        }
        return try await run(args: args)
    }

    func recover(name: String?, register: Bool, forceRebind: Bool, clearNoLogin: Bool) async throws -> CommandResult {
        var args = ["recover"]
        if clearNoLogin {
            args.append("--clear-no-login")
        } else {
            if let name = name, !name.isEmpty {
                args.append(name)
            }
            if register { args.append("--register") }
            if forceRebind { args.append("--force-rebind") }
        }
        return try await run(args: args)
    }

    func updateConfig(patch: [String: Any]) async throws -> CommandResult {
        let data = try JSONSerialization.data(withJSONObject: patch, options: [])
        return try await run(args: ["update-config", "--json-stdin"], stdinData: data)
    }

    func setPlan(name: String, plan: String) async throws -> CommandResult {
        try await run(args: ["set-plan", name, "--plan", plan])
    }

    func setAccountMeta(name: String, plan: String?, group: String?, note: String?, autoSwitch: Bool?, pinned: Bool? = nil) async throws -> CommandResult {
        var args = ["set-account-meta", name]
        if let plan = plan {
            args += ["--plan", plan]
        }
        if let group = group {
            args += ["--group", group]
        }
        if let note = note {
            args += ["--note", note]
        }
        if let autoSwitch = autoSwitch {
            args += ["--auto-switch", autoSwitch ? "on" : "off"]
        }
        if let pinned = pinned {
            args += ["--pinned", pinned ? "on" : "off"]
        }
        return try await run(args: args)
    }

    func fetchHistory(hours: Int = 24, limit: Int = 400) async throws -> HistoryResponse {
        let res = try await run(args: ["history", "--hours", "\(hours)", "--limit", "\(limit)"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        guard let data = res.stdout.data(using: .utf8) else {
            throw CoreBridgeError.invalidPayload("历史数据非 UTF-8 输出")
        }
        return try JSONDecoder().decode(HistoryResponse.self, from: data)
    }

    func exportDiagnostics() async throws -> String {
        let res = try await run(args: ["export-diag"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        return res.stdout
    }

    func exportProfile() async throws -> String {
        let res = try await run(args: ["export-profile"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        return res.stdout
    }

    func importProfile(jsonData: Data) async throws -> ProfileImportResponse {
        let res = try await run(args: ["import-profile", "--json-stdin"], stdinData: jsonData)
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        guard let data = res.stdout.data(using: .utf8) else {
            throw CoreBridgeError.invalidPayload("import-profile 非 UTF-8 输出")
        }
        return try JSONDecoder().decode(ProfileImportResponse.self, from: data)
    }

    func removeAccount(name: String, force: Bool) async throws -> CommandResult {
        var args = ["remove", name]
        if force { args.append("--force") }
        return try await run(args: args)
    }

    func cleanTmp() async throws -> CommandResult {
        try await run(args: ["clean-tmp"])
    }

    func clearError() async throws -> CommandResult {
        try await run(args: ["clear-error"])
    }

    func launchdInstall(interval: Int) async throws -> CommandResult {
        var args = ["launchd", "install", "--interval", "\(interval)"]
        if let script = scriptPath {
            args += ["--script", script]
        }
        return try await run(args: args)
    }

    func launchdUninstall() async throws -> CommandResult {
        try await run(args: ["launchd", "uninstall"])
    }

    func fetchLogs(lines: Int = 200) async throws -> LogsResponse {
        let res = try await run(args: ["logs", "--lines", "\(lines)"])
        guard res.isSuccess else {
            throw CoreBridgeError.commandFailed(res.summaryText)
        }
        guard let data = res.stdout.data(using: .utf8) else {
            throw CoreBridgeError.invalidPayload("日志非 UTF-8 输出")
        }
        return try JSONDecoder().decode(LogsResponse.self, from: data)
    }

    func clearLogs() async throws -> CommandResult {
        try await run(args: ["logs", "--clear"])
    }
}
