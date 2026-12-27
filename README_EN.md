# Codex Switcher

<p align="center">
  <strong>Native macOS menu bar &amp; dashboard app for multi-account Codex switching and quota monitoring</strong><br>
  Zero third-party dependencies · Local macOS Keychain storage · Official CLI dual-frequency refresh · Atomic transactions · Verified in-app updates
</p>

<p align="center">
  <a href="https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml"><img src="https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/aiweiguo/codex-switcher/releases/latest"><img src="https://img.shields.io/github/v/release/aiweiguo/codex-switcher?color=blue" alt="Latest Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/macOS-14.0%2B%20(Apple%20Silicon)-black.svg" alt="macOS 14.0+">
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <strong>English</strong> · <a href="CHANGELOG.md">Changelog</a> · <a href="SECURITY.md">Security</a> · <a href="CONTRIBUTING.md">Contributing</a>
</p>

## Screenshots

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-accounts-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-accounts-light.png">
    <img alt="Codex Switcher Accounts Dashboard" src="docs/screenshots/dashboard-accounts-light.png" width="86%">
  </picture>
</p>

<details>
  <summary><strong>More screenshots (Menu Bar Popover · Analytics &amp; Trends · Settings)</strong></summary>
  <br>

| Menu Bar Popover | Analytics &amp; Trends | Settings |
| :---: | :---: | :---: |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/popover-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/popover-light.png"><img alt="Codex Switcher Menu Bar Popover" src="docs/screenshots/popover-light.png" width="100%"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-analytics-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-analytics-light.png"><img alt="Codex Switcher Analytics" src="docs/screenshots/dashboard-analytics-light.png" width="100%"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-settings-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-settings-light.png"><img alt="Codex Switcher Settings" src="docs/screenshots/dashboard-settings-light.png" width="100%"></picture> |

  <p align="center"><sub>Click any screenshot to view the full 2x image; all captures use sanitized demo data and adapt automatically to GitHub's light/dark theme.</sub></p>
</details>

---

## Overview

**Codex Switcher** combines a pure Python stdlib core engine (`codex_switcher.py`) with a native SwiftUI + AppKit macOS desktop app (`macOS 14.0+`, Apple Silicon). No Electron, no npm, no telemetry, and no credentials ever leave your local macOS Keychain.

## Key Features

- **Native macOS Keychain Backend**: Directly uses macOS `Security.framework` (`SecItem*` via `ctypes`), bypassing the 4096-byte line truncation limit of `security -i` on large JWT `auth.json` payloads. Background UI polling never reads credentials.
- **Dual-Frequency Quota Refresh**:
  - **High-frequency (active account, default every 60s)**: Uses official `codex app-server --listen stdio://` (`account/rateLimits/read`), with zero Keychain reads and zero internal HTTP calls.
  - **Low-frequency (backup accounts, default every 5m, opt-in)**: Refreshes standby accounts only when cooldown expires, after reset/ignition, or on manual refresh.
- **Atomic Switch Transactions**: Protected by `fcntl.flock`, `pending.json` crash lock, byte-for-byte read-back verification, and guided manual recovery (`recover`).
- **5 Native Dashboard Views**: Accounts & Pool Health Strip (with compact sync status and quick toggles), filter-linked Analytics & CSV Export (Swift Charts), centered 4-Tab Settings with a floating save bar shown only when dirty (Appearance / Switching, Refresh & Post-Switch / Auto-Ignite / Updates & Backup, with advanced commands collapsed by default), LaunchAgent Watch & Log Viewer, and Security Diagnostics.
- **Verified In-App Auto-Updater**: Checks GitHub Releases, validates `https://github.com` origins, verifies `SHA256SUMS.txt` + `codesign --verify --deep --strict`, atomically replaces `/Applications/Codex Switcher.app` with rollback protection, and relaunches.
- **Multi-Strategy Rotation & Single-Window Support**: Supports `balanced`, `weekly_first`, and `soonest_reset` strategies, pinned account ordering, Free 30-day single-window detection, and 401/403 expired-credential flagging.

## Installation

### Download from Releases
1. Download `Codex-Switcher.dmg` and `SHA256SUMS.txt` from [GitHub Releases](https://github.com/aiweiguo/codex-switcher/releases/latest).
2. Drag `Codex Switcher.app` into `/Applications`.
3. Because local builds are ad-hoc signed (not notarized with Apple Developer ID), right-click → **Open** on first launch, or run:
   ```bash
   xattr -cr "/Applications/Codex Switcher.app"
   ```

### Build & Overwrite-Install from Source
```bash
git clone https://github.com/aiweiguo/codex-switcher.git
cd codex-switcher

# Runs 102 unit tests -> compiles & signs -> quits old app -> installs & launches
bash scripts/release_install.sh
```

## CLI Quick Reference

```bash
python3 codex_switcher.py add primary --plan plus
python3 codex_switcher.py status
python3 codex_switcher.py ui-state
python3 codex_switcher.py switch backup
python3 codex_switcher.py switch-best
python3 codex_switcher.py refresh-current
python3 codex_switcher.py watch --force-online
python3 codex_switcher.py export-profile > profile.json
python3 codex_switcher.py import-profile --json-stdin < profile.json
```

## Disclaimer & Compliance

Multi-account rotation, automated switching, post-reset ignition, and internal online quota queries (`online_quota`) **may violate OpenAI's Terms of Service** regarding circumventing usage limits and carry rate-limiting or account suspension risks. Both `online_quota` and `ignite_enabled` are **disabled by default**. Use at your own risk.

## License

[MIT](LICENSE)
