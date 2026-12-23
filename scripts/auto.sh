#!/bin/bash
# 插卡自动运行的开关。用法: auto.sh on | off | status
set -euo pipefail
SKILL="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=com.justaboringname.a7c2-autoedit
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
APP="$SKILL/A7C2 自动修图.app"
DOMAIN="gui/$(id -u)"

build() {   # build <app 名> <可执行文件> <源码> <bundle id> <权限说明的 plist 片段>
  local app="$SKILL/$1.app"
  [ -x "$app/Contents/MacOS/$2" ] && return      # 有就不重编: 重新编译会让已经给过的权限失效
  mkdir -p "$app/Contents/MacOS"
  cat > "$app/Contents/Info.plist" <<X
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$4</string>
<key>CFBundleName</key><string>$1</string>
<key>CFBundleDisplayName</key><string>$1</string>
<key>CFBundleExecutable</key><string>$2</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>15.0</string>
<key>LSUIElement</key><true/>
$5
</dict></plist>
X
  swiftc -O "$SKILL/scripts/$3" -o "$app/Contents/MacOS/$2"
  codesign --force --sign - --identifier "$4" "$app"
}

build_all() {
  build "A7C2 自动修图" a7c2-auto launcher.swift "$LABEL" \
    '<key>NSRemovableVolumesUsageDescription</key><string>读取存储卡里的新照片，拷到电脑上归档。不会改动或删除卡里的文件。</string>'
  build "A7C2 导入照片" a7c2-photos photos.swift com.justaboringname.a7c2-photos \
    '<key>NSPhotoLibraryUsageDescription</key><string>把相机原片连同修图效果放进相簿 A7C2。不会删除照片。</string>'
}

case "${1:-}" in
on)
  build_all
  cat > "$PLIST" <<X
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$APP/Contents/MacOS/a7c2-auto</string></array>
<key>StartOnMount</key><true/>
<key>StandardErrorPath</key><string>$HOME/Library/Logs/a7c2-autoedit.err.log</string>
</dict></plist>
X
  plutil -lint -s "$PLIST"
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  launchctl enable "$DOMAIN/$LABEL"
  launchctl bootstrap "$DOMAIN" "$PLIST"
  echo "已打开: 插卡就会自动跑" ;;
off)
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  launchctl disable "$DOMAIN/$LABEL"
  echo "已关掉 (plist 留着, 再打开用 on)" ;;
status)
  launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -E "state|runs|last exit" || echo "没打开"
  tail -n 15 "$HOME/Library/Logs/a7c2-autoedit.log" 2>/dev/null || true ;;
*) echo "用法: $0 on | off | status" >&2; exit 2 ;;
esac
