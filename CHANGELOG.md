# Changelog

All notable changes to **Codex Switcher** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.7.9] - 2026-12-27

### Fixed
- **Reliably raise Codex desktop window above other windows**: `openCodexApp()` now matches only `.regular` foreground processes (`com.openai.codex`), unhides if hidden, calls `activate(options: [.activateAllWindows, .activateIgnoringOtherApps])`, and invokes `NSWorkspace.openApplication` with `activates = true`.
- **Cleaner floating toast layout**: removed the top colored accent bar and bottom progress strip; placed a compact numeric countdown (`clock 9s`) in the bottom-left corner.

## [1.7.8] - 2026-12-27

### Changed
- **AIWEKO OS visual polish for floating toast**: replaced dull `.regularMaterial` and inactive gray system buttons with adaptive warm-paper surfaces (`#FFFFFF` / `#1A1B1F`), inset top accent bar, calm neutral border, crisp custom amber/ink/neutral buttons that never dim inside non-activating panels, and balanced typography.

## [1.7.7] - 2026-12-27

### Added
- **Native frosted-glass floating notifications (`NotificationToastPanel.swift`)**: replaced `osascript display notification` (which displayed the Script Editor icon and launched Script Editor when clicked) with a non-activating floating toast card inside `Codex Switcher.app`, featuring the app's own icon, status color accent, countdown bar, and one-click actions (including **`复制「继续」并切到 Codex`** on auto-switch).
- Structured `0600` notification queue (`~/.codex-switcher/notify_events.jsonl`, capped at 30 entries) written atomically by `notify()`.

## [1.7.6] - 2026-12-27

### Fixed
- **Auto-ignition suppressed by `online_quota` rollover**: `cmd_watch()` now executes due ignitions **before** calling `online_quota` (and refreshes newly ignited accounts immediately afterward even during cooldown), preventing OpenAI's sliding `now + 5h` preview timestamp from overwriting expired `resets_at` before `ignite_due()` could fire.
- **Sliding un-ignited `100%` window detection**: `apply_quota()` now detects when an online sample keeps `remaining_percent == 100%` while pushing `resets_at` forward by > 90s (not immediately after a pending ignition), marking `unignited_window = true` so `ignite_due()` automatically catches and ignites accounts whose windows already slid forward (e.g., before upgrading).
- **Silent unit tests**: added `CODEX_SWITCHER_DISABLE_NOTIFY=1` guard in `notify()` and enabled it in `test_switcher.py`, `test_gui_api.py`, and `test_panel.py` so running unit tests / `release_install.sh` never pops fake macOS notifications (`a -> b`, `当前 a 仅剩 3%`).

## [1.7.5] - 2026-12-27

### Fixed
- **Desktop relaunch race after auto-switch**: `restart_desktop()` now resolves the desktop app's actual bundle ID (e.g. `com.openai.codex` for `/Applications/ChatGPT.app`), polls `lsappinfo` until the Electron/desktop process has completely exited before relaunching (fixing the race where `open -a Codex` fired while the old instance was still shutting down and silently exited), launches via `open -b <bundle_id>` with `open -a` fallback, and verifies the new instance actually starts (retrying once if needed).

## [1.7.4] - 2026-12-27

### Fixed
- **Transient online quota retry**: `fetch_online_quota()` now retries once (`retry_delay=0.8s`) on transient network, timeout, TLS/SSL, or connection-reset errors while never retrying HTTP status errors (`401`/`403`/`429`/etc.).
- **Auto-clear stale quota error banner**: `watch` now automatically clears `last_error.json` (only when `stage == "quota"`) after a clean online quota refresh round succeeds with zero errors, or when offline/local quota refresh succeeds while `online_quota` is disabled.
- **Human-readable network error copy**: `_safe_message()` now translates `URLError` / timeout / TLS failures into clear messages (e.g., `网络超时`, `TLS/SSL 握手异常`, `网络异常 errno=54`) instead of `URLError errno=None`, without leaking raw URLs or credentials.

## [1.7.3] - 2026-12-27

### Fixed
- **Analytics header & KPI grid layout**: hid the redundant `时间范围` segmented picker label (which wrapped vertically) and locked the 4 KPI cards into a clean 4-column single row so the trend chart remains visible on standard window heights.
- **Settings stepper alignment**: aligned the `额度缓存有效期` value label flush right next to the stepper arrows, matching `重置前提前提醒`.

### Docs
- Added 2x Retina light & dark screenshots (`docs/screenshots/`) using sanitized demo data to both `README.md` and `README_EN.md` via GitHub `<picture>` auto-theming.

## [1.7.2] - 2026-12-27

### Fixed
- **Sidebar footer truncation**: shortened the sidebar footer label from `Codex Switcher vX.Y.Z` to `vX.Y.Z` so the version number is never truncated next to the `检查更新` button.
- **Confusing up-to-date label**: avoid showing an older cached remote version (e.g., `v1.7.0`) when the local build is already newer.
- **Equal-height backup card grid**: aligned single-window Free cards with dual-window Plus cards so bottom `切换` buttons stay horizontally aligned.

### Changed
- **Settings layout & hierarchy**:
  - Removed the persistent top save bar in favor of a single centered tab bar and a floating bottom save bar that appears only when there are unsaved changes.
  - Moved `切号后动作` (restart/resume) from `更新与备份` into `切号与刷新` so the 4th tab focuses purely on updates and backups.
  - Collapsed `高级：自定义点火命令` and `高级：自定义续跑命令` by default (auto-expands when configured) and moved the compliance disclaimer to a compact footer note.
- **Toolbar visual hierarchy**: highlighted `+ 登记账号` as the primary blue CTA only on the `概览与账号` view to avoid competing blue buttons in Settings.
- **Accounts layout**: merged the redundant sync meta line and global `自动切号` / `自动点火` switches into a compact second row inside the pool summary banner, keeping the Hero card focused solely on the active account.
- **Logs, Analytics, Diagnostics & Popover polish**: collapsed LaunchAgent technical paths and uninstall commands into disclosure groups, renamed Finder buttons to `打开数据目录` / `打开 Codex 目录`, linked the weekly comparison bar chart to the account filter, and added a clickable version / `有更新` badge in the menu bar popover footer.

## [1.7.1] - 2026-12-27

### Fixed
- **Update check discoverability & navigation**:
  - Lifted `SettingsTab` to `Models.swift` and added `AppState.selectedSettingsTab` + `openUpdatesPage(autoCheck:)` so opening updates from anywhere always lands directly on the `更新与备份` tab (instead of staying on `外观与热键`).
  - Added a persistent `检查更新` button in the sidebar footer next to the version label (switches to `更新 vX.Y.Z` when an update is available).
  - Added `检查更新…` to both the menu bar popover `⋯` menu and the status bar right-click context menu.
  - Added a download badge on the `自动化与设置` sidebar item when an update is available.

### Changed
- **Simplified & unified Chinese UI copy**: removed raw `snake_case` config keys, internal API paths, CLI flags, and verbose explanatory text across Settings, Accounts, Logs, Analytics, Diagnostics, Menu Bar Popover, and tooltips while preserving product names and essential diagnostics details.

## [1.7.0] - 2026-12-27

### Added
- **In-app GitHub Releases updater** (`UpdateManager.swift`): automatic silent update checks on launch (configurable), manual check from menu bar or Settings, strict GitHub HTTPS host allowlist, `SHA256SUMS.txt` digest verification, `codesign --verify --deep --strict` verification, atomic swap with `.prev` rollback, and relaunch.
- **Standard open-source repository suite**: `README_EN.md`, `CHANGELOG.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, Issue/PR templates, and automated `.github/workflows/release.yml` publishing workflow on `v*` tags.
- Sidebar badge button when a newer GitHub Release is available and a `检查更新…` menu item in the macOS App menu.

### Changed
- Renamed the 4th Settings tab from `续跑与备份` to `更新与备份` and added the `应用更新（GitHub Releases）` section.

## [1.6.0] - 2026-12-27

### Added
- **Initial public open-source release** on GitHub (`MIT License`), CI workflow (`.github/workflows/ci.yml`), and one-command `scripts/release_install.sh`.
- **Appearance theme switcher**: Follow System / Light / Dark (`NSApp.appearance`).
- **4-tab Settings layout**: `外观与热键`, `切号与刷新`, `自动点火`, `续跑与备份`.
- **Pinned accounts (`--pinned on/off`) & smart ordering**: current → pinned → rotatable paid multi-window → manual-only / Free accounts.
- **Pool health strip & card hover polish**: compact per-account health blocks in the pool banner, 3pt status accent bar, hover border highlight, pencil edit shortcut, and double-click editing.
- **Sanitized profile backup (`export-profile` / `import-profile --json-stdin`)**: exports/imports config and existing account labels with zero credentials and zero `account_id`.
- **Granular notification toggles**: `notify_on_switch`, `notify_on_exhausted`, and `notify_on_recovery`.
- Mini `↻` button in the menu bar popover to trigger instant `refresh-current`, plus pool health summary inside the menu bar tooltip.

### Fixed
- Fixed clipped multi-line toggle descriptions in grouped light-mode Settings forms.
- Fixed truncated reset timestamps in the 344px menu bar popover via `compactResetText`.
- Decluttered the Hero card by showing the primary manual Ignite button only when due.

## [1.5.0] - 2026-12-27

### Added
- **Dual-frequency quota refresh**:
  - High-frequency `refresh-current` command (default every 60s, no Keychain read, uses official `codex app-server`), triggering immediate auto-switch if below threshold.
  - Low-frequency `online_quota` cooldown (`online_quota_interval_seconds`, default 300s) with `watch --force-online` bypass and automatic override for pending-refresh / past-reset accounts.

## [1.4.2] - 2026-12-27

### Fixed
- Stopped recording transient `LockBusyError` skips into `last_error.json` and auto-cleared stale `lock_busy` warnings after a successful `watch`.
- Displayed `已点火，待刷新新窗口` instead of old past-reset text after a successful ignite.

## [1.4.1] - 2026-12-27

### Fixed
- Fixed SSE parsing in `ignite_request()` so normal `response.created` events containing `"error": null` are no longer falsely rejected as `ignite_failed_event`.
- Prepended `/opt/homebrew/bin` to `PATH` and aligned JSON-RPC handshake (`rateLimitsByLimitId["codex"]`) in `fetch_cli_quota()` for LaunchAgent environments.
- Exposed `ignite_capped` and `ignite_capped_count` in `ui-state` with one-click `重置退避` recovery buttons even after cooldown expires.

## [1.4.0] - 2026-12-27

### Added
- Official `codex app-server` quota source (`cli_quota`, enabled by default).
- Menu bar silent launch & hide-Dock-when-closed preferences.
- Context menu quick-switch submenu, restart Codex shortcut, and smart `⌥⇧S` guard.
- Configurable rotation strategies: `balanced`, `weekly_first`, and `soonest_reset`.
- HTTP 401/403 expired-credential flagging (`auth_invalid`) and automatic recovery clearing.
- `watch.log` automatic trimming & `logs --clear` button; weekly quota comparison bar chart & CSV export in Analytics.
- Multi-account staggered ignite offsets (`ignite_stagger_minutes`) and schedule preview.

## [1.3.0] - 2026-12-27

### Added
- Local Codex model discovery from `~/.codex/models_cache.json` (`available_models` picker in Settings).
- `reset-ignite` command and automatic backoff clearing when changing `ignite_model` / `ignite_command`.
- Smart `best_candidate_improves_current` check, ascending tie-breaker in `pick_best()`, backup account filtering, and post-switch Codex desktop restart banner.

### Fixed
- Fixed status dot color for single-window Free accounts and hid irrelevant Ignite buttons on them.
- Replaced hardcoded version string in the sidebar footer with dynamic bundle version.

## [1.2.2] - 2026-12-27

### Fixed
- Normalized `HTTPError` codes to strings (`http_400`) and handled legacy integer `code` values in `read_last_error()` to eliminate false `last_error_corrupt` alerts.
- Added `--fail-on-error` to `cmd_ignite` so failed ignites report real errors instead of green success toasts.
- Validated `ignite_model` against whitespace before making network requests.

## [1.2.1] - 2026-12-27

### Added
- Native macOS `Security.framework` (`SecItem*` via `ctypes`) Keychain backend eliminating the 4096-byte truncation limit of `security -i`.
- Single-window Free 30-day套餐 detection and `plan_type` auto-fill.
- `manual_hold_low_account` guard, default-off `allow_free_fallback`, and global `auto_switch_enabled` toggle.
- Swift Charts Analytics tab, Carbon global hotkeys (`⌥⇧C` / `⌥⇧S`), sanitized diagnostics export, and LaunchAgent manager.

## [1.0.0] - 2026-12-26

### Added
- Initial native macOS SwiftUI + AppKit desktop dashboard and menu bar app wrapping `codex_switcher.py`.
