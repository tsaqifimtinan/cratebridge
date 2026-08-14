# serato2rekordbox

Converts a Serato library into a rekordbox-importable XML — crates become playlists, and
hot cues, beatgrids and tags come along.

Python 3 stdlib only. No dependencies.

## Install (Mac app)

Download the `.dmg` from [Releases](../../releases), open it, and drag the app to
Applications.

The first launch will be blocked — macOS says it "can't verify the developer" because the
app isn't notarized (that costs $99/year; this is free and the source is right here). To
allow it:

1. Try to open the app once, and dismiss the warning.
2. Open **System Settings → Privacy & Security**, scroll down to the message about
   Serato2rekordbox, and click **Open Anyway**.
3. Launch it again.

You only do this once. (On older macOS, right-clicking the app and choosing **Open** does
the same thing — that shortcut no longer works on macOS 15 Sequoia and later.)

If you'd rather use the terminal: `xattr -dr com.apple.quarantine
/Applications/Serato2rekordbox.app`

Then: tick the crates you want and click **Convert**.

The line above the crate list shows where it reads from and where the XML goes. To change
either, open **File → Settings…** (⌘, works too) and pick one of the two options:

- **Default locations** — reads `~/Music/_Serato_`, writes `~/Music/rekordbox.xml`. Nothing to
  set up.
- **Custom** — pick your own Serato folder and the folder the XML goes into (for a library on
  an external drive, say).

Your choice is remembered for next time. Converting again writes to the same file and merges
into it, so nothing you converted earlier is lost (see
[below](#adding-to-an-xml-you-already-made)).

## Usage (command line)

Run it straight from the source — no install step:

```sh
python3 serato2rekordbox.py
```

It reads `~/Music/_Serato_` and writes `~/Music/rekordbox.xml` by default. Pass a different
Serato folder as the first argument and a different output with `-o`; `-o -` sends the XML to
stdout instead.

### Folders

Both paths are settings, shared with the app:

```sh
python3 serato2rekordbox.py /Volumes/DJ/_Serato_ -o /Volumes/DJ/rekordbox.xml --save
python3 serato2rekordbox.py                       # uses them from now on
```

`--save` stores them in `~/.config/serato2rekordbox.json` as your custom folders. Delete that
file (or switch the app back to **Default locations**) to go back to the defaults above — your
custom paths are kept either way, so you can switch between the two.

### Choosing crates

On a terminal it lists your crates with their track counts and waits for a selection:

```
  1  GIGS / 2026 is the new 2016      17
  2  GIGS / LOTS 15 DEC               36
  3  GIGS / PROMISE                   33
  ...
 88  techno                           74

2481 entries in 88 crates
select (e.g. 1,3,7-9 / blank = all):
```

Comma-separated numbers and ranges. Blank or `all` converts everything. Only the tracks in
the crates you pick are read and written, so a small selection is much faster than a full
library export.

The counts come straight from the crate files, so a track that has since been moved or
deleted still shows up here — the summary line at the end reports how many were missing.

To skip the prompt entirely:

```sh
python3 serato2rekordbox.py --all -o rekordbox.xml
```

Piped or scripted runs (no terminal on stdin) never prompt and convert the whole library.

### Adding to an XML you already made

Runs are incremental. If the output file already exists it's read back in first, and only
the crates you picked this time are written — every other playlist, and every track they
reference, is left exactly as it was:

```sh
python3 serato2rekordbox.py -o rekordbox.xml    # pick a few crates
python3 serato2rekordbox.py -o rekordbox.xml    # pick different ones, both end up in there
```

A track already in the file is updated rather than duplicated — matched on its file path,
so it stays one entry no matter how many crates or runs it turns up in. Fields rekordbox
added itself (date added, rating, colour, and so on) are kept; only what comes out of
Serato is refreshed. Re-converting a crate replaces that playlist's contents.

The previous version is copied to `rekordbox.xml.bak` before each merge. To start over
instead, delete the file (or write to a new name). Output to stdout (`-o -`) has nothing to
merge into and is always a fresh export.

The app works the same way — it converts into the XML shown above the crate list every time.

### Importing into rekordbox

Preferences → Advanced → Database → rekordbox XML → set the imported library file to your
`rekordbox.xml`. The XML tree then appears in the sidebar; drag the playlists into your
collection.

## What gets converted

| Serato | rekordbox |
|---|---|
| Crates and their `%%` folder nesting | Playlist folders and playlists |
| Hot cues (position, colour, name) | `POSITION_MARK` — one hot cue plus one memory cue each |
| Beatgrid markers | `TEMPO` (`AverageBpm` from the first marker) |
| ID3 title / artist / album / genre / key | Track fields |

Tracks are referenced in place by absolute path — nothing is copied or modified. The
conversion is read-only against your Serato library.

## Limitations

- Reads MP3, WAV and AIFF cue/beatgrid data. M4A/MP4 files land in the collection without
  duration or BPM; rekordbox fills those in when it analyses them.
- Tracks listed in a crate but missing from disk are skipped and counted in the summary.
- Serato's loops, flips and track colours are not converted.

## Tests

```sh
python3 test_serato2rekordbox.py
```

Checks the binary parsers against known-good values read by hand out of the raw bytes, so a
byte-offset regression fails loudly. Some checks run against the real library in
`~/Music/_Serato_`.

## Building the Mac app

The GUI is [app.py](app.py) — plain tkinter, importing
[serato2rekordbox.py](serato2rekordbox.py). Run it from source with `python3 app.py`.

To bundle it:

```sh
./build.sh
```

That's the whole thing — it installs what's missing on the first run. If there's no
python.org Python it shows you the installer link it found and asks before downloading it
(the install itself needs your password); then it creates `.venv` and puts py2app in it.
Delete `.venv` if you ever want it rebuilt from scratch.

The app icon is built from `finallogo.png` (1024×1024) in the repo root, via `sips` and
`iconutil`. That file and the `icon.icns` it produces are gitignored, so a fresh clone builds
with py2app's default icon until you drop your own artwork in.

It insists on the **python.org universal2** Python (3.12 or 3.13) rather than whatever
`python3` you have: py2app can't bundle Apple's `/usr/bin/python3`, and its Tk 8.5 is the
buggy legacy build. Homebrew's is no good either — arm64-only, so the app wouldn't run on
Intel Macs.

That produces `Serato2rekordbox.dmg`, ad-hoc signed (required for the app to launch at all
on Apple Silicon) with a drag-to-Applications shortcut. Attach it to a GitHub Release.

If a built app won't start, run the binary directly — a double-clicked app swallows
tracebacks:

```sh
./dist/Serato2rekordbox.app/Contents/MacOS/Serato2rekordbox
```

`lipo -archs dist/Serato2rekordbox.app/Contents/MacOS/Serato2rekordbox` should print
`x86_64 arm64`. If it says only `arm64`, the wrong Python built it.
