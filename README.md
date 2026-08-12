# serato2rekordbox

Converts a Serato library into a rekordbox-importable XML — crates become playlists, and
hot cues, beatgrids and tags come along.

Python 3 stdlib only. No install, no dependencies.

## Usage

```sh
python3 serato2rekordbox.py -o rekordbox.xml
```

It reads `~/Music/_Serato_` by default; pass a different path as the first argument.
With `-o -` (the default) the XML goes to stdout.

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
