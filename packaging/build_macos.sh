#!/usr/bin/env bash
# Build the macOS app on macOS. This cannot be cross-compiled from Windows.
set -euo pipefail
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Run packaging/build_macos.sh on macOS (Intel or Apple Silicon)." >&2
  exit 1
fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pyinstaller
python packaging/make_icon.py
pyinstaller --noconfirm packaging/eadl_gmail_cleaner.spec
hdiutil create -volname "EADL Gmail Cleaner" -srcfolder "dist/EADL Gmail Cleaner" -ov -format UDZO "dist/EADL-Gmail-Cleaner-2.0.0.dmg" || true
echo "App bundle is in dist/EADL Gmail Cleaner. Sign it with an Apple Developer ID before release."
