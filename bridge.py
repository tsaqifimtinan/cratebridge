#!/usr/bin/env python3
"""NDJSON bridge between Cratebridge.app (Swift) and serato2rekordbox.

One JSON object per line on stdout, flushed as it goes so the UI can show progress:

    bridge.py list <serato_dir>
        {"ok": true, "crates": [{"parts": [...], "tracks": 42}, ...]}

    bridge.py convert <serato_dir> <out_xml> <0,3,7>
        {"progress": {"done": 17, "total": 420}}   (repeatedly)
        {"ok": true, "counts": {...}}

The same two calls in the other direction, rekordbox XML in and Serato out:

    bridge.py rblist <xml>
        {"ok": true, "crates": [{"parts": [...], "tracks": 42}, ...]}

    bridge.py rbpreflight <xml> <serato_dir> <0,3,7>
    bridge.py rbconvert   <xml> <serato_dir> <0,3,7>
        {"ok": true, "counts": {...}}

A readable tracklist (.txt) of the picked crates, from either library — nothing in
the library is touched:

    bridge.py export <serato|rekordbox> <source> <dest> <0,3,7> <files|single> <full|simple>
        {"progress": ...}   (repeatedly)
        {"ok": true, "exported": {"playlists": 3, "tracks": 112, "missing": 0, "files": [...]}}

`dest` is a folder for `files` (one .txt per crate) and the file itself for `single`.
`simple` leaves out BPM, key and length.

`rbconvert` rewrites the user's audio files, so the app runs `rbpreflight` first —
same code path, nothing written — and shows those counts for confirmation.

Failures are {"ok": false, "error": <for the user>, "detail": <for the log>} and
exit 1. `error` is always a sentence someone can act on; `detail` is the raw
exception, which the app keeps behind a disclosure triangle.

Crate indices are positions in the `list` output — list_crates() sorts, so the
two calls agree without round-tripping Serato's escaped crate names.
"""

import json
import sys

import serato2rekordbox as s2r


def emit(obj):
    print(json.dumps(obj), flush=True)


def fail(error, exc=None):
    emit({"ok": False, "error": error, "detail": repr(exc) if exc else None})
    sys.exit(1)


def crates_at(serato_dir):
    try:
        return s2r.list_crates(serato_dir)
    except FileNotFoundError as e:
        fail(f"No Serato library found at {serato_dir}. Pick the folder named "
             f"“_Serato_”, or the music folder that contains it.", e)
    except PermissionError as e:
        fail(f"No permission to read {serato_dir}.", e)
    except OSError as e:
        fail(f"Couldn’t read {serato_dir}.", e)


def do_list(serato_dir):
    crates = crates_at(serato_dir)
    emit({"ok": True, "crates": [{"parts": c.parts, "tracks": len(c.paths)}
                                 for c in crates]})


def rekordbox_crates_at(xml_path):
    try:
        return s2r.list_rekordbox_crates(xml_path)
    except FileNotFoundError as e:
        fail(f"No rekordbox XML found at {xml_path}. In rekordbox, use "
             f"File ▸ Export Collection in xml format, then pick that file.", e)
    except ValueError as e:
        fail(str(e), e)
    except PermissionError as e:
        fail(f"No permission to read {xml_path}.", e)
    except OSError as e:
        fail(f"Couldn’t read {xml_path}.", e)


def picked_from(crates, selection):
    try:
        picked = [crates[int(i)] for i in selection.split(",") if i != ""]
    except (ValueError, IndexError) as e:
        # Only reachable if the crate list changed under the app between calls.
        fail("That selection no longer matches the crates on disk. "
             "Reload the crate list and try again.", e)
    if not picked:
        fail("No crates selected.")
    return picked


def do_rekordbox_list(xml_path):
    crates = rekordbox_crates_at(xml_path)
    emit({"ok": True, "crates": [{"parts": c.parts, "tracks": len(c.paths)}
                                 for c in crates]})


def do_rekordbox_convert(xml_path, serato_dir, selection, dry_run):
    """Tag the audio files and write the crates — or, dry, report what that would do."""
    picked = picked_from(rekordbox_crates_at(xml_path), selection)
    try:
        counts = s2r.rekordbox_convert(
            xml_path, serato_dir, picked, dry_run=dry_run,
            progress=lambda d, n: emit({"progress": {"done": d, "total": n}}))
    except PermissionError as e:
        fail(f"No permission to write to {serato_dir} or to the audio files it "
             f"points at.", e)
    except OSError as e:
        fail(f"Couldn’t write to {serato_dir}.", e)
    except Exception as e:  # noqa: BLE001 — a parser crash must not reach the user raw
        fail("The conversion failed unexpectedly. Any file already written has a "
             "“.bak” copy beside it.", e)
    emit({"ok": True, "counts": counts})


def do_export_text(kind, source, dest, selection, combined, detailed):
    """Write the picked crates as plain-text tracklists. Read-only against the library."""
    if kind == "rekordbox":
        picked = picked_from(rekordbox_crates_at(source), selection)
        load = s2r.rekordbox_loader(source)  # parses the XML again; cheap next to the track reads
    else:
        picked = picked_from(crates_at(source), selection)
        load = s2r.serato_loader()
    try:
        counts = s2r.export_text(
            picked, dest, load, detailed=detailed, combined=combined,
            progress=lambda d, n: emit({"progress": {"done": d, "total": n}}))
    except PermissionError as e:
        fail(f"Couldn’t write to {dest}. Check the folder’s permissions, or choose "
             f"a different one.", e)
    except OSError as e:
        fail(f"Couldn’t write to {dest}.", e)
    except Exception as e:  # noqa: BLE001 — a parser crash must not reach the user raw
        fail("The export failed unexpectedly. Your library was not changed.", e)
    emit({"ok": True, "exported": counts})


def do_convert(serato_dir, out, selection):
    picked = picked_from(crates_at(serato_dir), selection)
    try:
        counts = s2r.convert(picked, out,
                             progress=lambda d, n: emit({"progress": {"done": d, "total": n}}))
    except ValueError as e:
        # load_or_empty() raises this with an already-readable message.
        fail(str(e), e)
    except PermissionError as e:
        fail(f"Couldn’t write to {out}. Check the folder’s permissions, or pick "
             f"a different one in Settings.", e)
    except OSError as e:
        fail(f"Couldn’t write to {out}.", e)
    except Exception as e:  # noqa: BLE001 — a parser crash must not reach the user raw
        fail("The conversion failed unexpectedly. Your files were not changed.", e)
    emit({"ok": True, "counts": counts})


def main():
    match sys.argv[1:]:
        case ["list", serato_dir]:
            do_list(serato_dir)
        case ["convert", serato_dir, out, selection]:
            do_convert(serato_dir, out, selection)
        case ["rblist", xml_path]:
            do_rekordbox_list(xml_path)
        case ["rbpreflight", xml_path, serato_dir, selection]:
            do_rekordbox_convert(xml_path, serato_dir, selection, dry_run=True)
        case ["rbconvert", xml_path, serato_dir, selection]:
            do_rekordbox_convert(xml_path, serato_dir, selection, dry_run=False)
        case ["export", ("serato" | "rekordbox") as kind, source, dest, selection,
              ("files" | "single") as layout, ("full" | "simple") as detail]:
            do_export_text(kind, source, dest, selection,
                           combined=layout == "single", detailed=detail == "full")
        case ["version"]:
            emit({"ok": True, "version": s2r.VERSION})
        case _:
            fail(f"usage: {sys.argv[0]} list <serato_dir> | "
                 f"convert <serato_dir> <out_xml> <indices> | rblist <xml> | "
                 f"rbpreflight <xml> <serato_dir> <indices> | "
                 f"rbconvert <xml> <serato_dir> <indices> | "
                 f"export <serato|rekordbox> <source> <dest> <indices> "
                 f"<files|single> <full|simple> | version")


if __name__ == "__main__":
    main()
