#!/bin/sh
# Builds "Search Monkey.app" and its disk image, on a Mac with an Apple processor. Needs Rust, Node and uv.
#   sh desktop/build.sh      writes desktop/dist/Search-Monkey.dmg
set -eu

cd "$(dirname "$0")"
root=$(cd .. && pwd)
rm -rf icons dist python-download
mkdir -p dist

# The icon, from the picture of the monkey.
sips -z 1024 1024 "$root/src/search_monkey/server/static/monkey.png" --out dist/monkey.png >/dev/null
npx --yes @tauri-apps/cli@2.13.1 icon dist/monkey.png --output icons >/dev/null

npx --yes @tauri-apps/cli@2.13.1 build --bundles app
app="dist/Search Monkey.app"
cp -R "target/release/bundle/macos/Search Monkey.app" "$app"

# A Python of its own, which can be moved, with Search Monkey and all it needs.
UV_PYTHON_INSTALL_DIR="$PWD/python-download" uv python install --no-bin 3.13
found=$(find "$PWD/python-download" -maxdepth 1 -type d -name 'cpython-3.13.*')
cp -R "$found" "$app/Contents/Resources/python"
python="$app/Contents/Resources/python/bin/python3"
# For the oldest macOS that the app says it runs on, not for the one that builds it.
MACOSX_DEPLOYMENT_TARGET=13.0 uv pip install --python "$python" --python-platform aarch64-apple-darwin \
  --break-system-packages --no-cache "$root[app]"
# Made now, since the app is not written to once it is signed. Not checked against the dates of the files, which copying changes.
"$python" -m compileall -q -f -j 0 --invalidation-mode unchecked-hash "$app/Contents/Resources/python/lib" >/dev/null || true
rm -rf python-download

# Signed by nobody: macOS asks the first time. Signing in Apple's way needs a developer account.
codesign --force --deep --sign - "$app"
codesign --verify --strict "$app"

mkdir dist/image
cp -R "$app" dist/image/
ln -s /Applications dist/image/Applications
hdiutil create -volname "Search Monkey" -srcfolder dist/image -ov -format UDZO dist/Search-Monkey.dmg
rm -rf dist/image dist/monkey.png
