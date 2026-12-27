# Codex Switcher

> 原生 macOS 菜单栏 + 可视化管理面板的多账号 Codex 切换与额度监控工具（零第三方依赖，凭证仅存本机 macOS Keychain）。

[![CI](https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml/badge.svg)](https://github.com/aiweiguo/codex-switcher/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## 核心特性（v1.6.0）

- **纯原生 macOS 桌面应用**：SwiftUI + AppKit + Swift Charts，直接通过系统 `swiftc` 编译为 `.app` 与 `.dmg`（macOS 14.0+，Apple Silicon），零 Electron / npm / SwiftBar 依赖。
- **原生 Keychain 安全存储**：核心引擎 `codex_switcher.py`（纯 Python 标准库）优先调用 macOS `Security.framework`（`SecItem*` API）读写账号快照，不经命令行参数传递，根治大 JWT 截断问题；后台轮询与面板刷新**绝不读取任何凭证**。
- **双频额度刷新**：
  - **高频通道（当前活跃号，默认每 60s）**：通过官方 `codex app-server --listen stdio://` 的 `account/rateLimits/read` 读取 5h/周额度，免 Keychain、零内部 HTTP 接口。
  - **低频通道（备用号，默认每 5m，可选开关）**：按冷却间隔刷新备用号；刚点火待刷新、过重置时间或手动点「查额度」时立即刷新。
- **事务式原子切号与崩溃自愈**：`fcntl.flock` 跨进程锁 + `pending.json` 事务锁定 + 写入后逐字节回读核验；异常中断或外部改写登录文件时停写并引导人工恢复。
- **可视化五大面板**：
  1. **概览与账号**：账号池健康度色块条、Hero 当前号卡片（未到期自动降噪）、置顶星标与智能排序（置顶 → 可轮换付费号 → 仅手动/Free）、筛选与双击快捷编辑、单窗口 Free 30 天适配、凭证失效（401/403）前置标红、切号后一键重启 Codex 桌面端。
  2. **趋势与统计**：Swift Charts 折线趋势图、各账号周额度对比柱状图、消耗速率估算、脱敏 **CSV 导出**。
  3. **自动化与设置（4 分组标签）**：`外观与热键`（跟随系统 / 浅色 / 深色、开机自启、全局快捷键 `⌥⇧C`/`⌥⇧S`、静默驻留菜单栏与关闭隐藏 Dock）、`切号与刷新`（balanced / weekly_first / soonest_reset 三策略、细粒度通知开关）、`自动点火`（本机 API 模型 slug 自动发现、多号错峰点火与排程预览、改模型自动清退避）、`续跑与备份`（脱敏配置一键导出/导入）。
  4. **后台巡检与日志**：一键安装/更新/卸载 LaunchAgent、`watch.log` 自动轮转与清空、级别筛选与关键词搜索。
  5. **安全与诊断**：`auth.json` 健康检查、JWT `exp` 有效期检测、`.auth.*.tmp` 残留扫描清理、脱敏诊断报告导出。
- **可独立于桌面面板使用**：纯 CLI 模式同样完整可用（`add` / `switch` / `switch-best` / `watch` / `refresh-current` / `ignite` / `reset-ignite` / `recover` / `export-profile` / `import-profile`）。

## 合规与安全提示

- **多账号轮换、自动切换、窗口重置后点火以及在线额度查询（`online_quota` 调用内部非公开 `wham/usage` 接口）可能违反 OpenAI 服务条款中禁止规避用量限制的规定，存在限流或封禁风险。**
- `online_quota` 与 `ignite_enabled` 默认均为 **关闭**，开启即代表由使用者自行承担风险。
- 本项目不收集、不上传任何数据；`~/.codex-switcher/` 下所有台账、配置、历史与日志均不含 token，权限为 `0600`。

## 下载与安装

### 方式一：下载 GitHub Releases 安装包
1. 前往 [Releases](https://github.com/aiweiguo/codex-switcher/releases) 下载最新 `Codex-Switcher.dmg` 与 `SHA256SUMS.txt`；
2. 双击 DMG，将 `Codex Switcher.app` 拖入 `Applications`；
3. 由于采用本地 Ad-hoc 签名（无 Apple Developer ID 公证），首次打开若提示无法验证开发者，请在「应用程序」中**右键 → 打开**，或执行：
   ```bash
   xattr -cr "/Applications/Codex Switcher.app"
   ```

### 方式二：源码一键测试、构建并覆盖安装
```bash
git clone https://github.com/aiweiguo/codex-switcher.git
cd codex-switcher

# 一键运行全量单测 -> 编译签名打包 -> 优雅退出旧版 -> 覆盖安装到 /Applications 并启动
bash scripts/release_install.sh
```

若只需分步操作：
```bash
# 运行单元测试（零警告）
python3 -W error::ResourceWarning -m unittest test_switcher.py test_panel.py test_gui_api.py

# 构建 dist/Codex Switcher.app 与 dist/Codex-Switcher.dmg
bash scripts/build_app.sh

# 优雅退出旧版并覆盖安装启动
bash scripts/install_app.sh --open
```

## CLI 常用命令

```bash
# 在 Codex 客户端登录某账号后登记快照到 Keychain
python3 codex_switcher.py add 主力号 --plan plus

# 查看当前状态与只读 JSON 快照
python3 codex_switcher.py status
python3 codex_switcher.py ui-state

# 手动切号 / 一键切到最优号
python3 codex_switcher.py switch 备用号
python3 codex_switcher.py switch-best

# 高频刷新当前活跃号（免 Keychain、走官方 codex app-server）
python3 codex_switcher.py refresh-current

# 巡检刷新（--force-online 立即刷备用号）
python3 codex_switcher.py watch --force-online

# 脱敏配置导出 / 导入（零凭据）
python3 codex_switcher.py export-profile > profile.json
python3 codex_switcher.py import-profile --json-stdin < profile.json
```

## 彻底卸载

1. 在「后台巡检与日志」页停用并卸载 LaunchAgent；
2. 移除 `/Applications/Codex Switcher.app` 与 `~/.codex-switcher`；
3. 如需清理 Keychain 快照，执行：`security delete-generic-password -a <账号名> -s com.aiweko.codex-switcher`。

## License

[MIT](LICENSE)
