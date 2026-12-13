#!/bin/sh
# SPDX-License-Identifier: MIT
# Rebuild the 4.1.5 client with the matching compiled Mac UI resources.
set -eu
umask 022
root=$(CDPATH= cd -- "$(dirname "$0")" && pwd -P)
web="$root/../transmission-next-ui"
donor=/Applications/Transmission.app
out="$root/build/local-groups"
dry=false
install_app=false
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) dry=true ;;
    --install) install_app=true ;;
    --web-ui) shift; web=$1 ;;
    --resources) shift; donor=$1 ;;
    --output) shift; out=$1 ;;
    *) echo "Usage: ./build-macos-groups.sh [--web-ui CHECKOUT] [--resources APP] [--output DIRECTORY] [--install] [--dry-run]" >&2; exit 1 ;;
  esac
  shift
done
fail() { echo "$1" >&2; exit 1; }
test "$(uname -s)" = Darwin && test "$(id -u)" != 0 || fail "Run as a regular Mac user."
if [ -x "$root/build/local-tools/cmake/data/bin/cmake" ]; then
  export PATH="$root/build/local-tools/cmake/data/bin:$root/build/local-tools/bin:$PATH"
fi
for tool in cmake ninja clang++ codesign node pnpm; do
  command -v "$tool" >/dev/null || fail "Missing $tool"
done
xcrun --show-sdk-path >/dev/null
test -f "$web/scripts/web-install.mjs" || fail "Pass --web-ui with the Transmission Next UI checkout."
web=$(cd "$web" && pwd -P)
donor=$(cd "$donor" && pwd -P)
source="$donor/Contents"
info="$source/Info.plist"
field() { /usr/bin/plutil -extract "$1" raw -o - "$info"; }
test "$(field CFBundleIdentifier)" = org.m0k.transmission &&
  test "$(field CFBundleShortVersionString)" = 4.1.5 &&
  test "$(field CFBundleVersion)" = 14718.1.599 || fail "Expected Transmission 4.1.5 (14718.1.599)."
codesign --verify --deep --strict "$donor"
if ! codesign -v -R='anchor apple generic and certificate leaf[subject.OU] = "5DPYRBHEAR"' "$donor" 2>/dev/null; then
  test "$(field TNUIResourceVersion)" = 4.1.5 || fail "Use the signed upstream resource app or a previous local build."
fi
test -s "$source/Resources/Base.lproj/MainMenu.nib" && test -s "$source/Resources/Assets.car" || fail "Missing compiled Mac assets."
if git -C "$root" submodule status --recursive | grep -Eq '^[-+U]'; then
  fail "Check the pinned submodules."
fi
echo "Build Transmission with embedded Next UI from $web"
echo "Local app output $out/Release/Transmission.app"
if "$install_app"; then echo "Install the checked build at /Applications/Transmission.app with a backup"; fi
if "$dry"; then exit 0; fi
(
  cd "$web"
  if [ ! -x node_modules/.bin/vite ]; then pnpm install --frozen-lockfile --ignore-scripts; fi
  VITE_APP_DEMO=false pnpm run build
  node --input-type=module -e 'import {inspectBuild} from "./scripts/web-install.mjs"; inspectBuild("dist")'
)
mkdir -p "$out/Release"
out=$(cd "$out" && pwd -P)
export CLANG_MODULE_CACHE_PATH="$out/modules"
cmake -S "$root" -B "$out/build" -G Ninja \
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
  -DCMAKE_BUILD_TYPE=Release \
  -DENABLE_MAC=ON \
  -DTR_MAC_BINARY_ONLY=ON \
  -DENABLE_GTK=OFF \
  -DENABLE_QT=OFF \
  -DENABLE_DAEMON=OFF \
  -DENABLE_UTILS=OFF \
  -DENABLE_TESTS=OFF \
  -DENABLE_NLS=OFF \
  -DREBUILD_WEB=OFF \
  -DWITH_CRYPTO=ccrypto \
  -DUSE_SYSTEM_B64=OFF \
  -DUSE_SYSTEM_DEFLATE=OFF \
  -DUSE_SYSTEM_DHT=OFF \
  -DUSE_SYSTEM_EVENT2=OFF \
  -DUSE_SYSTEM_MINIUPNPC=OFF \
  -DUSE_SYSTEM_NATPMP=OFF \
  -DUSE_SYSTEM_PSL=OFF \
  -DUSE_SYSTEM_UTP=OFF
cmake --build "$out/build" --target transmission-mac --parallel 6
bundle="$out/Release/Transmission.app"
test "$bundle" != "$donor" || fail "Choose an output separate from the resource app."
stage=$(mktemp -d "$out/Release/.assemble.XXXXXXXX")
app="$stage/Transmission.app"
dest="$app/Contents"
mkdir -p "$dest/MacOS" "$dest/Resources"
for part in Frameworks Library PlugIns PkgInfo Info.plist; do
  ditto "$source/$part" "$dest/$part"
done
for item in "$source"/Resources/*; do
  name=$(basename "$item")
  if [ "$name" != public_html ]; then ditto "$item" "$dest/Resources/$name"; fi
done
ditto "$web/dist" "$dest/Resources/public_html"
install -m 755 "$out/build/macosx/Transmission" "$dest/MacOS/Transmission"
plutil -replace TNUIResourceVersion -string 4.1.5 "$dest/Info.plist"
plutil -replace TNUISourceRevision -string "$(git -C "$root" rev-parse --short HEAD)" "$dest/Info.plist"
plutil -replace TNUIWebSHA256 -string "$(shasum -a 256 "$web/dist/index.html" | cut -d' ' -f1)" "$dest/Info.plist"
codesign --force --sign - --options runtime --timestamp=none "$app"
codesign --verify --deep --strict "$app"
cmp "$dest/Resources/public_html/index.html" "$web/dist/index.html"
if [ -e "$bundle" ]; then
  test "$(plutil -extract TNUIResourceVersion raw -o - "$bundle/Contents/Info.plist")" = 4.1.5 || fail "Unmanaged output already exists."
  mv "$bundle" "$stage/previous.app"
fi
mv "$app" "$bundle"
echo "Verified local build $bundle"
if "$install_app"; then
  /usr/bin/python3 "$root/install-macos-groups.py" --build "$bundle"
fi
