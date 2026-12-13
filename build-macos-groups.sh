#!/bin/sh
# SPDX-License-Identifier: MIT
set -eu
cd "$(dirname "$0")"
case "${1:-}" in
  --dry-run) dry=true ;;
  "") dry=false ;;
  *) echo "Usage: ./build-macos-groups.sh [--dry-run]" >&2; exit 1 ;;
esac
test "$(uname -s)" = Darwin && test "$(id -u)" != 0 || { echo "Run as a regular Mac user." >&2; exit 1; }
out="$PWD/build/local-groups"
echo "Local build target $out/Release/Transmission.app"
echo "This script never installs or launches Transmission."
if ! xcrun --find ibtool >/dev/null 2>&1 || ! xcodebuild -version | grep -Eq '^Xcode (2[6-9]|[3-9][0-9])([.]|$)'; then
  echo "Select a full Xcode 26 or newer installation with Interface Builder tools." >&2
  exit 1
fi
if git submodule status --recursive | grep -Eq '^[-+U]'; then
  echo "Check the pinned submodules. See docs/Mac-Groups-RPC.md." >&2
  exit 1
fi
if "$dry"; then exit 0; fi
xcodebuild -project Transmission.xcodeproj -target Transmission -configuration Release \
  SYMROOT="$out" OBJROOT="$out/Intermediates" CODE_SIGN_IDENTITY=- CODE_SIGN_STYLE=Manual build
bundle="$out/Release/Transmission.app"
test -x "$bundle/Contents/MacOS/Transmission"
test -s "$bundle/Contents/Resources/public_html/index.html"
codesign --verify --deep --strict "$bundle"
echo "Verified local build $bundle"
