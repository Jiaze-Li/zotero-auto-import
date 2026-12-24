#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd -P)"
BUILD_DIR="$ROOT/build"
mkdir -p "$BUILD_DIR"

# Without pypdf or pdftotext the paper text is unreadable and DOIs are missed, so pick a Python that can read PDFs.
AGENT_PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PYTHON=""
for candidate in "$(command -v python3 || true)" /usr/bin/python3; do
    if [[ -n "$candidate" ]] && "$candidate" -c 'import pypdf' >/dev/null 2>&1; then
        PYTHON="$("$candidate" -c 'import sys; print(sys.executable)')"
        break
    fi
done
if [[ -z "$PYTHON" ]] && (PATH="$AGENT_PATH"; command -v pdftotext) >/dev/null; then
    PYTHON="/usr/bin/python3"
fi
if [[ -z "$PYTHON" ]]; then
    echo "Need pypdf or pdftotext to read PDFs. Run: python3 -m pip install pypdf  (or: brew install poppler)" >&2
    exit 1
fi
echo "Using Python: $PYTHON"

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
        <string>$PYTHON</string>
        <string>$ROOT/zotero_auto_import.py</string>
    </array>
    <key>WatchPaths</key>
    <array>
        <string>$HOME/Downloads</string>
    </array>
    <key>ThrottleInterval</key><integer>10</integer>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key><string>$AGENT_PATH</string>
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
