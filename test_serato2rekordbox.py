#!/usr/bin/env python3
"""Self-check against the real Serato library. Ground truth was read by hand
out of the raw bytes, so a byte-offset regression fails loudly here.

    python3 test_serato2rekordbox.py
"""

import io
import xml.etree.ElementTree as ET
from pathlib import Path

import serato2rekordbox as s2r

SERATO = Path.home() / "Music/_Serato_"
TRACK = Path.home() / "Music/Hit the Quan (Original Version).mp3"


def test_crate_parsing():
    paths = s2r.crate_tracks(SERATO / "Subcrates" / "GIGS%%PROMISE.crate")
    assert paths, "crate parsed to zero tracks"
    assert all(p.startswith("/") for p in paths), "paths must be absolute"
    print(f"  crate: {len(paths)} tracks")


def test_crate_names():
    """Serato escapes filename-illegal characters as U+241B U+241B + hex."""
    assert s2r.crate_name("GIGS%%wedding 23␛␛2f5␛␛2f2026%%kirab") == \
        ["GIGS", "wedding 23/5/2026", "kirab"]
    assert s2r.crate_name("house gacor") == ["house gacor"]
    names = [s2r.crate_name(f.stem) for f in (SERATO / "Subcrates").glob("*.crate")]
    assert not any("␛" in part for n in names for part in n), "unescaped name leaked"
    print(f"  names: {len(names)} crates, max depth {max(len(n) for n in names)}")


def test_parse_selection():
    assert s2r.parse_selection("1,3,7-9", 89) == [0, 2, 6, 7, 8]
    assert s2r.parse_selection("", 5) == s2r.parse_selection("all", 5) == [0, 1, 2, 3, 4]
    assert s2r.parse_selection(" 2 , 1 ", 5) == [0, 1], "whitespace, dedupe, sorted"
    assert s2r.parse_selection("3-3", 5) == [2]
    for bad in ("0", "90", "abc", "5-2", "1,", "-3"):
        try:
            s2r.parse_selection(bad, 89)
        except ValueError:
            continue
        assert False, f"accepted bad selection {bad!r}"
    print("  selection: ranges, dedupe and bounds ok")


def test_known_track():
    """Verified by hand off the raw bytes: BPM 80.0, cues at 96/12096/48096 ms
    coloured from Serato's default palette (#cc0000, #cc8800, #0000cc)."""
    t = s2r.read_track(TRACK)
    assert t is not None

    assert len(t["grid"]) == 1, t["grid"]
    pos, bpm = t["grid"][0]
    assert abs(bpm - 80.0) < 0.01, bpm
    assert abs(pos - 0.0961) < 0.001, pos

    assert [(i, ms) for i, ms, _, _ in t["cues"]] == [(0, 96), (1, 12096), (2, 48096)], t["cues"]
    assert [rgb for _, _, rgb, _ in t["cues"]] == [
        (0xCC, 0x00, 0x00), (0xCC, 0x88, 0x00), (0x00, 0x00, 0xCC)], t["cues"]

    # Cue 0 sits on the first beatgrid marker. Two independently decoded GEOB
    # tags agreeing to the millisecond means both layouts are aligned right.
    assert abs(t["cues"][0][1] / 1000.0 - pos) < 0.001, (t["cues"][0], pos)
    # 12096 -> 48096 ms is 36.0 s, exactly 48 beats at 80 bpm.
    assert abs((48096 - 12096) / 1000.0 - 48 * 60 / bpm) < 0.001

    assert 180 < t["duration"] < 182, t["duration"]
    assert t["samplerate"] == 44100, t["samplerate"]
    print(f"  track: {bpm} bpm, {len(t['cues'])} cues, {t['duration']:.1f}s")


def test_wav_path():
    """WAV keeps Serato tags in an embedded RIFF `id3 ` chunk, not a leading ID3 header."""
    wavs = [p for _, paths in _all_crates() for p in paths
            if p.lower().endswith(".wav") and Path(p).exists()]
    for p in wavs:
        t = s2r.read_track(p)
        if t and t["cues"] and t["grid"]:
            assert t["duration"] > 0 and t["samplerate"] > 0, t
            print(f"  wav: {len(t['cues'])} cues, {t['grid'][0][1]:.1f} bpm, "
                  f"{t['duration']:.1f}s — {Path(p).name}")
            return
    assert False, "no readable .wav with cues found"


def test_xml_is_valid():
    tracks = [s2r.read_track(TRACK)]
    crates = [(["GIGS", "PROMISE"], [str(TRACK)])]
    buf = io.BytesIO()
    s2r.build_xml(tracks, crates).write(buf, encoding="UTF-8", xml_declaration=True)
    root = ET.fromstring(buf.getvalue())

    track = root.find("COLLECTION/TRACK")
    assert track.get("Location").startswith("file://localhost/"), track.get("Location")
    assert " " not in track.get("Location"), "unencoded space in Location"
    assert track.get("AverageBpm") == "80.00", track.get("AverageBpm")

    marks = track.findall("POSITION_MARK")
    assert len(marks) == 6, "each cue should emit a hot cue and a memory cue"
    assert marks[2].get("Start") == "12.096", marks[2].get("Start")  # ms -> seconds
    assert marks[3].get("Num") == "-1"

    node = root.find("PLAYLISTS/NODE/NODE/NODE")
    assert node.get("Name") == "PROMISE" and node.get("Type") == "1"
    # Without KeyType, rekordbox renders the playlist as empty rather than erroring.
    assert node.get("KeyType") == "0", node.attrib
    keys = {e.get("Key") for e in node.findall("TRACK")}
    ids = {e.get("TrackID") for e in root.findall("COLLECTION/TRACK")}
    assert keys <= ids, "playlist references a TrackID not in the collection"
    print(f"  xml: {len(marks)} position marks, playlist nesting ok")


def _all_crates():
    for f in sorted((SERATO / "Subcrates").glob("*.crate")):
        yield f.stem.split("%%"), s2r.crate_tracks(f)


if __name__ == "__main__":
    for fn in (test_crate_parsing, test_crate_names, test_parse_selection,
               test_known_track, test_wav_path, test_xml_is_valid):
        print(fn.__name__)
        fn()
    print("ok")
