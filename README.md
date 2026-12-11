# Cratebridge

Converts a DJ library between Serato and rekordbox, in either direction — crates become
playlists, and hot cues, saved loops, beatgrids and tags come along.

**Cratebridge** is the native macOS app (SwiftUI). The same conversion runs from the command
line as `serato2rekordbox.py` — Python 3 stdlib only, no dependencies. The app bundles its own
Python, so nothing needs installing to use it.

## Install (Mac app)

Download `Cratebridge.dmg` from [Releases](../../releases), open it, and drag the app to
Applications. macOS 13 or later.

The first launch will be blocked. To allow it:

1. Try to open the app once, and dismiss the warning.
2. Open **System Settings → Privacy & Security**, scroll down to the message about
   Cratebridge, and click **Open Anyway**.
3. Launch it again.

You only do this once. (On older macOS, right-clicking the app and choosing **Open** does
the same thing — that shortcut no longer works on macOS 15 Sequoia and later.)

If you'd rather use the terminal: `xattr -dr com.apple.quarantine
/Applications/Cratebridge.app`

Then: drag your `_Serato_` folder onto the window (or press ⌘O), tick the crates you want,
and click **Convert**.

| | |
|---|---|
| ⌘O | Open Serato Folder… |
| ⌘E | Export XML… — pick where the XML goes |
| ⇧⌘E | Export Crates as Text… — a readable tracklist (.txt) |
| ⌘R | Reload crates |
| ⌘A / ⇧⌘A | Select / deselect every crate |
| ⌘F | Find Crate… — jump to the filter field |
| ⌘, | Settings |

Type in the filter field to narrow the list by crate name; ⌘A / ⇧⌘A only touch what's
currently visible, so a filtered Select All won't quietly tick crates you've filtered out.

The line above the crate list shows where it reads from and where the XML goes. To change
either, open **Settings** (⌘,) and pick one of the two options:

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

### The other direction

`--to-serato` reverses it: the XML becomes the input and the Serato folder the output.

```sh
python3 serato2rekordbox.py --to-serato -n     # report what it would do, write nothing
python3 serato2rekordbox.py --to-serato        # asks before touching your audio files
```

It always dry-runs first and prints the summary, then asks for confirmation, because this
direction rewrites the audio files (see [rekordbox → Serato](#rekordbox--serato)). `-n`
stops after the summary; `-a` takes every playlist without prompting.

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

## Sharing a tracklist

Tick one or more crates and click **Export Text…** (⇧⌘E) to save them as plain-text
tracklists for another DJ, a client or a venue — people who don't have Serato or rekordbox.
One crate asks for a file name; several ask for a folder and get one `.txt` each. It works
in either direction (from the Serato library, or from the rekordbox XML), and never changes
your library.

```
GIGS / PROMISE
==============
3 tracks · ~16m

1. Daft Punk - One More Time  [123 BPM · Bm · 5:20]
2. deadmau5 - Strobe  [10:37]
3. Someone - No Length
```

BPM, key and length are included by default; turn that off in Settings (⌘,) for a bare
`Artist - Title` list. The `~` on the total means some tracks had no length, so it is
approximate. A track whose file can't be read is still listed, by file name.

From the command line:

```sh
python3 serato2rekordbox.py --export-txt ~/Desktop/tracklists          # a folder, one file per crate
python3 serato2rekordbox.py --export-txt set.txt --combined --all       # every crate in one file
python3 serato2rekordbox.py --rekordbox -o rekordbox.xml --export-txt -  # from the XML, to stdout
python3 serato2rekordbox.py --export-txt lists --simple                 # no BPM / key / length
```

Re-exporting a crate overwrites its earlier `.txt`.

## What gets converted

| Serato | rekordbox |
|---|---|
| Crates and their `%%` folder nesting | Playlist folders and playlists |
| Hot cues (position, colour, name) | `POSITION_MARK` — one hot cue plus one memory cue each |
| Saved loops | `POSITION_MARK` `Type="4"` with an `End` |
| Beatgrid markers | `TEMPO` (`AverageBpm` from the first marker) |
| ID3 title / artist / album / genre / key | Track fields |

Both directions read and write the same table. Colour is passed through as raw RGB rather
than mapped between palettes, since both apps store it that way.

### Serato → rekordbox

Tracks are referenced in place by absolute path — nothing is copied or modified. This
direction is read-only against your library; only the XML is written.

### rekordbox → Serato

This one **writes into your audio files**, because that is where Serato keeps cues and
beatgrids. Before anything is written it runs a pre-flight — the same conversion with the
writes turned off — and shows you the counts to confirm. Then, per file:

- a `.bak` copy is made beside the original first (never overwritten, so a second run
  can't clobber the pristine copy);
- only the `Serato Markers2`, `Serato BeatGrid`, `Serato Autotags`, `TBPM` and `TKEY` tags
  are replaced. Every other tag — artwork, comments, an existing `Serato Overview` — is
  carried through untouched;
- one `.crate` file per playlist goes into `_Serato_/Subcrates`, backing up any crate of
  the same name.

Serato's `database V2` is deliberately left alone: Serato rebuilds it by scanning the
tracks the crates point at, and a bad write there would damage the whole library rather
than just the import.

## Limitations

- Reads and writes MP3, WAV and AIFF cue/beatgrid data. M4A/MP4 files land in the
  collection without duration or BPM; rekordbox fills those in when it analyses them.
  Going the other way they are counted as skipped, since there is no ID3 tag to write.
- Tracks listed in a crate but missing from disk are skipped and counted in the summary.
- Serato gives saved loops their own eight slots; rekordbox shares one set of eight with
  hot cues. Converting to Serato moves loops into free slots where it can, and reports
  anything it had to drop rather than losing it quietly.
- Beatgrids store whole beat counts between markers, so a grid whose markers are not a
  whole number of beats apart is rounded on the way into Serato.
- Serato's flips and track colours are not converted.
- Verified against Serato DJ Pro 3.x crates/tags and rekordbox 6 XML exports. Both formats
  are community-documented rather than official, so a much newer version of either app may
  write something these parsers haven't seen.

## Tests

```sh
python3 test_serato2rekordbox.py
```

Checks the binary parsers against known-good values read by hand out of the raw bytes, so a
byte-offset regression fails loudly. Some checks run against the real library in
`~/Music/_Serato_`.

## How the app is put together

The UI is SwiftUI in [Sources/Cratebridge](Sources/Cratebridge); the conversion is the
unchanged Python, bundled by PyInstaller and run as a subprocess. They talk over
[bridge.py](bridge.py), which prints one JSON object per line:

```sh
python3 bridge.py list ~/Music/_Serato_
python3 bridge.py convert ~/Music/_Serato_ out.xml 0,2,5

python3 bridge.py rblist rekordbox.xml
python3 bridge.py rbpreflight rekordbox.xml ~/Music/_Serato_ 0,2,5   # writes nothing
python3 bridge.py rbconvert rekordbox.xml ~/Music/_Serato_ 0,2,5
```

`convert` streams `{"progress": {...}}` lines while it reads, then a final result. Failures
are `{"ok": false, "error": ..., "detail": ...}` — `error` is a sentence for the user,
`detail` is the raw exception, which the app keeps behind **Copy Details** in the alert
rather than showing a traceback.

Nothing in [serato2rekordbox.py](serato2rekordbox.py) changed for the app; the parsers,
merge and CLI are exactly as the tests cover them.

### Building it

```sh
./build.sh
```

That's the whole thing — it installs what's missing on the first run. If there's no
python.org Python it shows you the installer link it found and asks before downloading it
(the install itself needs your password); then it creates `.venv` and puts PyInstaller in
it. Delete `.venv` if you ever want it rebuilt from scratch.

Swift comes from the **Command Line Tools** — full Xcode is not required, including for the
universal2 build: `build.sh` compiles the app once per triple and `lipo`s the two together,
which the CLT can do on its own. `Package.swift` opens directly in Xcode as a project if
you'd rather work there.

The app icon is built from `finallogo.png` (1024×1024) in the repo root, via `sips` and
`iconutil`. That file is gitignored, so a fresh clone builds without an icon until you drop
your own artwork in.

PyInstaller needs the **python.org universal2** Python (3.12 or 3.13) rather than whatever
`python3` you have — it can't bundle Apple's `/usr/bin/python3`, and Homebrew's is arm64-only.
That universal2 base is what gives the bundled converter its Intel slice, so `build.sh` stops
with an error rather than quietly shipping an arm64-only helper if the `.venv` isn't one.

That produces `Cratebridge.app` (~21 MB) and `Cratebridge.dmg`, ad-hoc signed (required for
the app to launch at all on Apple Silicon) with a drag-to-Applications shortcut. Both the app
and the converter are universal2, so the same DMG runs on Apple Silicon and Intel Macs
(macOS 13 or later). Attach it to a GitHub Release.

If a built app won't start, run the binary directly — a double-clicked app swallows output:

```sh
./Cratebridge.app/Contents/MacOS/Cratebridge
```

And the bundled converter can be run on its own, which is the fastest way to tell a UI bug
from a conversion bug:

```sh
./Cratebridge.app/Contents/Resources/s2r/s2r list ~/Music/_Serato_
```
