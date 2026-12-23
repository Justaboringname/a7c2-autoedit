#!/bin/bash
# 建虚拟环境、装依赖、跑一次自检。重跑会重建虚拟环境, 不动照片和账本。
set -euo pipefail
cd "$(dirname "$0")"
[ "$(uname)" = Darwin ] && [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || { echo "需要 macOS 15 以上的 Apple 芯片 Mac" >&2; exit 1; }
xcode-select -p >/dev/null 2>&1 || { echo "先装命令行工具: xcode-select --install" >&2; exit 1; }
PY=
for p in python3.12 python3.13 python3.14 python3.15 python3; do
  command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 12))' && { PY=$p; break; }
done
[ -n "$PY" ] || { echo "需要 Python 3.12 或更新的版本" >&2; exit 1; }
"$PY" -m venv --clear .venv
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
.venv/bin/python scripts/pipeline.py --help >/dev/null
.venv/bin/python -B -c 'import sys; sys.path.insert(0, "scripts"); import autoedit'
echo "装好了。打开插卡自动运行: bash scripts/auto.sh on"
