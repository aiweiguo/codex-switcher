import AppKit
import CryptoKit
import Foundation

struct ReleaseUpdateInfo: Equatable {
    let version: String
    let tagName: String
    let htmlURL: URL
    let dmgURL: URL
    let sha256URL: URL
    let notes: String
    let publishedAt: String?
}

enum UpdateStatus: Equatable {
    case idle
    case checking
    case upToDate(latest: String)
    case available(ReleaseUpdateInfo)
    case downloading(String)
    case installing
    case failed(String)
}

@MainActor
final class UpdateManager: ObservableObject {
    @Published var status: UpdateStatus = .idle
    @Published var lastCheckedAt: Date?

    private static let latestReleaseAPI = URL(string: "https://api.github.com/repos/aiweiguo/codex-switcher/releases/latest")!
    private static let dmgAssetName = "Codex-Switcher.dmg"
    private static let checksumAssetName = "SHA256SUMS.txt"

    var currentVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.7.0"
    }

    var availableRelease: ReleaseUpdateInfo? {
        if case .available(let info) = status { return info }
        return nil
    }

    var hasAvailableUpdate: Bool {
        availableRelease != nil
    }

    var isBusy: Bool {
        switch status {
        case .checking, .downloading, .installing:
            return true
        default:
            return false
        }
    }

    static func isAllowedDownloadURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == "https",
              let host = url.host?.lowercased() else { return false }
        return host == "github.com"
            || host == "api.github.com"
            || host.hasSuffix(".githubusercontent.com")
    }

    static func isVersion(_ remote: String, newerThan local: String) -> Bool {
        func parse(_ raw: String) -> [Int] {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            let stripped = trimmed.lowercased().hasPrefix("v") ? String(trimmed.dropFirst()) : trimmed
            let core = stripped.split(separator: "-", maxSplits: 1).first.map(String.init) ?? stripped
            return core.split(separator: ".").map { Int($0) ?? 0 }
        }
        let r = parse(remote)
        let l = parse(local)
        let n = max(r.count, l.count)
        for i in 0..<n {
            let rv = i < r.count ? r[i] : 0
            let lv = i < l.count ? l[i] : 0
            if rv != lv { return rv > lv }
        }
        return false
    }

    func checkForUpdates(silent: Bool = false) async {
        guard !isBusy else { return }
        if !silent { status = .checking }
        var req = URLRequest(url: Self.latestReleaseAPI, timeoutInterval: 15)
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        req.setValue("Codex-Switcher/\(currentVersion)", forHTTPHeaderField: "User-Agent")

        do {
            let (data, resp) = try await URLSession.shared.data(for: req)
            guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
                if !silent {
                    let code = (resp as? HTTPURLResponse)?.statusCode ?? -1
                    status = .failed("检查更新失败（HTTP \(code)）")
                }
                return
            }
            guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let tag = json["tag_name"] as? String else {
                if !silent { status = .failed("Release 响应格式无效") }
                return
            }
            lastCheckedAt = Date()
            let cleanVersion = tag.lowercased().hasPrefix("v") ? String(tag.dropFirst()) : tag
            guard Self.isVersion(cleanVersion, newerThan: currentVersion) else {
                if !silent || !hasAvailableUpdate {
                    status = .upToDate(latest: cleanVersion)
                }
                return
            }
            let htmlURLStr = (json["html_url"] as? String) ?? "https://github.com/aiweiguo/codex-switcher/releases/tag/\(tag)"
            guard let htmlURL = URL(string: htmlURLStr),
                  let assets = json["assets"] as? [[String: Any]] else {
                if !silent { status = .failed("未找到 Release 下载资产") }
                return
            }
            var dmgURL: URL?
            var shaURL: URL?
            for asset in assets {
                guard let name = asset["name"] as? String,
                      let dlStr = asset["browser_download_url"] as? String,
                      let dlURL = URL(string: dlStr) else { continue }
                if name == Self.dmgAssetName {
                    dmgURL = dlURL
                } else if name == Self.checksumAssetName {
                    shaURL = dlURL
                }
            }
            guard let foundDmg = dmgURL, let foundSha = shaURL else {
                if !silent { status = .failed("发现新版 \(tag)，但缺少 DMG 或 SHA256SUMS.txt") }
                return
            }
            let notes = (json["body"] as? String) ?? ""
            let published = json["published_at"] as? String
            status = .available(ReleaseUpdateInfo(
                version: cleanVersion,
                tagName: tag,
                htmlURL: htmlURL,
                dmgURL: foundDmg,
                sha256URL: foundSha,
                notes: notes,
                publishedAt: published
            ))
        } catch {
            if !silent {
                status = .failed("检查更新失败：\(error.localizedDescription)")
            }
        }
    }

    func downloadAndInstall(_ info: ReleaseUpdateInfo) async {
        guard Self.isAllowedDownloadURL(info.dmgURL),
              Self.isAllowedDownloadURL(info.sha256URL) else {
            status = .failed("下载链接不在受信任的 GitHub 域名下，已拒绝")
            return
        }

        let fm = FileManager.default
        let workDir = fm.temporaryDirectory.appendingPathComponent("codex-switcher-update-\(UUID().uuidString)")
        let mountDir = workDir.appendingPathComponent("mnt")
        let stageApp = workDir.appendingPathComponent("Codex Switcher.app")
        let dmgFile = workDir.appendingPathComponent(Self.dmgAssetName)
        var mounted = false

        func cleanupWorkDir() {
            if mounted {
                _ = runSync("/usr/bin/hdiutil", ["detach", mountDir.path, "-quiet"])
                mounted = false
            }
            try? fm.removeItem(at: workDir)
        }

        do {
            try fm.createDirectory(at: mountDir, withIntermediateDirectories: true)

            status = .downloading("正在获取 SHA-256 校验值…")
            let (shaData, shaResp) = try await URLSession.shared.data(from: info.sha256URL)
            guard let httpSha = shaResp as? HTTPURLResponse, httpSha.statusCode == 200,
                  let shaText = String(data: shaData, encoding: .utf8),
                  let expectedHash = Self.extractExpectedSHA256(from: shaText, assetName: Self.dmgAssetName) else {
                cleanupWorkDir()
                status = .failed("无法解析 SHA256SUMS.txt 中的校验值，已取消更新")
                return
            }

            status = .downloading("正在下载 Codex-Switcher.dmg…")
            let (tempDmgURL, dmgResp) = try await URLSession.shared.download(from: info.dmgURL)
            guard let httpDmg = dmgResp as? HTTPURLResponse, httpDmg.statusCode == 200 else {
                cleanupWorkDir()
                status = .failed("下载安装包失败")
                return
            }
            try fm.moveItem(at: tempDmgURL, to: dmgFile)

            status = .downloading("正在校验 SHA-256 完整性…")
            let actualHash = try Self.sha256Hex(of: dmgFile)
            guard actualHash.lowercased() == expectedHash.lowercased() else {
                cleanupWorkDir()
                status = .failed("SHA-256 校验不匹配，已删除下载文件并中止更新")
                return
            }

            status = .downloading("正在验证应用签名…")
            guard runSync("/usr/bin/hdiutil", ["attach", "-nobrowse", "-readonly", "-mountpoint", mountDir.path, dmgFile.path]) == 0 else {
                cleanupWorkDir()
                status = .failed("挂载安装包镜像失败")
                return
            }
            mounted = true

            let mountedApp = mountDir.appendingPathComponent("Codex Switcher.app")
            guard fm.fileExists(atPath: mountedApp.path) else {
                cleanupWorkDir()
                status = .failed("安装包中未找到 Codex Switcher.app")
                return
            }
            guard runSync("/usr/bin/codesign", ["--verify", "--deep", "--strict", mountedApp.path]) == 0 else {
                cleanupWorkDir()
                status = .failed("新版应用签名校验未通过，已中止更新")
                return
            }

            try fm.copyItem(at: mountedApp, to: stageApp)
            _ = runSync("/usr/bin/hdiutil", ["detach", mountDir.path, "-quiet"])
            mounted = false
            try? fm.removeItem(at: dmgFile)

            status = .installing
            let dstApp = "/Applications/Codex Switcher.app"
            let scriptFile = workDir.appendingPathComponent("apply_update.sh")
            let myPID = ProcessInfo.processInfo.processIdentifier
            let script = """
            #!/usr/bin/env bash
            set -euo pipefail
            PID="\(myPID)"
            STAGE="\(Self.shellEscape(stageApp.path))"
            DST="\(Self.shellEscape(dstApp))"
            PREV="${DST}.prev"
            WORK="\(Self.shellEscape(workDir.path))"

            for _ in $(seq 1 40); do
              kill -0 "$PID" 2>/dev/null || break
              sleep 0.2
            done

            rm -rf "$PREV"
            if [ -d "$DST" ]; then
              mv "$DST" "$PREV"
            fi
            if ! mv "$STAGE" "$DST"; then
              if [ -d "$PREV" ]; then
                mv "$PREV" "$DST" || true
              fi
              exit 1
            fi
            rm -rf "$PREV"
            xattr -cr "$DST" 2>/dev/null || true
            open "$DST"
            rm -rf "$WORK"
            """
            try script.write(to: scriptFile, atomically: true, encoding: .utf8)
            try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: scriptFile.path)

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/bin/bash")
            proc.arguments = [scriptFile.path]
            proc.standardInput = FileHandle.nullDevice
            proc.standardOutput = FileHandle.nullDevice
            proc.standardError = FileHandle.nullDevice
            try proc.run()

            NSApplication.shared.terminate(nil)
        } catch {
            cleanupWorkDir()
            status = .failed("更新失败：\(error.localizedDescription)")
        }
    }

    private static func extractExpectedSHA256(from text: String, assetName: String) -> String? {
        for rawLine in text.split(whereSeparator: \.isNewline) {
            let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
            if line.isEmpty { continue }
            let parts = line.split(whereSeparator: { $0 == " " || $0 == "\t" })
            guard parts.count >= 2 else { continue }
            let hash = String(parts[0]).trimmingCharacters(in: .whitespacesAndNewlines)
            let name = String(parts[1]).trimmingCharacters(in: CharacterSet(charactersIn: "* "))
            if (name == assetName || name.hasSuffix("/" + assetName)),
               hash.count == 64,
               hash.allSatisfy({ $0.isHexDigit }) {
                return hash
            }
        }
        return nil
    }

    private static func sha256Hex(of fileURL: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: fileURL)
        defer { try? handle.close() }
        var hasher = SHA256()
        while autoreleasepool(invoking: {
            let chunk = handle.readData(ofLength: 65_536)
            if chunk.isEmpty { return false }
            hasher.update(data: chunk)
            return true
        }) {}
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private nonisolated static func shellEscape(_ s: String) -> String {
        s.replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "$", with: "\\$")
            .replacingOccurrences(of: "`", with: "\\`")
    }

    private nonisolated func runSync(_ path: String, _ args: [String]) -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do {
            try p.run()
            p.waitUntilExit()
            return p.terminationStatus
        } catch {
            return -1
        }
    }
}
