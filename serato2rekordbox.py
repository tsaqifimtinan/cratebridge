#!/usr/bin/env python3
"""Convert a Serato library (crates + GEOB tags) into a rekordbox-importable XML.

Stdlib only. See README notes in the repo plan for the verified byte layouts.

    python3 serato2rekordbox.py [serato_dir] [-o rekordbox.xml]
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
from pathlib import Path
from urllib.parse import quote, unquote

VERSION = "1.0.0"  # shown in the About window and in the app bundle's Info.plist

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
    """[(index, position_ms, (r,g,b), name)] from `Serato Markers2`.

    2-byte header, then base64 of: 2-byte header + repeating
    name\\0 + len(uint32 BE) + body. CUE body is
    pad(1) index(1) pos_ms(uint32 BE) pad(1) rgb(3) pad(2) name\\0.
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
            idx = body[1]
            pos = struct.unpack(">I", body[2:6])[0]
            rgb = (body[7], body[8], body[9])
            label = body[12:].split(b"\0")[0].decode("utf-8", "replace")
            cues.append((idx, pos, rgb, label))
    return sorted(cues)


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

    grid = decode_beatgrid(tags["Serato BeatGrid"]) if "Serato BeatGrid" in tags else []
    return {
        "location": str(p),
        "name": id3_text(frames, "TIT2") or p.stem,
        "artist": id3_text(frames, "TPE1"),
        "album": id3_text(frames, "TALB"),
        "genre": id3_text(frames, "TCON"),
        "key": id3_text(frames, "TKEY"),
        "kind": _KIND.get(p.suffix.lower(), "MP3 File"),
        "size": len(buf),
        "duration": duration,
        "samplerate": rate,
        "bitrate": bitrate,
        "grid": grid,
        "cues": decode_markers2(tags["Serato Markers2"]) if "Serato Markers2" in tags else [],
    }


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
    """A <TRACK> element for one read_track dict. TrackID is assigned at write time."""
    attrs = {
        "Name": _clean(t["name"]),
        "Artist": _clean(t["artist"]),
        "Album": _clean(t["album"]),
        "Genre": _clean(t["genre"]),
        "Kind": t["kind"],
        "Size": str(t["size"]),
        # Omitted rather than zeroed when unknown, so rekordbox fills them in
        # on analysis instead of trusting a bogus 0.
        "TotalTime": str(int(round(t["duration"]))) if t["duration"] else "",
        "SampleRate": str(t["samplerate"]) if t["samplerate"] else "",
        "BitRate": str(t["bitrate"]) if t["bitrate"] else "",
        "Tonality": _clean(t["key"]),
        "AverageBpm": f"{t['grid'][0][1]:.2f}" if t["grid"] else "",
        "Location": _location(t["location"]),
    }
    el = ET.Element("TRACK", {k: v for k, v in attrs.items() if v})

    for pos, bpm in t["grid"]:
        ET.SubElement(el, "TEMPO", Inizio=f"{pos:.3f}", Bpm=f"{bpm:.2f}",
                      Metro="4/4", Battito="1")

    for idx, ms, (r, g, b), label in t["cues"]:
        start = f"{ms / 1000.0:.3f}"  # Serato stores ms, rekordbox wants seconds
        ET.SubElement(el, "POSITION_MARK", Name=_clean(label), Type="0", Start=start,
                      Num=str(idx), Red=str(r), Green=str(g), Blue=str(b))
        # A memory cue alongside each hot cue, so CDJs can jump between them.
        ET.SubElement(el, "POSITION_MARK", Name=_clean(label), Type="0",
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


def merge(tracks, playlists, new_tracks, crates):
    """Fold this run's tracks and crates into `tracks`/`playlists`, in place.

    A track already in the collection is updated, not duplicated: the fields we
    generate win, anything else on the old element is kept. A crate converted in
    this run replaces its playlist wholesale; every other playlist is left alone.
    """
    for t in new_tracks:
        el = track_element(t)
        old = tracks.get(t["location"])
        if old is not None:
            merged = dict(old.attrib)
            merged.update(el.attrib)
            el.attrib = merged
        tracks[t["location"]] = el  # existing key keeps its position in the dict

    for parts, paths in crates:
        playlists[tuple(parts)] = list(paths)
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


# ------------------------------------------------------------------- settings
#
# Two modes: "default" uses the constants below and ignores whatever paths are
# stored; "custom" uses the stored ones. The custom paths are kept either way, so
# toggling back to custom restores what the user picked rather than forgetting it.

DEFAULT_SERATO = Path.home() / "Music/_Serato_"
DEFAULT_OUTPUT = Path.home() / "Music/rekordbox.xml"
CONFIG = Path.home() / ".config/serato2rekordbox.json"


def load_settings():
    """{mode, serato, output} from CONFIG, falling back to the defaults."""
    s = {"mode": "default", "serato": str(DEFAULT_SERATO), "output": str(DEFAULT_OUTPUT)}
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
    names = [" / ".join(parts) for parts, _ in crates]
    w = min(max((len(n) for n in names), default=0), 50)
    for i, (name, (_, paths)) in enumerate(zip(names, crates), 1):
        # ponytail: raw crate entries, no disk access — the summary line below
        # reports how many turned out missing/unreadable.
        print(f"{i:>3}  {name:<{w}}  {len(paths):>5}", file=sys.stderr)
    total = sum(len(paths) for _, paths in crates)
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
    return [(crate_name(f.stem), crate_tracks(f))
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
    wanted = list(dict.fromkeys(p for _, paths in crates for p in paths))  # dedupe, keep order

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
            "cued": sum(1 for t in new_tracks if t["cues"]),
            "gridded": sum(1 for t in new_tracks if t["grid"]),
            "playlists": len(crates),
            "missing": missing,
            "unreadable": unreadable,
            "merged": merged,
            "total_tracks": len(tracks),
            "total_playlists": len(playlists)}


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
    args = ap.parse_args()

    serato_dir = args.serato_dir or str(serato_default)
    output = args.output or str(output_default)
    if args.save:
        save_settings({"mode": "custom", "serato": serato_dir,
                       "output": settings["output"] if output == "-" else output})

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
