#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd -P)"
BUILD_DIR="$ROOT/build"
mkdir -p "$BUILD_DIR"

echo "1) Compiling TimeWeaver-style Review dialog..."
swiftc -O "$ROOT/ReviewDialog.swift" -o "$BUILD_DIR/ZoteroReviewDialog"
echo "   Built: $BUILD_DIR/ZoteroReviewDialog"

echo "2) Packaging Zotero 7 local auto-import plugin (.xpi)..."
rm -f "$BUILD_DIR/zotero-local-auto-import.xpi"
(cd "$ROOT/zotero-plugin" && zip -q -r "$BUILD_DIR/zotero-local-auto-import.xpi" manifest.json bootstrap.js)
echo "   Built: $BUILD_DIR/zotero-local-auto-import.xpi"

echo "3) Installing user LaunchAgent (WatchPaths on ~/Downloads)..."
AGENT_ID="com.jiaze.zotero-auto-import"
PLIST="$HOME/Library/LaunchAgents/$AGENT_ID.plist"
mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
    <key>Label</key><string>$AGENT_ID</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>$ROOT/zotero_auto_import.py</string>
    </array>
    <key>WatchPaths</key>
    <array>
        <string>$HOME/Downloads</string>
    </array>
    <key>ThrottleInterval</key><integer>10</integer>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    </dict>
    <key>LimitLoadToSessionType</key><string>Aqua</string>
    <key>StandardOutPath</key><string>/tmp/zotero-auto-import.out.log</string>
    <key>StandardErrorPath</key><string>/tmp/zotero-auto-import.err.log</string>
</dict>
</plist>
EOF

plutil -lint "$PLIST"
launchctl bootout "gui/$UID/$AGENT_ID" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID" "$PLIST"
echo "Done! LaunchAgent installed and watching $HOME/Downloads."
echo "Optional (for direct-to-collection import): install $BUILD_DIR/zotero-local-auto-import.xpi in Zotero -> Tools -> Plugins."
