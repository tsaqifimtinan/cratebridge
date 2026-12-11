#!/bin/sh
# Build Cratebridge.app and a drag-to-Applications DMG.
#
# The UI is SwiftUI (Sources/Cratebridge); the conversion is the unchanged Python
# in serato2rekordbox.py, bundled by PyInstaller so nobody needs Python installed.
# SwiftPM only produces the binary — the .app around it is assembled below.
#
# Installs what it needs: the python.org universal2 Python (not /usr/bin/python3,
# which PyInstaller refuses to bundle, and not Homebrew's, which is arm64-only),
# a .venv, and PyInstaller. Swift comes from the Command Line Tools; full Xcode is
# not required, including for the universal2 (arm64 + x86_64) output.
set -e

APP="Cratebridge"

# Only python.org installs live under /Library/Frameworks, so there's no risk of
# picking up the system or Homebrew one here. Newest wins.
find_python() {
    ls -d /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 2>/dev/null |
        sort -V | tail -1
}

install_python() {
    # Scraped rather than pinned: a hardcoded patch version turns into a 404 within
    # months. Limited to 3.12/3.13 — PyInstaller lags behind the newest release.
    url=$(curl -fsSL --max-time 30 https://www.python.org/downloads/macos/ |
        grep -oE 'https://www\.python\.org/ftp/python/3\.1[23]\.[0-9]+/python-3\.1[23]\.[0-9]+-macos11\.pkg' |
        head -1)
    if [ -z "$url" ]; then
        echo "Couldn't find the installer link. Get the macOS 64-bit universal2" >&2
        echo "installer by hand from https://www.python.org/downloads/macos/" >&2
        exit 1
    fi

    echo "Building the app needs the python.org Python, which isn't installed."
    echo "  $url"
    printf 'Download and install it (asks for your password)? [y/N] '
    read -r reply
    case "$reply" in
        y | Y | yes | YES) ;;
        *) echo "nothing installed" >&2; exit 1 ;;
    esac

    pkg="$(mktemp -d)/python.pkg"
    curl -fL --progress-bar -o "$pkg" "$url"
    sudo installer -pkg "$pkg" -target /
    rm -rf "$(dirname "$pkg")"

    # `installer` skips the GUI's certificate step, and without it pip can't reach
    # PyPI at all — it fails with CERTIFICATE_VERIFY_FAILED.
    for certs in "/Applications/Python 3."*/Install\ Certificates.command; do
        [ -f "$certs" ] && "$certs" >/dev/null 2>&1 || true
    done
}

PY=$(find_python)
if [ -z "$PY" ]; then
    install_python
    PY=$(find_python)
    if [ -z "$PY" ]; then
        echo "Installed, but still no Python under /Library/Frameworks — bailing." >&2
        exit 1
    fi
fi

# ponytail: rebuild the venv only when it's missing. Delete .venv to start clean.
if [ ! -x .venv/bin/python ]; then
    echo "setting up .venv with $PY"
    "$PY" -m venv .venv
fi
.venv/bin/python -c 'import PyInstaller' 2>/dev/null || .venv/bin/pip install pyinstaller

rm -rf pybuild "$APP.app" "$APP.dmg" dmg

# ---------------------------------------------------------------- Python helper
# PyInstaller can only produce a universal2 helper if the Python underneath it is
# one. Checked rather than assumed: a thin .venv would otherwise give a bundle
# that looks fine here and won't launch on Intel.
case "$(lipo -archs .venv/bin/python3)" in
    *x86_64*arm64* | *arm64*x86_64*) ;;
    *) echo "the .venv Python isn't universal2 — delete .venv and re-run" >&2; exit 1 ;;
esac

# --onedir, not --onefile: onefile unpacks itself to a temp dir on every launch,
# which costs about a second per conversion and signs badly inside a bundle.
echo "==> bundling the converter"
.venv/bin/pyinstaller --noconfirm --clean --onedir --console --name s2r \
    --target-arch universal2 \
    --distpath pybuild/dist --workpath pybuild/build --specpath pybuild \
    bridge.py

# ------------------------------------------------------------------------ icon
# sips and iconutil ship with macOS, so there's nothing to install.
if [ -f finallogo.png ]; then
    echo "==> generating the icon"
    rm -rf pybuild/icon.iconset
    mkdir -p pybuild/icon.iconset
    for s in 16 32 128 256 512; do
        sips -z $s $s finallogo.png \
            --out "pybuild/icon.iconset/icon_${s}x${s}.png" >/dev/null
        sips -z $((s * 2)) $((s * 2)) finallogo.png \
            --out "pybuild/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns pybuild/icon.iconset -o pybuild/AppIcon.icns
else
    echo "no finallogo.png — building without an icon" >&2
fi

# -------------------------------------------------------------------- Swift app
echo "==> building the app"
# ponytail: two thin builds glued with lipo. SwiftPM dropped --arch in 6.3, and its
# remaining universal path wants xcbuild from full Xcode; cross-compiling by triple
# needs only the Command Line Tools. Deployment target matches Package.swift.
ARM=arm64-apple-macosx13.0
INTEL=x86_64-apple-macosx13.0
# Ask SwiftPM where it put each binary rather than guess at .build/<triple>/release,
# and copy it out straight away: newer SwiftPM (the swift-build engine) writes every
# triple to the same .build/out/Products/Release, so the second build would otherwise
# overwrite the first and lipo would be handed one thin binary twice.
for triple in $ARM $INTEL; do
    swift build -c release --triple "$triple"
    cp "$(swift build -c release --triple "$triple" --show-bin-path)/$APP" \
        "pybuild/$APP-${triple%%-*}"
done
BIN=pybuild/$APP
lipo -create -output "$BIN" "pybuild/$APP-arm64" "pybuild/$APP-x86_64"

# ---------------------------------------------------------------- assemble .app
echo "==> assembling $APP.app"
CONTENTS="$APP.app/Contents"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources"
cp "$BIN" "$CONTENTS/MacOS/$APP"
cp Resources/Info.plist "$CONTENTS/Info.plist"
[ -f pybuild/AppIcon.icns ] && cp pybuild/AppIcon.icns "$CONTENTS/Resources/AppIcon.icns"
cp -R pybuild/dist/s2r "$CONTENTS/Resources/s2r"

# One version number for the app and the CLI both — VERSION in the Python source.
VERSION=$(sed -n 's/^VERSION = "\(.*\)".*/\1/p' serato2rekordbox.py)
plutil -replace CFBundleShortVersionString -string "$VERSION" "$CONTENTS/Info.plist"
plutil -replace CFBundleVersion -string "$VERSION" "$CONTENTS/Info.plist"

# Not optional on Apple Silicon: the kernel kills an unsigned arm64 binary.
# Ad-hoc (-s -) costs nothing and satisfies that; it is not notarization.
codesign --force --deep --sign - "$APP.app"
codesign --verify --verbose "$APP.app"

# ------------------------------------------------------------------------- dmg
mkdir dmg
cp -R "$APP.app" dmg/
ln -s /Applications dmg/Applications
hdiutil create -volname "$APP" -srcfolder dmg -ov -format UDZO "$APP.dmg"

echo
echo "built $APP.app ($(du -sh "$APP.app" | cut -f1)) and $APP.dmg — version $VERSION"
echo "app:       $(lipo -archs "$CONTENTS/MacOS/$APP")"
echo "converter: $(lipo -archs "$CONTENTS/Resources/s2r/s2r")"
