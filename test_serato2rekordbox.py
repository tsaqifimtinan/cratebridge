#!/usr/bin/env python3
"""Self-check against the real Serato library. Ground truth was read by hand
out of the raw bytes, so a byte-offset regression fails loudly here.

    python3 test_serato2rekordbox.py
"""

import functools
import io
import struct
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import serato2rekordbox as s2r

SERATO = Path.home() / "Music/_Serato_"
TRACK = Path.home() / "Music/Hit the Quan (Original Version).mp3"


def needs_library(fn):
    """Skip a test that reads the author's real Serato library.

    The byte-offset ground truth below can only be checked against those actual
    files, but everything else has to stay runnable on a fresh checkout —
    otherwise a refactor is unverifiable anywhere but one machine.
    """
    @functools.wraps(fn)
    def wrapped():
        if not SERATO.is_dir() or not TRACK.exists():
            print("  skipped — no local Serato library")
            return
        fn()
    return wrapped


@needs_library
def test_crate_parsing():
    crate = next(iter(sorted((SERATO / "Subcrates").glob("*.crate"))), None)
    paths = s2r.crate_tracks(crate)
    assert paths, "crate parsed to zero tracks"
    assert all(p.startswith("/") for p in paths), "paths must be absolute"
    print(f"  crate: {len(paths)} tracks")


def test_crate_names():
    """Serato escapes filename-illegal characters as U+241B U+241B + hex."""
    assert s2r.crate_name("GIGS%%wedding 23␛␛2f5␛␛2f2026%%kirab") == \
        ["GIGS", "wedding 23/5/2026", "kirab"]
    assert s2r.crate_name("house gacor") == ["house gacor"]
    if not SERATO.is_dir():
        print("  names: escape rules ok (library scan skipped)")
        return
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


@needs_library
def test_known_track():
    """Verified by hand off the raw bytes: BPM 80.0, cues at 96/12096/48096 ms
    coloured from Serato's default palette (#cc0000, #cc8800, #0000cc)."""
    t = s2r.read_track(TRACK)
    assert t is not None

    assert len(t.grid) == 1, t.grid
    pos, bpm = t.grid[0]
    assert abs(bpm - 80.0) < 0.01, bpm
    assert abs(pos - 0.0961) < 0.001, pos

    assert [(c.index, c.position_ms) for c in t.cues] == [(0, 96), (1, 12096), (2, 48096)], t.cues
    assert [c.color for c in t.cues] == [
        (0xCC, 0x00, 0x00), (0xCC, 0x88, 0x00), (0x00, 0x00, 0xCC)], t.cues

    # Cue 0 sits on the first beatgrid marker. Two independently decoded GEOB
    # tags agreeing to the millisecond means both layouts are aligned right.
    assert abs(t.cues[0].position_ms / 1000.0 - pos) < 0.001, (t.cues[0], pos)
    # 12096 -> 48096 ms is 36.0 s, exactly 48 beats at 80 bpm.
    assert abs((48096 - 12096) / 1000.0 - 48 * 60 / bpm) < 0.001

    assert 180 < t.duration < 182, t.duration
    assert t.samplerate == 44100, t.samplerate
    print(f"  track: {bpm} bpm, {len(t.cues)} cues, {t.duration:.1f}s")


@needs_library
def test_wav_path():
    """WAV keeps Serato tags in an embedded RIFF `id3 ` chunk, not a leading ID3 header."""
    wavs = [p for _, paths in _all_crates() for p in paths
            if p.lower().endswith(".wav") and Path(p).exists()]
    for p in wavs:
        t = s2r.read_track(p)
        if t and t.cues and t.grid:
            assert t.duration > 0 and t.samplerate > 0, t
            print(f"  wav: {len(t.cues)} cues, {t.grid[0][1]:.1f} bpm, "
                  f"{t.duration:.1f}s — {Path(p).name}")
            return
    assert False, "no readable .wav with cues found"


def _write(tracks, playlists):
    """Serialize and reparse, the round trip every merge test needs."""
    buf = io.BytesIO()
    s2r.build_xml(tracks, playlists).write(buf, encoding="UTF-8", xml_declaration=True)
    buf.seek(0)
    return buf


def _fake(location, **over):
    """A Track without touching disk."""
    return s2r.Track(location=location, name=Path(location).stem, size=1, **over)


def _extended(rate):
    """A sample rate as IEEE 754 80-bit extended, the way AIFF's COMM chunk stores it."""
    exp = 16414
    return struct.pack(">H", exp) + struct.pack(">Q", int(rate * 2 ** (16446 - exp)))


def _fake_audio(kind, frames=(("TIT2", b"\x03demo\0"),)):
    """A minimal but real mp3/wav/aiff carrying an ID3 tag, built in memory.

    The tag writer's riskiest branches are the two embedded-chunk containers, and
    the library this was developed against has no AIFF in it at all.
    """
    tag = s2r.build_id3(list(frames))
    if kind == "mp3":
        # Silent 44.1kHz/128kbps Layer III frames of 417 bytes. More than one,
        # because mp3_info() only trusts a sync whose next frame also parses.
        return tag + (b"\xff\xfb\x90\x00" + b"\0" * 413) * 8
    if kind == "wav":
        fmt = struct.pack("<HHIIHH", 1, 2, 44100, 176400, 4, 16)
        body = (b"WAVE"
                + b"fmt " + struct.pack("<I", len(fmt)) + fmt
                + b"id3 " + struct.pack("<I", len(tag)) + tag + (b"\0" if len(tag) & 1 else b"")
                + b"data" + struct.pack("<I", 176400) + b"\0" * 176400)
        return b"RIFF" + struct.pack("<I", len(body)) + body
    comm = struct.pack(">hIh", 2, 44100, 16) + _extended(44100)
    body = (b"AIFF"
            + b"COMM" + struct.pack(">I", len(comm)) + comm
            + b"ID3 " + struct.pack(">I", len(tag)) + tag + (b"\0" if len(tag) & 1 else b"")
            + b"SSND" + struct.pack(">I", 176408) + b"\0" * 176408)
    return b"FORM" + struct.pack(">I", len(body)) + body


def test_tag_write_round_trip():
    """Write cues/grid into each container, read them back, keep foreign frames.

    Guards the splice: a wrong chunk or outer size leaves the file unplayable, so
    duration and sample rate are re-read from the rewritten bytes, not just the tags.
    """
    cues = [s2r.Cue(0, 500, (204, 0, 0), "one"),
            s2r.Cue(2, 30500, (0, 0, 204), "two"),
            s2r.Cue(5, 60000, (39, 170, 225), "lp", loop_end_ms=61000)]
    grid = [(0.5, 128.0), (30.5, 128.0)]
    keep = [("TIT2", b"\x03demo\0"),
            ("GEOB", s2r.geob("Serato Overview", b"\x01\x02\x03"))]

    with tempfile.TemporaryDirectory() as d:
        for kind in ("mp3", "wav", "aiff"):
            p = Path(d) / f"x.{kind}"
            p.write_bytes(_fake_audio(kind, keep))
            assert s2r.write_tags(p, _fake(str(p), key="Am", grid=grid, cues=cues))

            t = s2r.read_track(p)
            assert [(c.index, c.position_ms, c.color, c.name, c.loop_end_ms) for c in t.cues] == \
                [(0, 500, (204, 0, 0), "one", None), (2, 30500, (0, 0, 204), "two", None),
                 (5, 60000, (39, 170, 225), "lp", 61000)], (kind, t.cues)
            assert len(t.grid) == 2 and abs(t.grid[0][1] - 128.0) < 0.01, (kind, t.grid)
            assert t.key == "Am", (kind, t.key)
            assert t.samplerate == 44100, (kind, t.samplerate)
            assert t.duration > 0, (kind, t.duration)

            tags = s2r.geobs(s2r.id3_frames(p.read_bytes(), s2r.find_id3(p.read_bytes())))
            assert tags["Serato Overview"] == b"\x01\x02\x03", f"{kind} clobbered a foreign GEOB"
            assert (p.parent / (p.name + ".bak")).exists(), kind

            # Writing twice must be idempotent and must not stack duplicate frames.
            s2r.write_tags(p, _fake(str(p), key="Am", grid=grid, cues=cues))
            again = s2r.read_track(p)
            assert len(again.cues) == 3 and len(again.grid) == 2, (kind, again.cues)
    print("  tags: mp3/wav/aiff round-trip, foreign frames and audio intact")


def test_round_trip():
    """rekordbox XML -> Serato -> rekordbox XML, diffed on cues, BPM and membership.

    Catches silent loss that neither direction's own tests can see: a cue that
    survives the write but not the read, a crate whose nesting collapses, a memory
    cue that doubles on every pass.
    """
    cues = [s2r.Cue(0, 500, (204, 0, 0), "one"),
            s2r.Cue(1, 30500, (0, 0, 204), "two"),
            s2r.Cue(4, 60000, (39, 170, 225), "lp", loop_end_ms=61000)]
    grid = [(0.5, 128.0), (30.5, 128.0)]

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        songs = []
        for i, kind in enumerate(("mp3", "wav", "aiff")):
            p = d / f"song{i}.{kind}"
            p.write_bytes(_fake_audio(kind))
            songs.append(str(p))

        # Start from a rekordbox XML, the direction being added.
        tracks, playlists = s2r.merge(
            {}, {}, [_fake(s, grid=grid, cues=cues) for s in songs],
            [s2r.Crate(["GIGS", "night 1"], songs[:2]), s2r.Crate(["odds"], songs[2:])])
        xml = d / "rb.xml"
        s2r.build_xml(tracks, playlists).write(xml, encoding="UTF-8", xml_declaration=True)

        serato = d / "_Serato_"
        crates = s2r.list_rekordbox_crates(xml)
        assert [c.parts for c in crates] == [["GIGS", "night 1"], ["odds"]], crates

        pre = s2r.rekordbox_convert(xml, serato, crates, dry_run=True)
        assert not (serato).exists(), "dry run wrote to disk"
        counts = s2r.rekordbox_convert(xml, serato, crates, dry_run=False)
        assert counts["tracks"] == 3 and counts["playlists"] == 2, counts
        assert counts["missing"] == counts["unreadable"] == counts["skipped"] == 0, counts
        assert pre["tracks"] == counts["tracks"], (pre, counts)  # pre-flight must not lie

        # ...and back out again through the original direction.
        back = s2r.list_crates(serato)
        assert [c.parts for c in back] == [["GIGS", "night 1"], ["odds"]], back
        assert sorted(p for c in back for p in c.paths) == sorted(songs), back

        for path in songs:
            t = s2r.read_track(path)
            assert [(c.index, c.position_ms, c.color, c.name, c.loop_end_ms) for c in t.cues] == \
                [(c.index, c.position_ms, c.color, c.name, c.loop_end_ms) for c in cues], \
                (path, t.cues)
            assert len(t.grid) == 2 and abs(t.grid[0][1] - 128.0) < 0.01, (path, t.grid)

        # A second pass must be a fixed point — no doubled cues from memory marks.
        s2r.convert(back, str(d / "rb2.xml"))
        again = s2r.list_rekordbox_crates(d / "rb2.xml")
        s2r.rekordbox_convert(d / "rb2.xml", serato, again, dry_run=False)
        t = s2r.read_track(songs[0])
        assert len(t.cues) == 3, f"cues multiplied on the second pass: {t.cues}"
    print("  round trip: 3 formats, 2 nested crates, cues/grid/membership stable")


def test_rekordbox_bridge():
    """The reverse direction's NDJSON verbs, including that preflight writes nothing."""
    import json
    import subprocess

    def run(*args):
        p = subprocess.run(["python3", "bridge.py", *args], capture_output=True, text=True)
        return p.returncode, [json.loads(ln) for ln in p.stdout.splitlines()
                              if ln.startswith("{")]

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        songs = []
        for i, kind in enumerate(("mp3", "wav")):
            p = d / f"s{i}.{kind}"
            p.write_bytes(_fake_audio(kind))
            songs.append(str(p))
        tracks, playlists = s2r.merge(
            {}, {}, [_fake(s, grid=[(0.5, 128.0)], cues=[s2r.Cue(0, 500, (204, 0, 0), "a")])
                     for s in songs],
            [s2r.Crate(["GIGS", "night 1"], songs)])
        xml = d / "rb.xml"
        s2r.build_xml(tracks, playlists).write(xml, encoding="UTF-8", xml_declaration=True)
        serato = d / "_Serato_"

        code, lines = run("rblist", str(xml))
        assert code == 0 and lines[-1]["ok"], lines[-1]
        assert lines[-1]["crates"] == [{"parts": ["GIGS", "night 1"], "tracks": 2}], lines[-1]

        code, lines = run("rbpreflight", str(xml), str(serato), "0")
        assert code == 0 and lines[-1]["counts"]["dry_run"] is True, lines[-1]
        pre = lines[-1]["counts"]
        assert not serato.exists(), "preflight must not touch the disk"
        assert not any(Path(s + ".bak").exists() for s in songs), "preflight backed a file up"

        code, lines = run("rbconvert", str(xml), str(serato), "0")
        assert code == 0 and lines[-1]["ok"], lines[-1]
        assert any("progress" in ln for ln in lines), "progress must stream"
        assert lines[-1]["counts"]["tracks"] == pre["tracks"], (pre, lines[-1]["counts"])
        assert (serato / "Subcrates" / "GIGS%%night 1.crate").exists()
        assert all(Path(s + ".bak").exists() for s in songs), "no backups written"

        code, lines = run("rblist", str(d / "nope.xml"))
        assert code == 1 and lines[-1]["ok"] is False
        assert "Traceback" not in lines[-1]["error"], "users must never see a traceback"
    print("  rekordbox bridge: rblist/rbpreflight/rbconvert, dry run stays dry")


def test_loop_sharing_a_cue_position():
    """A saved loop starting exactly where a hot cue sits must survive the round trip.

    Found on real tracks: the loop lands on Num="-1" because its slot clashes, and
    the memory-cue dedupe then mistook it for the paired memory cue and dropped it.
    Only a *plain* memory cue at a hot cue's position is that pair.
    """
    t = _fake("/m/a.mp3", grid=[(0.0, 88.0)],
              cues=[s2r.Cue(0, 25, (204, 0, 0), "in"),
                    s2r.Cue(0, 25, (39, 170, 225), "lp", loop_end_ms=5479)])
    back = s2r.track_from_element(s2r.track_element(t))
    loops = [(c.position_ms, c.loop_end_ms) for c in back.cues if c.loop_end_ms is not None]
    assert loops == [(25, 5479)], f"loop at a hot cue's position was dropped: {back.cues}"
    assert len([c for c in back.cues if c.loop_end_ms is None]) == 1, back.cues

    # And the pair this tool really does emit still collapses instead of doubling.
    plain = _fake("/m/b.mp3", cues=[s2r.Cue(0, 25, (204, 0, 0), "in")])
    assert len(s2r.track_from_element(s2r.track_element(plain)).cues) == 1
    print("  loops: a loop sharing a cue position survives, the memory pair still folds")


def test_encoders_round_trip():
    """Each encoder against the decoder that was validated on the real library."""
    cues = [s2r.Cue(0, 96, (204, 0, 0), "intro"), s2r.Cue(1, 12096, (204, 136, 0), ""),
            s2r.Cue(4, 118312, (39, 170, 225), "lp", loop_end_ms=119235)]
    back = s2r.decode_markers2(s2r.encode_markers2(cues))
    assert [(c.index, c.position_ms, c.color, c.name, c.loop_end_ms) for c in back] == \
        [(c.index, c.position_ms, c.color, c.name, c.loop_end_ms) for c in cues], back

    for grid in ([(0.096, 80.0)], [(0.096, 80.0), (12.096, 80.0), (48.096, 80.0)],
                 [(0.5, 128.0), (30.5, 130.0)]):
        got = s2r.decode_beatgrid(s2r.encode_beatgrid(grid))
        assert len(got) == len(grid), (grid, got)
        for (p1, b1), (p2, b2) in zip(grid, got):
            # beat counts are integers, so the implied bpm is only approximate
            assert abs(p1 - p2) < 0.001 and abs(b1 - b2) < 0.01, (grid, got)

    for parts in (["GIGS", "PROMISE"], ["GIGS", "wedding 23/5/2026", "kirab"], ["x"]):
        assert s2r.crate_name(s2r.crate_stem(parts)) == parts, parts

    paths = ["/Users/dj/Music/a b & c.mp3", "/Users/dj/Música/naïve #1.aiff"]
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "x.crate"
        f.write_bytes(s2r.build_crate(paths))
        assert s2r.crate_tracks(f) == paths, s2r.crate_tracks(f)
    print("  encoders: markers2, beatgrid, crate names and crate files round-trip")


@needs_library
def test_xml_is_valid():
    tracks, playlists = s2r.merge({}, {}, [s2r.read_track(TRACK)],
                                  [s2r.Crate(["GIGS", "PROMISE"], [str(TRACK)])])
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
    first, plists = s2r.merge({}, {}, [_fake("/m/a.mp3")], [s2r.Crate(["A"], ["/m/a.mp3"])])
    xml = _write(first, plists)

    tracks, playlists = s2r.parse_xml(xml)
    assert list(tracks) == ["/m/a.mp3"] and list(playlists) == [("A",)], (tracks, playlists)

    s2r.merge(tracks, playlists, [_fake("/m/b.mp3")], [s2r.Crate(["B"], ["/m/b.mp3"])])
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
                                  [s2r.Crate(["A"], ["/m/a.mp3"])])
    # Pretend rekordbox added its own field, as it does once you import.
    tracks["/m/a.mp3"].set("DateAdded", "2026-01-01")
    tracks, playlists = s2r.parse_xml(_write(tracks, playlists))

    s2r.merge(tracks, playlists, [_fake("/m/a.mp3", artist="New", cues=[s2r.Cue(0, 96, (1, 2, 3), "in")])],
              [s2r.Crate(["A"], ["/m/a.mp3"])])
    root = ET.fromstring(_write(tracks, playlists).getvalue())

    found = root.findall("COLLECTION/TRACK")
    assert len(found) == 1, "same location must not duplicate"
    assert found[0].get("Artist") == "New", found[0].attrib
    assert found[0].get("DateAdded") == "2026-01-01", "unmodelled rekordbox field dropped"
    assert len(found[0].findall("POSITION_MARK")) == 2, "cues not refreshed"
    assert root.find("PLAYLISTS/NODE/NODE").get("Entries") == "1", "playlist duplicated entries"
    print("  merge: track updated in place, foreign attributes kept")


@needs_library
def test_convert_merges_file(tmp="/tmp/s2r_merge_test.xml"):
    """The file-I/O half: second run merges and leaves a .bak of the first."""
    for p in (tmp, tmp + ".bak"):
        Path(p).unlink(missing_ok=True)

    first = s2r.convert([s2r.Crate(["GIGS", "PROMISE"], [str(TRACK)])], tmp)
    assert first["merged"] is False and first["total_tracks"] == 1, first

    second = s2r.convert([s2r.Crate(["techno"], ["/nope/gone.mp3"])], tmp)
    assert second["merged"] is True and second["missing"] == 1, second
    assert second["total_tracks"] == 1, "run 2 read no tracks but must keep run 1's"
    assert second["total_playlists"] == 2, second

    root = ET.parse(tmp).getroot()
    assert [n.get("Name") for n in root.findall("PLAYLISTS/NODE/NODE")] == ["GIGS", "techno"]
    assert ET.parse(tmp + ".bak").getroot().find("COLLECTION").get("Entries") == "1"
    print(f"  convert: merged into an existing file, backup at {tmp}.bak")


@needs_library
def test_convert_counts():
    """convert() takes an already-filtered crate list — that's the seam the GUI uses."""
    crates = [s2r.Crate(["GIGS", "PROMISE"], [str(TRACK), "/nope/gone.mp3"])]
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
        # A config written before `direction` existed must still load, keeping its
        # paths — Prefs.swift makes the same key optional for exactly this reason.
        assert s2r.load_settings() == dict(custom, direction="s2r"), s2r.load_settings()
        assert s2r.paths(custom) == (Path("/vol/dj/_Serato_"), Path("/vol/dj/rb.xml"))

        s2r.save_settings(dict(custom, direction="r2s"))
        assert s2r.load_settings()["direction"] == "r2s"
        s2r.save_settings(dict(custom, direction="sideways"))
        assert s2r.load_settings()["direction"] == "s2r", "bad direction must fall back"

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


@needs_library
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


def _text_fixture(d):
    """A tiny rekordbox XML with three tracks, one of them without length or tempo."""
    tracks = {
        "/m/a.mp3": s2r.Track("/m/a.mp3", "One More Time", "Daft Punk", key="Bm",
                              duration=320, grid=[(0.0, 122.99)]),
        "/m/b.mp3": s2r.Track("/m/b.mp3", "Strobe", "deadmau5", duration=637),
        "/m/c.m4a": s2r.Track("/m/c.m4a", "No Length", "Someone"),
    }
    xml = f"{d}/lib.xml"
    s2r.build_xml({p: s2r.track_element(t) for p, t in tracks.items()},
                  {("GIGS", "wedding 23/5"): list(tracks), ("short",): ["/m/a.mp3"]}
                  ).write(xml, encoding="UTF-8", xml_declaration=True)
    return xml


def test_text_export():
    """The tracklist other people read: wording, numbering, filenames, and the
    degradations — an unknown length is marked approximate, never silently short."""
    assert s2r.format_duration(225) == "3:45" and s2r.format_duration(7500) == "2:05:00"
    assert s2r.format_duration(0) == "" and s2r.format_total(7500) == "2h 05m"
    assert s2r.text_filename(["GIGS", "wedding 23/5/2026"]) == "GIGS - wedding 23-5-2026.txt"
    assert s2r.text_filename(["..."]) == "crate.txt", "an all-dots name must not become hidden"
    assert s2r.text_filename(["a"], 2) == "a (2).txt"

    t = s2r.Track("/m/a.mp3", "Title\nTwo", "Artist", key="8A", duration=61, grid=[(0, 127.6)])
    text = s2r.render_text("Set", [t] * 10)
    assert text.startswith("Set\n===\n10 tracks \u00b7 10m\n\n"), text
    assert " 1. Artist - Title Two  [128 BPM \u00b7 8A \u00b7 1:01]\n" in text, "numbers align to width"
    assert "10. Artist - Title Two" in text
    assert "[" not in s2r.render_text("Set", [t], detailed=False), "simple mode has no details"
    assert s2r.render_text("Set", [s2r.Track("/m/x.mp3", "x"), t]).count("~") == 1

    with tempfile.TemporaryDirectory() as d:
        xml = _text_fixture(d)
        crates = s2r.list_rekordbox_crates(xml)
        load = s2r.rekordbox_loader(xml)
        c = s2r.export_text(crates, f"{d}/out", load)
        names = sorted(Path(f).name for f in c["files"])
        assert names == ["GIGS - wedding 23-5.txt", "short.txt"], names
        body = Path(d, "out", "GIGS - wedding 23-5.txt").read_text(encoding="utf-8")
        assert body.splitlines()[:3] == ["GIGS / wedding 23/5", "=" * 19, "3 tracks \u00b7 ~16m"]
        assert "1. Daft Punk - One More Time  [123 BPM \u00b7 Bm \u00b7 5:20]" in body
        assert "3. Someone - No Length\n" in body

        # one file holding everything; and a missing track is listed, not dropped
        one = s2r.export_text(crates, f"{d}/all.txt", load, combined=True)
        assert one["files"] == [f"{d}/all.txt"]
        assert Path(d, "all.txt").read_text(encoding="utf-8").count("\n\n") >= 2

        gone = s2r.Crate(["x"], ["/no/such/Some Song.mp3"])
        r = s2r.export_text([gone], f"{d}/g.txt", s2r.serato_loader(), combined=True)
        assert r["missing"] == 1
        assert "1. Some Song\n" in Path(d, "g.txt").read_text(encoding="utf-8")

        # two crates that flatten to one filename must not overwrite each other
        a, b = s2r.Crate(["a/b"], ["/m/a.mp3"]), s2r.Crate(["a-b"], ["/m/b.mp3"])
        r = s2r.export_text([a, b], f"{d}/dup", load)
        assert len(set(r["files"])) == 2 and len(list(Path(d, "dup").iterdir())) == 2
    print("  text export: wording, filenames, combined, missing tracks, collisions")


def test_text_export_bridge():
    """The app's side of the contract, with no Serato library needed."""
    import json
    import subprocess

    def run(*args):
        p = subprocess.run(["python3", "bridge.py", *args], capture_output=True, text=True)
        return p.returncode, [json.loads(ln) for ln in p.stdout.splitlines() if ln.startswith("{")]

    with tempfile.TemporaryDirectory() as d:
        xml = _text_fixture(d)
        code, lines = run("export", "rekordbox", xml, f"{d}/one.txt", "0", "single", "full")
        assert code == 0 and lines[-1]["ok"], lines[-1]
        assert lines[-1]["exported"]["files"] == [f"{d}/one.txt"]
        assert any("progress" in ln for ln in lines)

        code, lines = run("export", "rekordbox", xml, f"{d}/many", "0,1", "files", "simple")
        assert code == 0 and len(lines[-1]["exported"]["files"]) == 2
        assert "[" not in Path(lines[-1]["exported"]["files"][0]).read_text(encoding="utf-8")

        code, lines = run("export", "rekordbox", xml, f"{d}/x.txt", "99", "single", "full")
        assert code == 1 and "Reload" in lines[-1]["error"]
        code, lines = run("export", "rekordbox", "/nope.xml", f"{d}/x.txt", "0", "single", "full")
        assert code == 1 and "Traceback" not in lines[-1]["error"]
        blocker = Path(d, "file"); blocker.write_text("")   # a file where a folder is needed
        code, lines = run("export", "rekordbox", xml, str(blocker / "sub"), "0", "files", "full")
        assert code == 1 and lines[-1]["ok"] is False and lines[-1]["detail"]
    print("  text export bridge: single/folder layouts, progress, readable errors")


def _all_crates():
    for f in sorted((SERATO / "Subcrates").glob("*.crate")):
        yield f.stem.split("%%"), s2r.crate_tracks(f)


if __name__ == "__main__":
    for fn in (test_crate_parsing, test_crate_names, test_parse_selection,
               test_known_track, test_wav_path, test_xml_is_valid,
               test_location_round_trip, test_merge_leaves_other_runs_alone,
               test_merge_updates_in_place, test_convert_merges_file,
               test_convert_counts, test_settings, test_encoders_round_trip,
               test_tag_write_round_trip, test_round_trip, test_bridge,
               test_loop_sharing_a_cue_position, test_rekordbox_bridge,
               test_text_export, test_text_export_bridge):
        print(fn.__name__)
        fn()
    print("ok")
