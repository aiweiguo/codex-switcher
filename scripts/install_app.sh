#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC_APP="$ROOT_DIR/dist/Codex Switcher.app"
DST_APP="/Applications/Codex Switcher.app"

if [ ! -d "$SRC_APP" ]; then
    echo "错误: 未找到 $SRC_APP，请先运行 bash scripts/build_app.sh" >&2
    exit 1
fi

echo "==> 检查并优雅退出旧版 Codex Switcher（如有）"
if pgrep -x CodexSwitcher >/dev/null 2>&1; then
    osascript -e 'tell application "Codex Switcher" to quit' >/dev/null 2>&1 || true
    for _ in $(seq 1 10); do
        pgrep -x CodexSwitcher >/dev/null 2>&1 || break
        sleep 0.3
    done
    pkill -x CodexSwitcher >/dev/null 2>&1 || true
fi

echo "==> 覆盖安装到 $DST_APP"
rm -rf "$DST_APP"
cp -R "$SRC_APP" "$DST_APP"
xattr -cr "$DST_APP" 2>/dev/null || true

INSTALLED_VER="$(defaults read "$DST_APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo "unknown")"
echo "==> 已安装完成: $DST_APP (v${INSTALLED_VER})"

if [ "${1:-}" = "--open" ]; then
    echo "==> 启动 Codex Switcher v${INSTALLED_VER}"
    open "$DST_APP"
fi
