#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="Codex Switcher"
EXEC_NAME="CodexSwitcher"
BUILD_DIR="$ROOT_DIR/build"
DIST_DIR="$ROOT_DIR/dist"
APP_DIR="$DIST_DIR/${APP_NAME}.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
CORE_DIR="$RESOURCES_DIR/core"
ICONSET_DIR="$BUILD_DIR/AppIcon.iconset"
ICON_ICNS="$BUILD_DIR/AppIcon.icns"
DMG_STAGE="$BUILD_DIR/dmg-stage"
DMG_PATH="$DIST_DIR/Codex-Switcher.dmg"
MODULE_CACHE="${MODULE_CACHE:-/tmp/swift-mc}"

SDK_PATH="$(xcrun --show-sdk-path)"
TARGET="arm64-apple-macosx14.0"

echo "==> 准备构建目录"
rm -rf "$BUILD_DIR" "$APP_DIR" "$DMG_PATH"
mkdir -p "$BUILD_DIR" "$DIST_DIR" "$MACOS_DIR" "$CORE_DIR" "$ICONSET_DIR" "$MODULE_CACHE"

echo "==> 生成应用图标 AppIcon.icns"
CLANG_MODULE_CACHE_PATH="$MODULE_CACHE" swiftc \
    -O -swift-version 5 \
    -module-cache-path "$MODULE_CACHE" \
    -sdk "$SDK_PATH" \
    -target "$TARGET" \
    -framework AppKit \
    -framework CoreGraphics \
    -framework Foundation \
    -o "$BUILD_DIR/generate_icon" \
    "$ROOT_DIR/macos/Resources/generate_icon.swift"

"$BUILD_DIR/generate_icon" "$ICONSET_DIR"
if ! iconutil -c icns "$ICONSET_DIR" -o "$ICON_ICNS" 2>/dev/null; then
    echo "    iconutil 不可用或被限制，改用标准 PNG-ICNS 打包器生成 AppIcon.icns"
    python3 - "$ICONSET_DIR" "$ICON_ICNS" <<'PYEOF'
import struct, sys
from pathlib import Path
iconset, out = Path(sys.argv[1]), Path(sys.argv[2])
mapping = [
    ("icp4", "icon_16x16.png"),
    ("icp5", "icon_32x32.png"),
    ("icp6", "icon_32x32@2x.png"),
    ("ic07", "icon_128x128.png"),
    ("ic08", "icon_256x256.png"),
    ("ic09", "icon_512x512.png"),
    ("ic10", "icon_512x512@2x.png"),
    ("ic11", "icon_16x16@2x.png"),
    ("ic12", "icon_32x32@2x.png"),
    ("ic13", "icon_128x128@2x.png"),
    ("ic14", "icon_256x256@2x.png"),
]
chunks = bytearray()
for tag, fname in mapping:
    data = (iconset / fname).read_bytes()
    chunks += tag.encode("ascii") + struct.pack(">I", 8 + len(data)) + data
out.write_bytes(b"icns" + struct.pack(">I", 8 + len(chunks)) + bytes(chunks))
PYEOF
fi
sips -g format -g pixelWidth -g pixelHeight "$ICON_ICNS" >/dev/null

echo "==> 编译原生 macOS 应用 (${EXEC_NAME})"
CLANG_MODULE_CACHE_PATH="$MODULE_CACHE" swiftc \
    -O -swift-version 5 \
    -module-cache-path "$MODULE_CACHE" \
    -sdk "$SDK_PATH" \
    -target "$TARGET" \
    -framework AppKit \
    -framework SwiftUI \
    -framework Combine \
    -framework ServiceManagement \
    -framework Carbon \
    -framework Charts \
    -framework Foundation \
    -o "$MACOS_DIR/$EXEC_NAME" \
    "$ROOT_DIR"/macos/Sources/*.swift

echo "==> 组装 .app Bundle"
cp "$ROOT_DIR/macos/Info.plist" "$CONTENTS_DIR/Info.plist"
cp "$ICON_ICNS" "$RESOURCES_DIR/AppIcon.icns"
cp "$ROOT_DIR/codex_switcher.py" "$CORE_DIR/codex_switcher.py"
cp "$ROOT_DIR/com.aiweko.codex-switcher.plist" "$CORE_DIR/com.aiweko.codex-switcher.plist"
chmod +x "$MACOS_DIR/$EXEC_NAME" "$CORE_DIR/codex_switcher.py"

echo "==> Ad-hoc 代码签名与校验"
codesign --force --deep --sign - "$APP_DIR"
codesign --verify --deep --strict --verbose=2 "$APP_DIR"

echo "==> 打包 DMG 安装镜像"
mkdir -p "$DMG_STAGE"
cp -R "$APP_DIR" "$DMG_STAGE/${APP_NAME}.app"
ln -s /Applications "$DMG_STAGE/Applications"
cat > "$DMG_STAGE/安装说明.txt" <<'EOF'
Codex Switcher 安装说明
======================

1. 将 "Codex Switcher.app" 拖拽到右侧的 Applications（应用程序）文件夹。
2. 从「应用程序」或启动台打开 Codex Switcher。
   - 由于本机版本使用 Ad-hoc 本地签名（非 Apple Developer ID 公证），
     首次打开若 macOS 提示无法验证开发者，请：
     方式 A：在「应用程序」中右键点击 Codex Switcher -> 打开 -> 确认打开；
     方式 B：在终端执行：xattr -cr "/Applications/Codex Switcher.app"
3. 打开后可同时使用可视化管理面板与右上角菜单栏小图标（关闭主窗口仍常驻菜单栏）。
4. 首次登记账号时 macOS 可能弹出 Keychain 授权提示，请点击「始终允许」。

安全与合规提醒：
- 所有账号凭证快照仅存本机 macOS Keychain，管理面板轮询不读取任何 token。
- 多账号轮换与自动点火可能违反 OpenAI 服务条款，点火与在线额度查询默认关闭，风险自担。
EOF

hdiutil create -volname "$APP_NAME" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_PATH"

echo "==> 构建完成"
echo "    App: $APP_DIR"
echo "    DMG: $DMG_PATH"
