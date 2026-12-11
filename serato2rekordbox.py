#!/usr/bin/env python3
"""Convert a DJ library between Serato and rekordbox, in either direction.

Stdlib only. See README notes in the repo plan for the verified byte layouts.

    python3 serato2rekordbox.py [serato_dir] [-o rekordbox.xml]
    python3 serato2rekordbox.py --to-serato [serato_dir] [-o rekordbox.xml] [-n]

The reverse direction writes cues and beatgrids into the audio files themselves,
keeping a .bak of each; it asks first, and -n reports without writing anything.
"""

import argparse
import base64
import json
import os
import re
import shutil
import struct
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote

VERSION = "1.0.0"  # shown in the About window and in the app bundle's Info.plist

# ------------------------------------------------------------------------- IR
#
# Both directions meet here. Serato and rekordbox each get a reader that produces
# these and a writer that consumes them, so the mapping rules (cue colours, memory
# cues, key notation) live in one place instead of being duplicated per direction.
#
# Positions: `Cue` is in milliseconds because that is what Serato stores; `grid` is
# in seconds because that is what both `Serato BeatGrid` and rekordbox `TEMPO` store.
# Converting at the edges rather than here keeps each codec's arithmetic honest.


@dataclass
class Cue:
    index: int                  # hot cue slot, 0-7
    position_ms: int
    color: tuple = (204, 0, 0)  # (r, g, b), stored raw by both apps
    name: str = ""
    loop_end_ms: int = None     # set => a saved loop rather than a plain cue


@dataclass
class Track:
    location: str
    name: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    key: str = ""
    kind: str = "MP3 File"
    size: int = 0
    duration: float = 0.0
    samplerate: int = 0
    bitrate: int = 0
    grid: list = field(default_factory=list)  # [(position_seconds, bpm)]
    cues: list = field(default_factory=list)  # [Cue]


@dataclass
class Crate:
    parts: list  # ['GIGS', 'PROMISE'] — folder path, last element is the crate
    paths: list  # absolute track paths, in crate order


# ---------------------------------------------------------------- crate files


def read_fields(buf):
    """Serato's universal container: tag(4 ascii) + len(uint32 BE) + payload."""
    i = 0
    while i + 8 <= len(buf):
        tag = buf[i:i + 4].decode("ascii", "replace")
        n = struct.unpack(">I", buf[i + 4:i + 8])[0]
        yield tag, buf[i + 8:i + 8 + n]
        i += 8 + n


_ESCAPE = re.compile("␛␛([0-9a-fA-F]{2})")


def crate_name(stem):
    """['GIGS', 'wedding 23/5/2026'] from a crate filename stem.

    `%%` separates folder levels. Characters illegal in a filename are escaped as
    U+241B U+241B + two hex digits. U+241B is a *printable* symbol, so it survives
    naive control-character filtering and lands in the playlist name as literal junk.
    """
    return _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), stem).split("%%")


def crate_tracks(path):
    """Absolute track paths listed in one .crate file (stored without a leading /)."""
    out = []
    for tag, payload in read_fields(path.read_bytes()):
        if tag != "otrk":
            continue
        for sub, val in read_fields(payload):
            if sub == "ptrk":
                out.append("/" + val.decode("utf-16-be").lstrip("/"))
    return out


# ------------------------------------------------------------------ ID3 / GEOB


def _synchsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def find_id3(buf):
    """Offset of the ID3 header: raw for mp3, an embedded chunk for wav/aiff."""
    if buf[:3] == b"ID3":
        return 0
    if buf[:4] == b"RIFF":
        return _find_chunk(buf, 12, "<I", (b"id3 ", b"ID3 "))
    if buf[:4] == b"FORM":
        return _find_chunk(buf, 12, ">I", (b"ID3 ", b"id3 "))
    return None


def _find_chunk(buf, i, size_fmt, wanted):
    while i + 8 <= len(buf):
        cid = buf[i:i + 4]
        n = struct.unpack(size_fmt, buf[i + 4:i + 8])[0]
        if cid in wanted:
            return i + 8
        i += 8 + n + (n & 1)  # chunks are word-aligned
    return None


def id3_frames(buf, off):
    """[(frame_id, body)] from the ID3 tag at `off`."""
    if buf[off:off + 3] != b"ID3":
        return []
    version, flags = buf[off + 3], buf[off + 5]
    end = off + 10 + _synchsafe(buf[off + 6:off + 10])
    i = off + 10
    if flags & 0x40:  # extended header
        i += struct.unpack(">I", buf[i:i + 4])[0]
    frames = []
    while i + 10 <= end:
        fid = buf[i:i + 4]
        if fid == b"\0\0\0\0":
            break
        raw = buf[i + 4:i + 8]
        # v2.4 sizes are synchsafe, v2.3 are plain big-endian. Getting this
        # wrong silently walks off into garbage rather than erroring.
        n = _synchsafe(raw) if version >= 4 else struct.unpack(">I", raw)[0]
        frames.append((fid.decode("latin1"), buf[i + 10:i + 10 + n]))
        i += 10 + n
    return frames


def geobs(frames):
    """{description: payload} for GEOB frames.

    Body is enc(1) + mime\\0 + filename\\0 + description\\0 + payload.
    """
    out = {}
    for fid, body in frames:
        if fid != "GEOB" or not body:
            continue
        try:
            p = 1
            for _ in range(2):  # skip mime and filename
                p = body.index(b"\0", p) + 1
            end = body.index(b"\0", p)
        except ValueError:
            continue
        out[body[p:end].decode("latin1")] = body[end + 1:]
    return out


def id3_text(frames, fid):
    for f, body in frames:
        if f != fid or len(body) < 2:
            continue
        codec = {0: "latin1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(body[0], "latin1")
        try:
            return body[1:].decode(codec, "replace").split("\0")[0].strip()
        except Exception:
            return ""
    return ""


# ------------------------------------------------------------ Serato decoders


def decode_markers2(payload):
    """[Cue] from `Serato Markers2`.

    2-byte header, then base64 of: 2-byte header + repeating
    name\\0 + len(uint32 BE) + body. CUE body is
    pad(1) index(1) pos_ms(uint32 BE) pad(1) rgb(3) pad(2) name\\0.
    LOOP body is pad(1) index(1) start(u32) end(u32) then trailing colour/lock bytes.
    """
    b64 = bytes(payload[2:]).split(b"\0")[0].replace(b"\n", b"").replace(b"\r", b"")
    try:
        raw = base64.b64decode(b64 + b"=" * (-len(b64) % 4))
    except Exception:
        return []

    cues, o = [], 2
    while o + 5 <= len(raw):
        end = raw.find(b"\0", o)
        if end < 0:
            break
        name = raw[o:end].decode("latin1")
        o = end + 1
        if not name:
            break
        n = struct.unpack(">I", raw[o:o + 4])[0]
        body, o = raw[o + 4:o + 4 + n], o + 4 + n
        if name == "CUE" and len(body) >= 12:
            cues.append(Cue(index=body[1],
                            position_ms=struct.unpack(">I", body[2:6])[0],
                            color=(body[7], body[8], body[9]),
                            name=body[12:].split(b"\0")[0].decode("utf-8", "replace")))
        elif name == "LOOP" and len(body) >= 20:
            # pad(1) index(1) start(u32) end(u32) pad(4) rgb(4) pad(1) locked(1) name\0
            start, end_ms = struct.unpack(">II", body[2:10])
            # 0xFFFFFFFF is Serato's "unset"; a loop without an end is just a cue.
            cues.append(Cue(index=body[1], position_ms=start,
                            color=(body[15], body[16], body[17]),
                            name=body[20:].split(b"\0")[0].decode("utf-8", "replace"),
                            loop_end_ms=None if end_ms == 0xFFFFFFFF else end_ms))
    return sorted(cues, key=lambda c: (c.index, c.position_ms))


def decode_beatgrid(payload):
    """[(position_seconds, bpm)] from `Serato BeatGrid`.

    version(2) count(uint32 BE), then count-1 markers of pos(f32)+beats(u32),
    then a terminal marker of pos(f32)+bpm(f32), then a 1-byte footer.
    Only the terminal marker stores a BPM; the rest imply one.
    """
    if len(payload) < 6:
        return []
    count = struct.unpack(">I", payload[2:6])[0]
    if count == 0 or 6 + count * 8 > len(payload) + 1:
        return []

    o, raw = 6, []
    for k in range(count):
        if o + 8 > len(payload):
            return []
        pos = struct.unpack(">f", payload[o:o + 4])[0]
        if k == count - 1:
            raw.append((pos, struct.unpack(">f", payload[o + 4:o + 8])[0]))
        else:
            raw.append((pos, struct.unpack(">I", payload[o + 4:o + 8])[0]))
        o += 8

    markers = []
    for k, (pos, val) in enumerate(raw):
        if k == count - 1:
            bpm = val
        else:
            span = raw[k + 1][0] - pos
            bpm = (val * 60.0 / span) if span > 0 else 0.0
        if 20.0 < bpm < 300.0:
            markers.append((pos, bpm))
    return markers


# ----------------------------------------------------------------- audio meta

_MPEG_BITRATES = {
    1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_MPEG_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _mpeg_frame(buf, i):
    """(samples_per_frame, samplerate, bitrate_kbps, frame_bytes) if a Layer III
    frame header starts at `i`, else None."""
    if i + 4 > len(buf):
        return None
    h = buf[i:i + 4]
    ver, layer = (h[1] >> 3) & 3, (h[1] >> 1) & 3
    br_i, sr_i, pad = (h[2] >> 4) & 0xF, (h[2] >> 2) & 3, (h[2] >> 1) & 1
    if (h[1] & 0xE0) != 0xE0 or ver == 1 or layer != 1 or sr_i == 3 or not 0 < br_i < 15:
        return None  # layer 1 == Layer III; ver 1 and sr_i 3 are reserved
    mpeg1 = ver == 3
    bitrate = _MPEG_BITRATES[1 if mpeg1 else 2][br_i]
    rate = _MPEG_RATES[ver][sr_i]
    spf = 1152 if mpeg1 else 576
    return spf, rate, bitrate, (spf // 8) * bitrate * 1000 // rate + pad


def mp3_info(buf):
    """(duration_s, samplerate, bitrate_kbps) from the first real MPEG frame.

    Starts *after* the ID3 tag: these files carry megabytes of embedded artwork,
    and art bytes contain plenty of 0xFF sequences that pass a lone sync check.
    A candidate is only accepted if the next frame lands on a valid header too.
    """
    start = 10 + _synchsafe(buf[6:10]) if buf[:3] == b"ID3" else 0
    i = buf.find(b"\xff", start)
    for _ in range(4000):
        if i < 0:
            return 0.0, 0, 0
        frame = _mpeg_frame(buf, i)
        if frame and _mpeg_frame(buf, i + frame[3]):
            spf, rate, bitrate, _ = frame
            # ponytail: scan the frame for Xing/Info instead of computing its exact
            # offset from version+channel mode. Same answer, a table less to be wrong about.
            head = buf[i:i + 200]
            for tag in (b"Xing", b"Info"):
                k = head.find(tag)
                if k >= 0 and struct.unpack(">I", head[k + 4:k + 8])[0] & 1:
                    n = struct.unpack(">I", head[k + 8:k + 12])[0]
                    return n * spf / rate, rate, bitrate
            # ponytail: CBR assumption. VBR files without a Xing header read long/short;
            # rekordbox recomputes on analysis.
            return (len(buf) - i) * 8 / (bitrate * 1000), rate, bitrate
        i = buf.find(b"\xff", i + 1)
    return 0.0, 0, 0


def riff_info(buf):
    """(duration_s, samplerate, bitrate_kbps) for wav via byteRate."""
    i, rate, byte_rate, data = 12, 0, 0, 0
    while i + 8 <= len(buf):
        cid = buf[i:i + 4]
        n = struct.unpack("<I", buf[i + 4:i + 8])[0]
        if cid == b"fmt ":
            rate = struct.unpack("<I", buf[i + 12:i + 16])[0]
            byte_rate = struct.unpack("<I", buf[i + 16:i + 20])[0]
        elif cid == b"data":
            data = n
        i += 8 + n + (n & 1)
    if not byte_rate:
        return 0.0, rate, 0
    return data / byte_rate, rate, byte_rate * 8 // 1000


def aiff_info(buf):
    """(duration_s, samplerate, bitrate_kbps) from the AIFF COMM chunk."""
    i = 12
    while i + 8 <= len(buf):
        cid = buf[i:i + 4]
        n = struct.unpack(">I", buf[i + 4:i + 8])[0]
        if cid == b"COMM" and n >= 18:
            c = buf[i + 8:i + 26]
            channels, frames, bits = struct.unpack(">HIH", c[:8])
            # sample rate is an 80-bit IEEE extended float
            exp = struct.unpack(">H", c[8:10])[0] & 0x7FFF
            rate = struct.unpack(">Q", c[10:18])[0] * 2.0 ** (exp - 16383 - 63)
            if rate <= 0:
                return 0.0, 0, 0
            return frames / rate, int(rate), int(rate * channels * bits // 1000)
        i += 8 + n + (n & 1)
    return 0.0, 0, 0


_KIND = {".mp3": "MP3 File", ".wav": "WAV File", ".aif": "AIFF File",
         ".aiff": "AIFF File", ".m4a": "M4A File", ".mp4": "M4A File"}


def read_track(path):
    """Everything needed for one <TRACK>, or None if the file is unreadable."""
    p = Path(path)
    try:
        buf = p.read_bytes()
    except OSError:
        return None

    off = find_id3(buf)
    frames = id3_frames(buf, off) if off is not None else []
    tags = geobs(frames)

    if buf[:4] == b"RIFF":
        duration, rate, bitrate = riff_info(buf)
    elif buf[:4] == b"FORM":
        duration, rate, bitrate = aiff_info(buf)
    else:
        # ponytail: no m4a/mp4 atom parsing (3 files in this library). They land in
        # the collection without a duration and rekordbox fills it in on analysis.
        duration, rate, bitrate = mp3_info(buf)

    return Track(
        location=str(p),
        name=id3_text(frames, "TIT2") or p.stem,
        artist=id3_text(frames, "TPE1"),
        album=id3_text(frames, "TALB"),
        genre=id3_text(frames, "TCON"),
        key=id3_text(frames, "TKEY"),
        kind=_KIND.get(p.suffix.lower(), "MP3 File"),
        size=len(buf),
        duration=duration,
        samplerate=rate,
        bitrate=bitrate,
        grid=decode_beatgrid(tags["Serato BeatGrid"]) if "Serato BeatGrid" in tags else [],
        cues=decode_markers2(tags["Serato Markers2"]) if "Serato Markers2" in tags else [],
    )


# ------------------------------------------------------------------ XML output
#
# The library is held as two plain dicts between parsing and writing:
#
#   tracks     {absolute path: <TRACK> element}   insertion-ordered
#   playlists  {name_parts tuple: [absolute paths]}
#
# Playlists reference paths, never TrackIDs — build_xml renumbers the collection on
# every write, so an ID is a serialization detail that can't go stale or collide.


def _clean(s):
    """Strip control bytes — XML 1.0 forbids them and at least one crate name has ESC."""
    return "".join(c for c in s if c >= " " or c in "\t\n")


def _location(path):
    return "file://localhost" + quote(path, safe="/")


def _path_of(location):
    """Inverse of _location. rekordbox's own exports omit the `localhost`."""
    for prefix in ("file://localhost", "file://"):
        if location.startswith(prefix):
            return unquote(location[len(prefix):])
    return ""


def track_element(t):
    """A <TRACK> element for one Track. TrackID is assigned at write time."""
    attrs = {
        "Name": _clean(t.name),
        "Artist": _clean(t.artist),
        "Album": _clean(t.album),
        "Genre": _clean(t.genre),
        "Kind": t.kind,
        "Size": str(t.size),
        # Omitted rather than zeroed when unknown, so rekordbox fills them in
        # on analysis instead of trusting a bogus 0.
        "TotalTime": str(int(round(t.duration))) if t.duration else "",
        "SampleRate": str(t.samplerate) if t.samplerate else "",
        "BitRate": str(t.bitrate) if t.bitrate else "",
        "Tonality": _clean(t.key),
        "AverageBpm": f"{t.grid[0][1]:.2f}" if t.grid else "",
        "Location": _location(t.location),
    }
    el = ET.Element("TRACK", {k: v for k, v in attrs.items() if v})

    for pos, bpm in t.grid:
        ET.SubElement(el, "TEMPO", Inizio=f"{pos:.3f}", Bpm=f"{bpm:.2f}",
                      Metro="4/4", Battito="1")

    # Serato numbers loops in their own slot space, so a saved loop and a hot cue can
    # both be 0; rekordbox shares one space. Keep a loop's slot when no hot cue wants
    # it — that survives a round trip — and demote the genuine clashes to memory loops.
    hot_slots = {c.index for c in t.cues if c.loop_end_ms is None}

    for c in t.cues:
        start = f"{c.position_ms / 1000.0:.3f}"  # Serato stores ms, rekordbox wants seconds
        r, g, b = c.color
        if c.loop_end_ms is not None:
            num = -1 if c.index in hot_slots else c.index
            ET.SubElement(el, "POSITION_MARK", Name=_clean(c.name), Type="4",
                          Num=str(num), Start=start,
                          End=f"{c.loop_end_ms / 1000.0:.3f}",
                          Red=str(r), Green=str(g), Blue=str(b))
            continue
        ET.SubElement(el, "POSITION_MARK", Name=_clean(c.name), Type="0", Start=start,
                      Num=str(c.index), Red=str(r), Green=str(g), Blue=str(b))
        # A memory cue alongside each hot cue, so CDJs can jump between them.
        ET.SubElement(el, "POSITION_MARK", Name=_clean(c.name), Type="0",
                      Start=start, Num="-1")
    return el


def parse_xml(source):
    """(tracks, playlists) read out of an existing rekordbox XML (path or file object).

    Track elements are kept as they were found rather than decoded back into
    read_track dicts: that way fields we don't model — DateAdded, Rating, Colour,
    whatever rekordbox wrote — survive a merge instead of being silently dropped.
    """
    root = ET.parse(source).getroot()

    tracks, by_id = {}, {}
    for el in root.findall("COLLECTION/TRACK"):
        path = _path_of(el.get("Location", ""))
        if not path:
            continue
        tracks[path] = el  # a duplicated Location collapses to one entry, by design
        by_id[el.get("TrackID")] = path

    playlists = {}

    def walk(node, parts):
        for child in node.findall("NODE"):
            key = parts + (child.get("Name", ""),)
            if child.get("Type") != "1":
                walk(child, key)  # ponytail: empty folders vanish — they hold nothing
                continue
            # KeyType 1 means Key is a Location; rekordbox writes both kinds.
            by_location = child.get("KeyType") == "1"
            paths = []
            for e in child.findall("TRACK"):
                k = e.get("Key", "")
                path = _path_of(k) if by_location else by_id.get(k, "")
                if path:
                    paths.append(path)
            playlists[key] = paths

    root_node = root.find("PLAYLISTS/NODE")
    if root_node is not None:
        walk(root_node, ())
    return tracks, playlists


# --------------------------------------------------------- rekordbox -> IR
#
# Serato's default hot cue palette, by slot, counted off 2351 tracks in a real
# library (the dominant colour per slot was unambiguous). Only used as a fallback:
# rekordbox writes Red/Green/Blue on its POSITION_MARKs and Serato stores raw RGB,
# so in the normal case colour passes straight through without a lookup.

_SERATO_CUE_COLORS = [(0xCC, 0x00, 0x00), (0xCC, 0x88, 0x00), (0x00, 0x00, 0xCC),
                      (0xCC, 0xCC, 0x00), (0x00, 0xCC, 0x00), (0xCC, 0x00, 0xCC),
                      (0x00, 0xCC, 0xCC), (0x88, 0x00, 0xCC)]
_SERATO_LOOP_COLOR = (0x27, 0xAA, 0xE1)

# Camelot -> the standard notation Serato's key column expects. rekordbox exports
# whichever the user has on screen, so both spellings have to be accepted.
_CAMELOT = {"1A": "Abm", "1B": "B", "2A": "Ebm", "2B": "F#", "3A": "Bbm", "3B": "Db",
            "4A": "Fm", "4B": "Ab", "5A": "Cm", "5B": "Eb", "6A": "Gm", "6B": "Bb",
            "7A": "Dm", "7B": "F", "8A": "Am", "8B": "C", "9A": "Em", "9B": "G",
            "10A": "Bm", "10B": "D", "11A": "F#m", "11B": "A", "12A": "Dbm", "12B": "E"}

MAX_HOT_CUES = 8  # Serato slots 0-7


def _num(s, default=None):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def normalize_key(s):
    """'8A' -> 'Am'. Anything already in standard notation is passed through."""
    return _CAMELOT.get((s or "").strip().upper(), (s or "").strip())


def track_from_element(el, notes=None):
    """A Track from one rekordbox <TRACK>. Inverse of track_element().

    Memory cues (Num="-1") have no Serato equivalent. One that sits on the same
    position as a hot cue is dropped — this tool emits exactly that pair on the way
    out, so a round trip would otherwise double every cue. The rest are promoted
    into free hot cue slots, and anything past slot 7 is counted in `notes` rather
    than disappearing quietly.
    """
    path = _path_of(el.get("Location", ""))

    grid = [(_num(t.get("Inizio"), 0.0), _num(t.get("Bpm")))
            for t in el.findall("TEMPO")]
    grid = [(pos, bpm) for pos, bpm in grid if bpm]
    if not grid and _num(el.get("AverageBpm")):
        # No beatgrid, just a tempo: one marker at zero still lets Serato show a BPM.
        grid = [(0.0, _num(el.get("AverageBpm")))]

    hot, memory = [], []
    for m in el.findall("POSITION_MARK"):
        start = _num(m.get("Start"))
        if start is None:
            continue
        ms = int(round(start * 1000))
        end = _num(m.get("End"))
        loop_end = int(round(end * 1000)) if m.get("Type") == "4" and end else None
        rgb = tuple(int(_num(m.get(k), -1)) for k in ("Red", "Green", "Blue"))
        num = int(_num(m.get("Num"), -1))
        cue = Cue(index=num, position_ms=ms, name=m.get("Name", "") or "",
                  loop_end_ms=loop_end,
                  color=rgb if min(rgb) >= 0 else None)
        (memory if num < 0 else hot).append(cue)

    taken = {c.index for c in hot if 0 <= c.index < MAX_HOT_CUES}
    at = {c.position_ms for c in hot if c.loop_end_ms is None}
    free = (i for i in range(MAX_HOT_CUES) if i not in taken)
    for c in memory:
        # The memory cue this tool pairs with every hot cue. Only ever a plain cue:
        # a loop sharing a hot cue's position is a real, separate saved loop.
        if c.loop_end_ms is None and c.position_ms in at:
            continue
        slot = next(free, None)
        if slot is None:
            if notes is not None:
                notes["memory_dropped"] += 1
            continue
        c.index = slot
        if c.loop_end_ms is None:
            at.add(c.position_ms)
        hot.append(c)
        if notes is not None:
            notes["memory_promoted"] += 1

    for c in hot:
        if c.color is None:
            c.color = (_SERATO_LOOP_COLOR if c.loop_end_ms is not None
                       else _SERATO_CUE_COLORS[c.index % MAX_HOT_CUES])

    return Track(
        location=path,
        name=el.get("Name", "") or Path(path).stem,
        artist=el.get("Artist", ""),
        album=el.get("Album", ""),
        genre=el.get("Genre", ""),
        key=normalize_key(el.get("Tonality", "")),
        kind=_KIND.get(Path(path).suffix.lower(), "MP3 File"),
        size=int(_num(el.get("Size"), 0)),
        duration=_num(el.get("TotalTime"), 0.0),
        samplerate=int(_num(el.get("SampleRate"), 0)),
        bitrate=int(_num(el.get("BitRate"), 0)),
        grid=sorted(grid),
        cues=sorted(hot, key=lambda c: (c.index, c.position_ms)),
    )


def read_rekordbox(xml_path):
    """({path: Track}, [Crate]) from a rekordbox XML export.

    Smart playlists need no special handling: rekordbox exports them as ordinary
    Type="1" nodes with their contents already resolved, so there is nothing to
    detect and no track to lose.
    """
    elements, playlists = parse_xml(xml_path)
    notes = {"memory_promoted": 0, "memory_dropped": 0}
    tracks = {p: track_from_element(el, notes) for p, el in elements.items()}
    crates = [Crate(list(parts), paths) for parts, paths in playlists.items()]
    return tracks, crates, notes


def merge(tracks, playlists, new_tracks, crates):
    """Fold this run's tracks and crates into `tracks`/`playlists`, in place.

    A track already in the collection is updated, not duplicated: the fields we
    generate win, anything else on the old element is kept. A crate converted in
    this run replaces its playlist wholesale; every other playlist is left alone.
    """
    for t in new_tracks:
        el = track_element(t)
        old = tracks.get(t.location)
        if old is not None:
            merged = dict(old.attrib)
            merged.update(el.attrib)
            el.attrib = merged
        tracks[t.location] = el  # existing key keeps its position in the dict

    for c in crates:
        playlists[tuple(c.parts)] = list(c.paths)
    return tracks, playlists


def build_xml(tracks, playlists):
    """Serialize the two dicts above. Consumes the track elements (they're reparented)."""
    root = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(root, "PRODUCT", Name="rekordbox", Version="6.0.0", Company="AlphaTheta")

    collection = ET.SubElement(root, "COLLECTION", Entries=str(len(tracks)))
    ids = {}
    for i, (path, el) in enumerate(tracks.items(), 1):
        el.set("TrackID", str(i))
        ids[path] = i
        collection.append(el)

    playlists_el = ET.SubElement(root, "PLAYLISTS")
    root_node = ET.SubElement(playlists_el, "NODE", Type="0", Name="ROOT")
    folders = {(): root_node}

    for parts, paths in playlists.items():
        parent = root_node
        for depth in range(len(parts) - 1):
            key = tuple(parts[:depth + 1])
            if key not in folders:
                folders[key] = ET.SubElement(parent, "NODE", Type="0",
                                             Name=_clean(parts[depth]))
            parent = folders[key]
        keys = [ids[p] for p in paths if p in ids]
        # KeyType="0" means the Key below is a TrackID (1 would mean a Location).
        # rekordbox silently shows the playlist as empty without it.
        node = ET.SubElement(parent, "NODE", Type="1", Name=_clean(parts[-1]),
                             KeyType="0", Entries=str(len(keys)))
        for k in keys:
            ET.SubElement(node, "TRACK", Key=str(k))

    for node in folders.values():
        node.set("Count", str(len(node)))
    ET.indent(root)
    return ET.ElementTree(root)


# ------------------------------------------------------- Serato encoders
#
# Each of these is the inverse of the decoder above it, and is tested by
# round-tripping through that decoder rather than against a golden byte string —
# the decoders are the part already validated against a real library.

CRATE_VERSION = "1.0/Serato ScratchLive Crate"
_UNSAFE = re.compile(r"[/\\:]")


def _field(tag, payload):
    """Inverse of read_fields: tag(4 ascii) + len(uint32 BE) + payload."""
    return tag.encode("ascii") + struct.pack(">I", len(payload)) + payload


def crate_stem(parts):
    """Inverse of crate_name: ['GIGS', 'a/b'] -> 'GIGS%%a␛␛2fb'."""
    return "%%".join(_UNSAFE.sub(lambda m: f"␛␛{ord(m.group()):02x}", p) for p in parts)


def build_crate(track_paths):
    """One .crate file. Serato stores paths absolute but without the leading slash.

    Only `vrsn` and the track list are written. Real crates also carry `osrt`/`ovct`
    column-layout fields, but they are cosmetic and Serato supplies defaults.
    """
    out = _field("vrsn", CRATE_VERSION.encode("utf-16-be"))
    for p in track_paths:
        out += _field("otrk", _field("ptrk", str(p).lstrip("/").encode("utf-16-be")))
    return out


def _entry(name, body):
    return name.encode("latin1") + b"\0" + struct.pack(">I", len(body)) + body


def encode_markers2(cues, track_color=(0, 0, 0)):
    """Inverse of decode_markers2. See that docstring for the body layouts.

    Serato pads the real tag to a fixed size and wraps the base64 at 72 columns;
    neither is required to read it back, so neither is reproduced here.
    """
    raw = b"\x01\x01"
    for c in cues:
        r, g, b = c.color
        if c.loop_end_ms is None:
            raw += _entry("CUE", b"\x00" + bytes([c.index])
                          + struct.pack(">I", c.position_ms)
                          + b"\x00" + bytes((r, g, b)) + b"\x00\x00"
                          + c.name.encode("utf-8") + b"\0")
        else:
            raw += _entry("LOOP", b"\x00" + bytes([c.index])
                          + struct.pack(">II", c.position_ms, c.loop_end_ms)
                          + b"\xff\xff\xff\xff"
                          + b"\x00" + bytes((r, g, b))
                          + b"\x00\x00"
                          + c.name.encode("utf-8") + b"\0")
    raw += _entry("COLOR", b"\x00" + bytes(track_color))
    return b"\x01\x01" + base64.b64encode(raw) + b"\0"


def encode_beatgrid(grid):
    """Inverse of decode_beatgrid.

    Every marker but the last stores an integer beat count to the next one, so a
    grid whose markers aren't a whole number of beats apart is rounded here. That
    is lossy by construction — it is how Serato stores a grid.
    """
    g = sorted(grid)
    if not g:
        return b""
    out = b"\x01\x00" + struct.pack(">I", len(g))
    for i, (pos, bpm) in enumerate(g):
        if i == len(g) - 1:
            out += struct.pack(">ff", pos, bpm)
        else:
            span = g[i + 1][0] - pos
            out += struct.pack(">fI", pos, max(1, int(round(bpm * span / 60.0))))
    return out + b"\x00"


def encode_autotags(bpm, gain=0.0):
    """`Serato Autotags`: version(2) then three null-terminated ASCII decimals.

    Optional — Serato re-analyses without it — but writing it means the BPM column
    is populated the moment the track appears instead of after a scan.
    """
    return b"\x01\x01" + b"".join(f"{v:.2f}".encode("ascii") + b"\0"
                                  for v in (bpm, gain, gain))


# ------------------------------------------------------------------ ID3 writing


def geob(description, payload):
    """Inverse of geobs(): enc(1) + mime\\0 + filename\\0 + description\\0 + payload."""
    return (b"\x00" + b"application/octet-stream\0" + b"\0"
            + description.encode("latin1") + b"\0" + payload)


def text_frame(s):
    return b"\x03" + s.encode("utf-8") + b"\0"  # \x03 = UTF-8


def _synchsafe_bytes(n):
    return bytes(((n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F))


def build_id3(frames):
    """Serialize [(frame_id, body)] as an ID3v2.4 tag.

    v2.4 sizes are synchsafe both in the header and in every frame — id3_frames()
    reads them back that way, and getting it wrong walks off into garbage rather
    than erroring.
    """
    body = b"".join(f.encode("latin1")[:4].ljust(4, b" ")
                    + _synchsafe_bytes(len(b)) + b"\0\0" + b
                    for f, b in frames)
    return b"ID3\x04\x00\x00" + _synchsafe_bytes(len(body)) + body


# Tags this tool owns. Everything else in the file is carried through untouched.
SERATO_TAGS = ("Serato Markers2", "Serato BeatGrid", "Serato Autotags")


def serato_frames(track):
    """The GEOB and text frames representing `track`'s cues, grid and BPM."""
    frames = []
    if track.cues:
        frames.append(("GEOB", geob("Serato Markers2", encode_markers2(track.cues))))
    if track.grid:
        frames.append(("GEOB", geob("Serato BeatGrid", encode_beatgrid(track.grid))))
        bpm = track.grid[0][1]
        frames.append(("GEOB", geob("Serato Autotags", encode_autotags(bpm))))
        frames.append(("TBPM", text_frame(f"{bpm:.2f}")))
    if track.key:
        frames.append(("TKEY", text_frame(track.key)))
    return frames


def _replaced_frames(old, new):
    """`old` with our tags dropped, then `new` appended — foreign frames survive."""
    replacing = {f for f, _ in new}
    kept = []
    for fid, body in old:
        if fid in replacing and fid != "GEOB":
            continue
        if fid == "GEOB":
            desc = next(iter(geobs([(fid, body)])), None)
            if desc in SERATO_TAGS:
                continue
        kept.append((fid, body))
    return kept + new


def _splice_chunk(buf, off, tag, fmt, cid):
    """Replace (or append) the embedded ID3 chunk in a RIFF/AIFF file.

    Both the chunk's own size field and the outer RIFF/FORM size have to move with
    it, and chunks are word-aligned — a stale size here makes the file unplayable,
    not just untagged.
    """
    chunk = cid + struct.pack(fmt, len(tag)) + tag + (b"\0" if len(tag) & 1 else b"")
    if off is None:
        new = buf + (b"\0" if len(buf) & 1 else b"") + chunk
    else:
        n = struct.unpack(fmt, buf[off - 4:off])[0]
        new = buf[:off - 8] + chunk + buf[off + n + (n & 1):]
    return new[:4] + struct.pack(fmt, len(new) - 8) + new[8:]


def splice_id3(buf, off, tag):
    """`buf` with the ID3 tag at `off` replaced by `tag` (off None = none present)."""
    if buf[:4] == b"RIFF":
        return _splice_chunk(buf, off, tag, "<I", b"id3 ")
    if buf[:4] == b"FORM":
        return _splice_chunk(buf, off, tag, ">I", b"ID3 ")
    # mp3: the tag is simply the head of the file
    return tag + buf[(10 + _synchsafe(buf[6:10])) if off is not None else 0:]


def taggable(path):
    """Can an ID3 tag be written into this file? Reads the 4-byte magic, not the file.

    m4a/mp4 and friends have no ID3 container — the pre-flight has to answer this for
    every track in a library, so it must not pull whole files off disk to do it.
    """
    with open(path, "rb") as f:
        magic = f.read(4)
    return magic[:3] == b"ID3" or magic in (b"RIFF", b"FORM")


def write_tags(path, track, backup=True):
    """Write `track`'s cues and beatgrid into the audio file. Returns False if skipped.

    A `.bak` is made beside the file first, but only if there isn't one already:
    a second run must not overwrite the pristine original with a tagged copy.
    """
    p = Path(path)
    buf = p.read_bytes()
    if not (buf[:3] == b"ID3" or buf[:4] in (b"RIFF", b"FORM")):
        return False  # m4a/mp4 and friends: no ID3 container to write into
    off = find_id3(buf)
    new = splice_id3(buf, off, build_id3(
        _replaced_frames(id3_frames(buf, off) if off is not None else [],
                         serato_frames(track))))
    if backup:
        bak = p.with_name(p.name + ".bak")
        if not bak.exists():
            shutil.copy2(p, bak)
    p.write_bytes(new)
    return True


# ------------------------------------------------------------------- settings
#
# Two modes: "default" uses the constants below and ignores whatever paths are
# stored; "custom" uses the stored ones. The custom paths are kept either way, so
# toggling back to custom restores what the user picked rather than forgetting it.

DEFAULT_SERATO = Path.home() / "Music/_Serato_"
DEFAULT_OUTPUT = Path.home() / "Music/rekordbox.xml"
CONFIG = Path.home() / ".config/serato2rekordbox.json"


def load_settings():
    """{mode, serato, output, direction} from CONFIG, falling back to the defaults.

    `direction` is "s2r" or "r2s"; the two paths keep their meaning either way, the
    Serato folder and the rekordbox XML just swap which one is the source.
    """
    s = {"mode": "default", "serato": str(DEFAULT_SERATO), "output": str(DEFAULT_OUTPUT),
         "direction": "s2r"}
    try:
        stored = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        # ponytail: a missing or unreadable config just means defaults — never a
        # reason to stop someone converting their library.
        return s
    if isinstance(stored, dict):
        s.update({k: v for k, v in stored.items() if k in s and isinstance(v, str)})
    if s["mode"] not in ("default", "custom"):
        s["mode"] = "default"
    if s["direction"] not in ("s2r", "r2s"):
        s["direction"] = "s2r"
    return s


def save_settings(s):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(s, indent=1))


def paths(s):
    """(serato_dir, output_xml) for a settings dict, as Paths."""
    if s["mode"] == "default":
        return DEFAULT_SERATO, DEFAULT_OUTPUT
    return Path(s["serato"]).expanduser(), Path(s["output"]).expanduser()


# ------------------------------------------------------------------------ CLI


def parse_selection(text, n):
    """'1,3,7-9' -> [0, 2, 6, 7, 8]. Blank or 'all' means every crate."""
    text = text.strip().lower()
    if text in ("", "all"):
        return list(range(n))
    picked = set()
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        lo, hi = int(lo), int(hi or lo)
        if not 1 <= lo <= hi <= n:
            raise ValueError(f"out of range: {part.strip()}")
        picked.update(range(lo - 1, hi))
    return sorted(picked)


def pick_crates(crates):
    """Show the crates with their track counts, return the ones the user picked."""
    names = [" / ".join(c.parts) for c in crates]
    w = min(max((len(n) for n in names), default=0), 50)
    for i, (name, c) in enumerate(zip(names, crates), 1):
        # ponytail: raw crate entries, no disk access — the summary line below
        # reports how many turned out missing/unreadable.
        print(f"{i:>3}  {name:<{w}}  {len(c.paths):>5}", file=sys.stderr)
    total = sum(len(c.paths) for c in crates)
    print(f"\n{total} entries in {len(crates)} crates", file=sys.stderr)

    while True:
        # the prompt goes to stderr too: stdout may be the XML itself (-o -)
        print("select (e.g. 1,3,7-9 / blank = all): ", end="", file=sys.stderr, flush=True)
        try:
            sel = parse_selection(input(), len(crates))
        except ValueError as e:
            print(e, file=sys.stderr)
            continue
        except (EOFError, KeyboardInterrupt):
            sys.exit("\ncancelled")
        return [crates[i] for i in sel]


def list_crates(serato_dir):
    """[(name_parts, [track paths])] for every crate. Cheap — small files only."""
    subcrates = Path(serato_dir) / "Subcrates"
    if not subcrates.is_dir():
        raise FileNotFoundError(f"no Subcrates directory under {serato_dir}")
    return [Crate(crate_name(f.stem), crate_tracks(f))
            for f in sorted(subcrates.glob("*.crate"))]


def load_or_empty(out):
    """(tracks, playlists) to merge into: the existing XML at `out`, or empty dicts.

    `out` is a path or an already-open stream; only a path that exists can be
    merged into, so writing to stdout or a new file still starts from nothing.
    """
    if not isinstance(out, (str, os.PathLike)) or not os.path.exists(out):
        return {}, {}
    try:
        return parse_xml(out)
    except ET.ParseError as e:
        # Never quietly overwrite a file we failed to understand.
        raise ValueError(f"{out} isn't a readable rekordbox XML ({e}). "
                         "Move it aside to start a fresh one.") from e


def convert(crates, out, progress=None):
    """Read the tracks in `crates`, merge them into the XML at `out`, return the counts.

    Tracks and playlists already in `out` that this run doesn't touch are carried
    over untouched; the previous file is copied to `<out>.bak` first. Prints
    nothing — the GUI needs that, and the caller owns crate discovery (see
    list_crates) so it can filter before the expensive read.
    """
    wanted = list(dict.fromkeys(p for c in crates for p in c.paths))  # dedupe, keep order

    new_tracks, missing, unreadable = [], 0, 0
    for done, path in enumerate(wanted):
        if progress:
            progress(done, len(wanted))
        if not os.path.exists(path):
            missing += 1
            continue
        t = read_track(path)
        if t is None:
            unreadable += 1
            continue
        new_tracks.append(t)

    tracks, playlists = load_or_empty(out)
    merged = bool(tracks or playlists)
    if merged:
        shutil.copy2(out, f"{out}.bak")
    elif isinstance(out, (str, os.PathLike)):
        # a custom output folder may not exist yet — writing would just traceback
        Path(out).parent.mkdir(parents=True, exist_ok=True)
    merge(tracks, playlists, new_tracks, crates)
    build_xml(tracks, playlists).write(out, encoding="UTF-8", xml_declaration=True)

    return {"tracks": len(new_tracks),
            "cued": sum(1 for t in new_tracks if t.cues),
            "gridded": sum(1 for t in new_tracks if t.grid),
            "playlists": len(crates),
            "missing": missing,
            "unreadable": unreadable,
            "merged": merged,
            "total_tracks": len(tracks),
            "total_playlists": len(playlists)}


def list_rekordbox_crates(xml_path):
    """[Crate] for every playlist in a rekordbox XML. The mirror of list_crates()."""
    if not os.path.exists(xml_path):
        raise FileNotFoundError(f"no rekordbox XML at {xml_path}")
    try:
        _, playlists = parse_xml(xml_path)
    except ET.ParseError as e:
        raise ValueError(f"{xml_path} isn't a readable rekordbox XML ({e}). "
                         "Export it again from rekordbox (File > Export Collection).") from e
    return [Crate(list(parts), paths) for parts, paths in playlists.items()]


def rekordbox_convert(xml_path, serato_dir, crates, progress=None, dry_run=True):
    """Write the tracks and playlists of `crates` into a Serato library.

    Two writes per run: Serato tags embedded in each audio file, and one .crate per
    playlist. The Serato `database V2` is deliberately left alone — Serato rebuilds
    it by scanning the paths in the crates, and a bad write there would take out the
    user's whole library rather than just this import.

    `dry_run=True` (the default) walks every file and reports exactly what a real
    run would do without touching anything. The pre-flight summary the app shows
    comes from this same code path, so it can't drift from what actually happens.
    """
    elements, _ = parse_xml(xml_path)
    notes = {"memory_promoted": 0, "memory_dropped": 0}
    wanted = list(dict.fromkeys(p for c in crates for p in c.paths))

    tagged = missing = unreadable = skipped = backed_up = cued = gridded = 0
    for done, path in enumerate(wanted):
        if progress:
            progress(done, len(wanted))
        el = elements.get(path)
        if el is None or not os.path.exists(path):
            missing += 1
            continue
        t = track_from_element(el, notes)
        cued += bool(t.cues)
        gridded += bool(t.grid)
        bak = Path(path).with_name(Path(path).name + ".bak")
        fresh_backup = not bak.exists()  # write_tags only backs up when there isn't one
        try:
            if not (taggable(path) if dry_run else write_tags(path, t)):
                skipped += 1
                continue
        except OSError:
            unreadable += 1
            continue
        backed_up += fresh_backup
        tagged += 1

    subcrates = Path(serato_dir) / "Subcrates"
    written = 0
    for c in crates:
        paths = [p for p in c.paths if p in elements]
        if not paths:
            continue
        written += 1
        if dry_run:
            continue
        subcrates.mkdir(parents=True, exist_ok=True)
        f = subcrates / f"{crate_stem(c.parts)}.crate"
        if f.exists():  # never clobber a crate the user already had
            bak = f.with_name(f.name + ".bak")
            if not bak.exists():
                shutil.copy2(f, bak)
        f.write_bytes(build_crate(paths))

    return {"tracks": tagged, "cued": cued, "gridded": gridded, "playlists": written,
            "missing": missing, "unreadable": unreadable, "skipped": skipped,
            "backed_up": backed_up, "dry_run": dry_run,
            "memory_promoted": notes["memory_promoted"],
            "memory_dropped": notes["memory_dropped"]}


# ------------------------------------------------------------- text export
#
# A plain-text tracklist of a crate or playlist, for people who don't have Serato or
# rekordbox open: another DJ, a client, a venue. It runs on the same Track IR as the
# conversions, so one renderer serves both libraries — only the loader (where a
# path's metadata comes from) differs.

_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def format_duration(seconds):
    """225 -> '3:45', 7500 -> '2:05:00'. Empty when the length is unknown."""
    if not seconds or seconds < 0:
        return ""
    h, rem = divmod(int(round(seconds)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_total(seconds):
    """7500 -> '2h 05m', 1500 -> '25m' — a whole-set length, so minutes are enough."""
    h, m = divmod(max(1, int(round(seconds / 60))), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _one_line(s):
    return " ".join(_clean(s).split())


def track_title(t):
    """'Artist - Title', falling back to whatever the file knows about itself."""
    name, artist = _one_line(t.name), _one_line(t.artist)
    if name and artist:
        return f"{artist} - {name}"
    return name or artist or Path(t.location).stem


def track_details(t):
    """'128 BPM · 8A · 3:45', leaving out whatever isn't known."""
    bits = []
    if t.grid:
        bits.append(f"{t.grid[0][1]:.0f} BPM")
    if t.key:
        bits.append(_one_line(t.key))
    if t.duration:
        bits.append(format_duration(t.duration))
    return " \u00b7 ".join(bits)


def render_text(title, tracks, detailed=True):
    """One crate as text. `detailed=False` is just the numbered 'Artist - Title' list."""
    count = f"{len(tracks)} track{'' if len(tracks) == 1 else 's'}"
    lengths = [t.duration for t in tracks if t.duration]
    if detailed and lengths:
        # "~" when some tracks (m4a, missing files) have no length: a total that is
        # quietly too short would be worse than one marked as approximate.
        count += f" \u00b7 {'~' if len(lengths) < len(tracks) else ''}{format_total(sum(lengths))}"

    lines = [title, "=" * len(title), count, ""]
    width = len(str(len(tracks)))
    for i, t in enumerate(tracks, 1):
        line = f"{i:>{width}}. {track_title(t)}"
        extra = track_details(t) if detailed else ""
        lines.append(f"{line}  [{extra}]" if extra else line)
    return "\n".join(lines) + "\n"


def text_filename(parts, n=1):
    """['GIGS', 'wedding 23/5'] -> 'GIGS - wedding 23-5.txt'. `n` > 1 adds ' (n)'."""
    name = _UNSAFE_FILENAME.sub("-", " - ".join(parts)).strip(" .")[:80].strip(" .")
    return f"{name or 'crate'}{f' ({n})' if n > 1 else ''}.txt"


def serato_loader():
    """path -> Track read from the audio file's own tags, or None if it can't be read."""
    def load(path):
        return read_track(path) if os.path.exists(path) else None
    return load


def rekordbox_loader(xml_path):
    """path -> Track from the XML's own <TRACK>, or None if the XML doesn't list it.

    Nothing is read from disk: rekordbox keeps title, artist, BPM and key in the XML.
    """
    elements, _ = parse_xml(xml_path)

    def load(path):
        el = elements.get(path)
        return track_from_element(el) if el is not None else None
    return load


def export_text(crates, dest, load, detailed=True, combined=False, progress=None):
    """Write `crates` as plain-text tracklists and return the counts.

    `dest` is a folder (one .txt per crate), or with `combined` a single file that
    holds every crate. "-" writes the combined text to stdout. A track `load` can't
    find is still listed — the crate says it is there — by its file name, and counted
    in `missing`. Existing files at the destination are overwritten: re-exporting a
    crate is how you refresh its list.
    """
    wanted = list(dict.fromkeys(p for c in crates for p in c.paths))
    found = {}
    for done, path in enumerate(wanted):
        if progress:
            progress(done, len(wanted))
        found[path] = load(path)

    sections = []
    for c in crates:
        tracks = [found[p] if found[p] is not None else Track(location=p, name=Path(p).stem)
                  for p in c.paths]
        sections.append((c, render_text(" / ".join(c.parts), tracks, detailed)))

    files = []
    if dest == "-":
        sys.stdout.buffer.write("\n".join(text for _, text in sections).encode("utf-8"))
    elif combined:
        out = Path(dest)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(text for _, text in sections), encoding="utf-8")
        files.append(str(out))
    else:
        folder = Path(dest)
        folder.mkdir(parents=True, exist_ok=True)
        used = set()
        for c, text in sections:
            n = 1
            while text_filename(c.parts, n).lower() in used:  # two crates, one filename
                n += 1
            name = text_filename(c.parts, n)
            used.add(name.lower())
            (folder / name).write_text(text, encoding="utf-8")
            files.append(str(folder / name))

    return {"playlists": len(crates),
            "tracks": sum(len(c.paths) for c in crates),
            "missing": sum(1 for t in found.values() if t is None),
            "files": files}


def main_export_txt(args, serato_dir, xml_path):
    """Print a readable tracklist of the chosen crates, from either library."""
    try:
        if args.rekordbox:
            crates, load = list_rekordbox_crates(xml_path), rekordbox_loader(xml_path)
        else:
            crates, load = list_crates(serato_dir), serato_loader()
    except (FileNotFoundError, ValueError) as e:
        sys.exit(str(e))
    if not args.all and sys.stdin.isatty():
        crates = pick_crates(crates)

    try:
        s = export_text(crates, args.export_txt, load, detailed=not args.simple,
                        combined=args.combined)
    except OSError as e:
        sys.exit(f"couldn't write {args.export_txt}: {e}")
    where = "stdout" if args.export_txt == "-" else args.export_txt
    print(f"{s['playlists']} tracklists ({s['tracks']} tracks, {s['missing']} not found) "
          f"written to {where}", file=sys.stderr)


def main_to_serato(args, serato_dir, output):
    """The reverse direction: rekordbox XML in, Serato crates and tagged files out.

    Always dry-runs first and says what it is about to do — this is the direction
    that rewrites the user's audio files.
    """
    try:
        crates = list_rekordbox_crates(output)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(str(e))
    if not args.all and sys.stdin.isatty():
        crates = pick_crates(crates)

    pre = rekordbox_convert(output, serato_dir, crates, dry_run=True)
    print(f"would tag {pre['tracks']} tracks and write {pre['playlists']} crates "
          f"into {serato_dir}", file=sys.stderr)
    for key, label in (("missing", "missing"), ("unreadable", "unreadable"),
                       ("skipped", "not taggable"),
                       ("memory_promoted", "cues/loops moved into free hot cue slots"),
                       ("memory_dropped", "cues/loops dropped, all 8 slots full")):
        if pre[key]:
            print(f"  {pre[key]} {label}", file=sys.stderr)
    if args.dry_run:
        return
    if sys.stdin.isatty():
        print("This rewrites those audio files (a .bak is kept). Continue? [y/N] ",
              end="", file=sys.stderr, flush=True)
        try:
            if input().strip().lower() not in ("y", "yes"):
                sys.exit("cancelled")
        except (EOFError, KeyboardInterrupt):
            sys.exit("\ncancelled")

    s = rekordbox_convert(output, serato_dir, crates, dry_run=False)
    print(f"tagged {s['tracks']} tracks, wrote {s['playlists']} crates to {serato_dir} "
          f"({s['backed_up']} originals backed up)", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    settings = load_settings()
    serato_default, output_default = paths(settings)
    ap.add_argument("serato_dir", nargs="?", help=f"Serato folder (default: {serato_default})")
    ap.add_argument("-o", "--output", help=f"output XML, - for stdout (default: {output_default})")
    ap.add_argument("-a", "--all", action="store_true",
                    help="convert every crate without asking")
    ap.add_argument("--save", action="store_true",
                    help=f"remember these paths as your custom ones in {CONFIG}")
    ap.add_argument("--to-serato", action="store_true",
                    help="reverse: read the rekordbox XML and write crates + cues "
                         "into the Serato library (rewrites your audio files)")
    ap.add_argument("-n", "--dry-run", action="store_true",
                    help="with --to-serato, report what would be written and stop")
    ap.add_argument("--export-txt", metavar="DEST",
                    help="write a readable tracklist (.txt) of the chosen crates instead of "
                         "converting: DEST is a folder (one file per crate), or a file with "
                         "--combined, or - for stdout")
    ap.add_argument("--rekordbox", action="store_true",
                    help="with --export-txt, read the playlists from the rekordbox XML "
                         "(-o) instead of the Serato library")
    ap.add_argument("--simple", action="store_true",
                    help="with --export-txt, list only 'Artist - Title' (no BPM, key or length)")
    ap.add_argument("--combined", action="store_true",
                    help="with --export-txt, put every crate in the one file DEST")
    args = ap.parse_args()

    serato_dir = args.serato_dir or str(serato_default)
    output = args.output or str(output_default)
    if args.save:
        save_settings({"mode": "custom", "serato": serato_dir,
                       "output": settings["output"] if output == "-" else output})

    if args.export_txt:
        return main_export_txt(args, serato_dir, output)

    if args.to_serato:
        return main_to_serato(args, serato_dir, output)

    try:
        crates = list_crates(serato_dir)
    except FileNotFoundError as e:
        sys.exit(str(e))
    # ponytail: no tty means piped/scripted — convert everything rather than hang on input()
    if not args.all and sys.stdin.isatty():
        crates = pick_crates(crates)

    out = sys.stdout.buffer if output == "-" else output
    try:
        s = convert(crates, out)
    except ValueError as e:
        sys.exit(str(e))
    print(f"{s['tracks']} tracks ({s['cued']} with cues, {s['gridded']} with beatgrids), "
          f"{s['playlists']} playlists, {s['missing']} missing, {s['unreadable']} unreadable",
          file=sys.stderr)
    if s["merged"]:
        print(f"merged into {output} ({s['total_tracks']} tracks, "
              f"{s['total_playlists']} playlists in total; previous version saved as "
              f"{output}.bak)", file=sys.stderr)
    elif output != "-":
        print(f"written to {output}", file=sys.stderr)


if __name__ == "__main__":
    main()
