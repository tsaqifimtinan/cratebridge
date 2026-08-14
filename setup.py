"""py2app bundle definition. Build with ./build.sh (see README)."""

from pathlib import Path

from setuptools import setup

from serato2rekordbox import VERSION  # single source of truth, also shown in About

# py2app generates Info.plist from this — there is no hand-written plist to keep in sync.
PLIST = {
    "CFBundleName": "Serato2rekordbox",
    "CFBundleDisplayName": "Serato → rekordbox",
    "CFBundleIdentifier": "com.tsaqifimtinan.serato2rekordbox",
    "CFBundleShortVersionString": VERSION,
    "CFBundleVersion": VERSION,
    "LSMinimumSystemVersion": "11.0",
    "NSHighResolutionCapable": True,
    # Not sandboxed, but macOS still prompts when writing here — these strings are
    # what the prompt shows the user.
    "NSDesktopFolderUsageDescription": "To save the rekordbox XML where you choose.",
    "NSDocumentsFolderUsageDescription": "To save the rekordbox XML where you choose.",
    "NSDownloadsFolderUsageDescription": "To save the rekordbox XML where you choose.",
}

OPTIONS = {"plist": PLIST}
if Path("icon.icns").exists():  # optional — py2app falls back to its default icon
    OPTIONS["iconfile"] = "icon.icns"

setup(
    name="Serato2rekordbox",
    app=["app.py"],  # serato2rekordbox.py comes along because app.py imports it
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
