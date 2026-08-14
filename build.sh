#!/bin/sh
# Build Serato2rekordbox.app and a drag-to-Applications DMG.
#
# Installs everything it needs: the python.org universal2 Python (not
# /usr/bin/python3, which py2app refuses to bundle, and not Homebrew's, which is
# arm64-only), a .venv, and py2app.
set -e

# Only python.org installs live under /Library/Frameworks, so there's no risk of
# picking up the system or Homebrew one here. Newest wins.
find_python() {
    ls -d /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 2>/dev/null |
        sort -V | tail -1
}

install_python() {
    # Scraped rather than pinned: a hardcoded patch version turns into a 404 within
    # months. Limited to 3.12/3.13 — py2app and Tk lag behind the newest release.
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
.venv/bin/python -c 'import py2app' 2>/dev/null || .venv/bin/pip install py2app

APP="Serato2rekordbox"
rm -rf build dist dmg "$APP.dmg"

# icon.icns from finallogo.png (1024x1024). sips and iconutil ship with macOS, so
# there's nothing to install; setup.py falls back to py2app's icon if it's missing.
if [ -f finallogo.png ]; then
    rm -rf icon.iconset
    mkdir icon.iconset
    for s in 16 32 128 256 512; do
        sips -z $s $s finallogo.png --out "icon.iconset/icon_${s}x${s}.png" >/dev/null
        sips -z $((s * 2)) $((s * 2)) finallogo.png \
            --out "icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns icon.iconset -o icon.icns
    rm -rf icon.iconset
fi

.venv/bin/python setup.py py2app

# ponytail: ask py2app what it built rather than assume — the bundle name comes
# from CFBundleName, and guessing it wrong fails three commands down.
BUNDLE=$(ls -d dist/*.app | head -1)

# Not optional on Apple Silicon: the kernel kills an unsigned arm64 binary.
# Ad-hoc (-s -) costs nothing and satisfies that; it is not notarization.
codesign --force --deep --sign - "$BUNDLE"
codesign --verify --verbose "$BUNDLE"

mkdir dmg
cp -R "$BUNDLE" dmg/
ln -s /Applications dmg/Applications
hdiutil create -volname "$APP" -srcfolder dmg -ov -format UDZO "$APP.dmg"

echo
echo "built $APP.dmg from $BUNDLE"
lipo -archs "$BUNDLE/Contents/MacOS/"* 2>/dev/null | head -1 || true
