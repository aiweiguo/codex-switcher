#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

echo "==> 1/3 运行单元测试（-W error::ResourceWarning）"
/usr/bin/python3 -W error::ResourceWarning -m unittest test_switcher.py test_panel.py test_gui_api.py

echo "==> 2/3 构建并签名 macOS 应用"
CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-/tmp/swift-mc}" bash scripts/build_app.sh

echo "==> 3/3 优雅退出旧版并覆盖安装启动"
bash scripts/install_app.sh --open
