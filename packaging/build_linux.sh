#!/usr/bin/env bash
# Build a Linux folder build, then an AppImage when the tools exist.
set -euo pipefail
if [[ "$(uname -s)" != "Linux" ]]; then
  echo "Run packaging/build_linux.sh on Ubuntu or another Linux distribution." >&2
  exit 1
fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pyinstaller
python packaging/make_icon.py
pyinstaller --noconfirm packaging/eadl_gmail_cleaner.spec
echo "Folder build: dist/EADL Gmail Cleaner"
if command -v appimagetool >/dev/null 2>&1; then
  echo "Package dist/EADL Gmail Cleaner with appimagetool and a desktop entry before release."
else
  echo "appimagetool is not installed. The folder build is ready to wrap as an AppImage or DEB."
fi
