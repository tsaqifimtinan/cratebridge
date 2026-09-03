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


def _write(tracks, playlists):
    """Serialize and reparse, the round trip every merge test needs."""
    buf = io.BytesIO()
    s2r.build_xml(tracks, playlists).write(buf, encoding="UTF-8", xml_declaration=True)
    buf.seek(0)
    return buf


def _fake(location, **over):
    """A read_track dict without touching disk."""
    t = {"location": location, "name": Path(location).stem, "artist": "", "album": "",
         "genre": "", "key": "", "kind": "MP3 File", "size": 1, "duration": 0.0,
         "samplerate": 0, "bitrate": 0, "grid": [], "cues": []}
    t.update(over)
    return t


def test_xml_is_valid():
    tracks, playlists = s2r.merge({}, {}, [s2r.read_track(TRACK)],
                                  [(["GIGS", "PROMISE"], [str(TRACK)])])
    root = ET.fromstring(_write(tracks, playlists).getvalue())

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


def test_location_round_trip():
    for p in ("/Users/dj/Music/a b & c.mp3", "/Users/dj/Música/naïve #1.aiff"):
        assert s2r._path_of(s2r._location(p)) == p, p
    # rekordbox writes the host-less form; we still have to read it back.
    assert s2r._path_of("file:///Users/dj/x.mp3") == "/Users/dj/x.mp3"
    print("  location: percent-encoding round-trips both spellings")


def test_merge_leaves_other_runs_alone():
    """Run 1 converts crate A, run 2 converts crate B: A must survive intact."""
    first, plists = s2r.merge({}, {}, [_fake("/m/a.mp3")], [(["A"], ["/m/a.mp3"])])
    xml = _write(first, plists)

    tracks, playlists = s2r.parse_xml(xml)
    assert list(tracks) == ["/m/a.mp3"] and list(playlists) == [("A",)], (tracks, playlists)

    s2r.merge(tracks, playlists, [_fake("/m/b.mp3")], [(["B"], ["/m/b.mp3"])])
    root = ET.fromstring(_write(tracks, playlists).getvalue())

    locs = [e.get("Location") for e in root.findall("COLLECTION/TRACK")]
    assert len(locs) == len(set(locs)) == 2, locs
    names = {n.get("Name"): n for n in root.findall("PLAYLISTS/NODE/NODE")}
    assert set(names) == {"A", "B"}, list(names)
    # A's key still resolves after B's tracks were numbered into the collection.
    ids = {e.get("TrackID"): e.get("Location") for e in root.findall("COLLECTION/TRACK")}
    for name, node in names.items():
        keys = [e.get("Key") for e in node.findall("TRACK")]
        assert len(keys) == 1 and ids[keys[0]].endswith(f"{name.lower()}.mp3"), (name, keys)
    print("  merge: previous crate and its playlist preserved")


def test_merge_updates_in_place():
    tracks, playlists = s2r.merge({}, {}, [_fake("/m/a.mp3", artist="Old")],
                                  [(["A"], ["/m/a.mp3"])])
    # Pretend rekordbox added its own field, as it does once you import.
    tracks["/m/a.mp3"].set("DateAdded", "2026-01-01")
    tracks, playlists = s2r.parse_xml(_write(tracks, playlists))

    s2r.merge(tracks, playlists, [_fake("/m/a.mp3", artist="New", cues=[(0, 96, (1, 2, 3), "in")])],
              [(["A"], ["/m/a.mp3"])])
    root = ET.fromstring(_write(tracks, playlists).getvalue())

    found = root.findall("COLLECTION/TRACK")
    assert len(found) == 1, "same location must not duplicate"
    assert found[0].get("Artist") == "New", found[0].attrib
    assert found[0].get("DateAdded") == "2026-01-01", "unmodelled rekordbox field dropped"
    assert len(found[0].findall("POSITION_MARK")) == 2, "cues not refreshed"
    assert root.find("PLAYLISTS/NODE/NODE").get("Entries") == "1", "playlist duplicated entries"
    print("  merge: track updated in place, foreign attributes kept")


def test_convert_merges_file(tmp="/tmp/s2r_merge_test.xml"):
    """The file-I/O half: second run merges and leaves a .bak of the first."""
    for p in (tmp, tmp + ".bak"):
        Path(p).unlink(missing_ok=True)

    first = s2r.convert([(["GIGS", "PROMISE"], [str(TRACK)])], tmp)
    assert first["merged"] is False and first["total_tracks"] == 1, first

    second = s2r.convert([(["techno"], ["/nope/gone.mp3"])], tmp)
    assert second["merged"] is True and second["missing"] == 1, second
    assert second["total_tracks"] == 1, "run 2 read no tracks but must keep run 1's"
    assert second["total_playlists"] == 2, second

    root = ET.parse(tmp).getroot()
    assert [n.get("Name") for n in root.findall("PLAYLISTS/NODE/NODE")] == ["GIGS", "techno"]
    assert ET.parse(tmp + ".bak").getroot().find("COLLECTION").get("Entries") == "1"
    print(f"  convert: merged into an existing file, backup at {tmp}.bak")


def test_convert_counts():
    """convert() takes an already-filtered crate list — that's the seam the GUI uses."""
    crates = [(["GIGS", "PROMISE"], [str(TRACK), "/nope/gone.mp3"])]
    seen = []
    counts = s2r.convert(crates, io.BytesIO(), progress=lambda d, n: seen.append((d, n)))
    assert counts["tracks"] == 1 and counts["missing"] == 1, counts
    assert counts["playlists"] == 1 and counts["unreadable"] == 0, counts
    assert seen == [(0, 2), (1, 2)], seen
    print(f"  convert: {counts['tracks']} track, {counts['missing']} missing, progress ok")


def test_settings(tmp="/tmp/s2r_settings_test.json"):
    """Default vs custom folders, and a config file that can't stop a conversion."""
    original, s2r.CONFIG = s2r.CONFIG, Path(tmp)
    try:
        s2r.CONFIG.unlink(missing_ok=True)
        s = s2r.load_settings()
        assert s["mode"] == "default", s
        assert s2r.paths(s) == (s2r.DEFAULT_SERATO, s2r.DEFAULT_OUTPUT), s2r.paths(s)

        custom = {"mode": "custom", "serato": "/vol/dj/_Serato_", "output": "/vol/dj/rb.xml"}
        s2r.save_settings(custom)
        assert s2r.load_settings() == custom, s2r.load_settings()
        assert s2r.paths(custom) == (Path("/vol/dj/_Serato_"), Path("/vol/dj/rb.xml"))

        # default mode ignores the stored paths but must not forget them
        stored = dict(custom, mode="default")
        s2r.save_settings(stored)
        assert s2r.paths(s2r.load_settings()) == (s2r.DEFAULT_SERATO, s2r.DEFAULT_OUTPUT)
        assert s2r.load_settings()["serato"] == "/vol/dj/_Serato_"

        s2r.CONFIG.write_text("{not json at all")
        assert s2r.load_settings()["mode"] == "default", "garbage config must fall back"
        print("  settings: default/custom round-trip, corrupt file falls back")
    finally:
        s2r.CONFIG = original
        Path(tmp).unlink(missing_ok=True)


def test_bridge():
    """The app talks to the converter only through bridge.py's NDJSON — a broken
    line format or a swallowed error surfaces here, not in a Swift stack trace."""
    import json
    import subprocess
    import tempfile

    def run(*args):
        p = subprocess.run(["python3", "bridge.py", *args], capture_output=True, text=True)
        lines = [json.loads(ln) for ln in p.stdout.splitlines() if ln.startswith("{")]
        return p.returncode, lines

    code, lines = run("list", str(SERATO))
    assert code == 0 and lines[-1]["ok"], "list must succeed against the real library"
    crates = lines[-1]["crates"]
    assert crates and all({"parts", "tracks"} <= c.keys() for c in crates)

    # A readable sentence, and the raw exception kept apart from it.
    code, lines = run("list", "/nope/not/here")
    assert code == 1 and lines[-1]["ok"] is False
    assert "Traceback" not in lines[-1]["error"], "users must never see a traceback"
    assert lines[-1]["detail"], "the raw exception still has to be available"

    with tempfile.TemporaryDirectory() as d:
        out = f"{d}/out.xml"
        code, lines = run("convert", str(SERATO), out, "0")
        assert code == 0 and lines[-1]["ok"], lines[-1]
        assert any("progress" in ln for ln in lines), "progress must stream, not just totals"
        assert lines[-1]["counts"]["playlists"] == 1
        assert Path(out).exists()

    code, lines = run("convert", str(SERATO), "/tmp/x.xml", "99999")
    assert code == 1 and "Reload" in lines[-1]["error"], "stale index needs a recoverable message"

    print(f"  bridge: {len(crates)} crates listed, progress streamed, errors readable")


def _all_crates():
    for f in sorted((SERATO / "Subcrates").glob("*.crate")):
        yield f.stem.split("%%"), s2r.crate_tracks(f)


if __name__ == "__main__":
    for fn in (test_crate_parsing, test_crate_names, test_parse_selection,
               test_known_track, test_wav_path, test_xml_is_valid,
               test_location_round_trip, test_merge_leaves_other_runs_alone,
               test_merge_updates_in_place, test_convert_merges_file,
               test_convert_counts, test_settings, test_bridge):
        print(fn.__name__)
        fn()
    print("ok")
