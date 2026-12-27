# Codex Switcher

<p align="center">
  <strong>原生 macOS 菜单栏 + 可视化管理面板的多账号 Codex 切换与额度监控工具</strong><br>
  零第三方依赖 · 凭证仅存本机 macOS Keychain · 官方 CLI 双频刷新 · 事务式原子切号 · 一键校验自更新
</p>

<p align="center">
  <a href="https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml"><img src="https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/aiweiguo/codex-switcher/releases/latest"><img src="https://img.shields.io/github/v/release/aiweiguo/codex-switcher?color=blue" alt="Latest Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/macOS-14.0%2B%20(Apple%20Silicon)-black.svg" alt="macOS 14.0+">
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README_EN.md">English</a> · <a href="CHANGELOG.md">更新日志</a> · <a href="SECURITY.md">安全策略</a> · <a href="CONTRIBUTING.md">参与贡献</a>
</p>

## 界面预览

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-accounts-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-accounts-light.png">
    <img alt="Codex Switcher 概览与账号主面板" src="docs/screenshots/dashboard-accounts-light.png" width="86%">
  </picture>
</p>

<details>
  <summary><strong>查看更多界面截图（菜单栏快捷弹窗 · 趋势与统计 · 自动化与设置）</strong></summary>
  <br>

| 菜单栏快捷弹窗 | 趋势与统计 | 自动化与设置 |
| :---: | :---: | :---: |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/popover-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/popover-light.png"><img alt="Codex Switcher 菜单栏快捷弹窗" src="docs/screenshots/popover-light.png" width="100%"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-analytics-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-analytics-light.png"><img alt="Codex Switcher 趋势与统计" src="docs/screenshots/dashboard-analytics-light.png" width="100%"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/dashboard-settings-dark.png"><source media="(prefers-color-scheme: light)" srcset="docs/screenshots/dashboard-settings-light.png"><img alt="Codex Switcher 自动化与设置" src="docs/screenshots/dashboard-settings-light.png" width="100%"></picture> |

  <p align="center"><sub>点击任意截图可查看 2x 原图；所有截图均为脱敏演示数据并自动跟随 GitHub 浅色 / 深色主题切换。</sub></p>
</details>

---

## 为什么做 Codex Switcher？

当你有多个 Codex（Plus / Pro / Team / Free）账号轮流使用时，常见痛点包括：手动退出再登录麻烦、看不到备用号剩余额度、大 JWT Token 用旧版 `security -i` 写入 Keychain 被截断、后台巡检与桌面端并发写冲突、或者窗口重置后忘了及时感知。

**Codex Switcher** 用「**纯 Python 标准库安全引擎 + 原生 SwiftUI/AppKit macOS 客户端**」彻底解决这些问题：没有 Electron，没有 npm，没有第三方依赖，没有云端遥测，一切凭据只留在你本机的 macOS Keychain 中。

## 架构总览

```text
┌─────────────────────────────────────────────────────────────┐
│             Codex Switcher.app (SwiftUI + AppKit)           │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────────┐ │
│  │ 菜单栏弹窗    │ │ 五大管理面板  │ │ GitHub 自更新校验器   │ │
│  │ & 全局快捷键  │ │ (Swift Charts)│ │ (SHA-256 + codesign) │ │
│  └──────┬───────┘ └──────┬───────┘ └──────────┬───────────┘ │
└─────────┼────────────────┼────────────────────┼─────────────┘
          │ 只读轮询 (零 Keychain) / 受锁写调用    │ HTTPS (GitHub)
          ▼                                      ▼
┌────────────────────────────────────┐   ┌────────────────────┐
│  codex_switcher.py (标准库零依赖)   │   │ GitHub Releases    │
│  • fcntl.flock 跨进程互斥锁         │   │ DMG + SHA256SUMS   │
│  • pending.json 崩溃事务保护        │   └────────────────────┘
│  • 原生 Security.framework (SecItem)│
│  • ~/.codex-switcher/ (0600 脱敏)  │
└─────────┬───────────────┬──────────┘
          ▼               ▼
   macOS Keychain    codex app-server
   (凭证快照加密)     (官方 CLI 实时额度)
```

## 核心特性

| 模块 | 核心能力 |
|---|---|
| **概览与账号** | 账号池健康度色块条（合并同步时间与全局自动切号/点火开关）、Hero 当前号卡片、置顶星标与智能排序（当前 → 置顶 → 可轮换付费号 → 仅手动/Free）、分组/状态筛选、等高卡片与紧凑列表双视图、双击快捷编辑、Free 30 天单窗口适配、凭证失效（401/403）前置标红、切号后一键重启 Codex 桌面端 |
| **趋势与统计** | Swift Charts 主窗口折线趋势图、联动筛选的各账号周额度对比柱状图、消耗速率与可用时长估算、脱敏 **CSV 导出** |
| **自动化与设置** | 居中 4 标签与仅改动时浮出的底部保存栏：`外观与热键`（跟随系统/浅色/深色、开机自启、`⌥⇧C`/`⌥⇧S` 全局快捷键、静默驻留菜单栏与关闭隐藏程序坞图标）、`切号与刷新`（均衡/周优先/快重置三策略、双频间隔、细粒度通知、切号后重启与续跑）、`自动点火`（本机模型代号自动发现、多号错峰与排程预览、改模型自动清退避）、`更新与备份`（**侧栏/菜单栏/弹窗版本号一键检查与校验覆盖自更新**、脱敏配置导出/导入）；自定义命令默认折叠 |
| **后台巡检与日志** | 一键安装/更新/卸载 LaunchAgent 定时巡检、`watch.log` 自动轮转（上限 2500 行 / 1 MB）与一键清空、级别筛选与关键词搜索 |
| **安全与诊断** | `auth.json` 健康检查、JWT `exp` 有效期检测、`.auth.*.tmp` 残留扫描清理、核心文件校验状态与脱敏诊断报告导出 |

## 双频刷新原理

| 通道 | 默认周期 | 数据源 | 设计目标 |
|---|---|---|---|
| **高频（当前活跃号）** | 每 `60s`（可调 0/30s/60s/2m/5m） | 官方 `codex app-server --listen stdio://`（失败回退本地会话） | **零 Keychain 读取、零内部接口请求**；低额触达阈值时立刻触发自动切号；遇 `.lock` 占用静默跳过 |
| **低频（备用号池）** | 每 `5m`（可调 1m/3m/5m/10m/15m） | `online_quota`（默认关，需手动开启） | 仅在冷却期满、手动点「查额度」或存在待刷新/过重置账号时请求，降低频次 |

## 安装与更新

### 方式一：下载 GitHub Releases（推荐）
1. 前往 [Releases](https://github.com/aiweiguo/codex-switcher/releases/latest) 下载 `Codex-Switcher.dmg` 与 `SHA256SUMS.txt`；
2. 双击 DMG，将 `Codex Switcher.app` 拖入 `Applications`；
3. 由于采用本地 Ad-hoc 签名（无 Apple Developer ID 公证），首次打开若受 Gatekeeper 拦截，请在「应用程序」中**右键 → 打开**，或运行：
   ```bash
   xattr -cr "/Applications/Codex Switcher.app"
   ```
4. 安装后可在 **「设置 → 更新与备份 → 应用更新」** 或菜单栏 **「Codex Switcher → 检查更新…」** 一键自动检查、SHA-256 + `codesign` 校验、优雅退旧并覆盖安装重启。

### 方式二：源码一键测试、构建并覆盖安装
```bash
git clone https://github.com/aiweiguo/codex-switcher.git
cd codex-switcher

# 一键运行全量单测 -> 编译签名打包 -> 优雅退出旧版 -> 覆盖安装到 /Applications 并启动
bash scripts/release_install.sh
```

## CLI 常用命令

```bash
# 在 Codex 客户端登录后，将当前凭证快照安全登记至 Keychain
python3 codex_switcher.py add 主力号 --plan plus

# 查看状态 / 输出只读脱敏 JSON（供面板或外部工具集成）
python3 codex_switcher.py status
python3 codex_switcher.py ui-state

# 手动切号 / 按策略一键切到最优可用号
python3 codex_switcher.py switch 备用号
python3 codex_switcher.py switch-best

# 高频刷新当前活跃号（免 Keychain、走官方 codex app-server）
python3 codex_switcher.py refresh-current

# 全量巡检（--force-online 立即刷备用号）
python3 codex_switcher.py watch --force-online

# 清除点火退避 / 导出导入脱敏配置备份（零凭据）
python3 codex_switcher.py reset-ignite
python3 codex_switcher.py export-profile > profile.json
python3 codex_switcher.py import-profile --json-stdin < profile.json
```

## 合规与安全说明

- **风险提示**：多账号轮换、自动切换、窗口重置后点火以及在线额度查询（`online_quota` 调用非公开 `wham/usage` 接口）**可能违反 OpenAI 服务条款中禁止规避用量限制的规定，存在限流或封禁风险**。`online_quota` 与 `ignite_enabled` 默认均为 **关闭**，开启即由使用者自行承担风险。
- **零遥测与本地隔离**：本软件不收集或上传任何数据；所有凭证仅存本机 macOS Keychain（service: `com.aiweko.codex-switcher`）；`~/.codex-switcher/` 下所有台账、配置、历史与日志均为 `0600` 脱敏文件。详见 [SECURITY.md](SECURITY.md)。

## 常见问题（FAQ）

<details>
<summary>为什么切号后 Codex 桌面端里还是上一个账号？</summary>
Codex 桌面端只在启动时加载 `~/.codex/auth.json`。切号后点击顶部提示条的「立即重启 Codex」，或在设置中开启 `restart_app` 即可自动加载新账号。
</details>

<details>
<summary>为什么备用号显示「未知/待刷新」？</summary>
官方 `codex app-server` 只能查询当前登录账号的额度。已过重置时间的备用号遵循「绝不猜测满额」原则显示未知；开启 `online_quota` 或手动切换过去即可刷新为真实数值。
</details>

<details>
<summary>彻底卸载怎么操作？</summary>
1. 在「后台巡检与日志」页停用并卸载 LaunchAgent；<br>
2. 删除 `/Applications/Codex Switcher.app` 与 `~/.codex-switcher`；<br>
3. 清理 Keychain：`security delete-generic-password -a <账号名> -s com.aiweko.codex-switcher`。
</details>

## 参与贡献与许可

欢迎提交 Issue 与 Pull Request，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。  
本项目采用 [MIT License](LICENSE) 开源。
