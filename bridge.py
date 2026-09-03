#!/usr/bin/env python3
"""NDJSON bridge between Cratebridge.app (Swift) and serato2rekordbox.

One JSON object per line on stdout, flushed as it goes so the UI can show progress:

    bridge.py list <serato_dir>
        {"ok": true, "crates": [{"parts": [...], "tracks": 42}, ...]}

    bridge.py convert <serato_dir> <out_xml> <0,3,7>
        {"progress": {"done": 17, "total": 420}}   (repeatedly)
        {"ok": true, "counts": {...}}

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
    emit({"ok": True, "crates": [{"parts": parts, "tracks": len(paths)}
                                 for parts, paths in crates]})


def do_convert(serato_dir, out, selection):
    crates = crates_at(serato_dir)
    try:
        picked = [crates[int(i)] for i in selection.split(",") if i != ""]
    except (ValueError, IndexError) as e:
        # Only reachable if the crate list changed under the app between calls.
        fail("That selection no longer matches the crates on disk. "
             "Reload the crate list and try again.", e)
    if not picked:
        fail("No crates selected.")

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
        case ["version"]:
            emit({"ok": True, "version": s2r.VERSION})
        case _:
            fail(f"usage: {sys.argv[0]} list <serato_dir> | "
                 f"convert <serato_dir> <out_xml> <indices> | version")


if __name__ == "__main__":
    main()
