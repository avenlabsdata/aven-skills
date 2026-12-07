"""Files that will not open, truncated files and byte-identical copies. Part of the full check; `--quick` runs only
the duplicate search, which costs nothing.

    media       every video and audio file is opened with ffprobe: it must have a stream of its kind, a duration above
                zero, HEAD_FRAMES frames that decode at its start, and readable data in its last EDGE_SECONDS (the whole
                file is decoded with full=True). Two ffprobe calls per file, about 25 ms a clip on 16 cores (4 to 5
                minutes per 10,000, measured on two real deliveries), whatever the clip size.
    other files a signature at the head and, where the format has one, at the tail (parquet, mcap, png, zip, pdf...),
                which is what a cut-off upload breaks; json, jsonl and csv are parsed.
    duplicates  files with the same size and the same S3 ETag (content hash for a local folder).

Above MEDIA_LIMIT clips or OTHER_LIMIT other files an even sample is checked and the report says so; every=True
(`--all-files`) lifts both limits.

Not found here: damage in the middle of a clip (only full=True reads it), the same footage re-encoded or trimmed, and
identical content uploaded with different multipart part sizes (the ETags differ).
"""
import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common as c
import s3fast

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".mxf", ".webm", ".avi", ".m4v"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}
HEAD_FRAMES = 8     # frames decoded at the start of every clip
EDGE_SECONDS = 2    # how much of the end is read
THREADS = 32
MEDIA_LIMIT, OTHER_LIMIT = 20000, 50000  # about 10 minutes of clips; beyond that an even sample unless --all-files
MAX_PARSE = 5 * 1024 * 1024       # jsonl and csv are parsed this far
MAX_JSON = 50 * 1024 * 1024       # a json file is parsed whole, up to this size
DUP_MIN_BYTES = 1024 * 1024       # small non-media files (sidecars) are often identical on purpose
# extension -> (bytes the file starts with, bytes that must appear in its last N bytes, N)
SIGNATURES = {
    ".parquet": (b"PAR1", b"PAR1", 4),
    ".mcap": (b"\x89MCAP0\r\n", b"\x89MCAP0\r\n", 8),
    ".png": (b"\x89PNG\r\n\x1a\n", b"IEND", 12),
    ".jpg": (b"\xff\xd8", None, 0), ".jpeg": (b"\xff\xd8", None, 0),
    ".zip": (b"PK", b"PK\x05\x06", 66000), ".npz": (b"PK", b"PK\x05\x06", 66000),
    ".gz": (b"\x1f\x8b", None, 0), ".tgz": (b"\x1f\x8b", None, 0),
    ".h5": (b"\x89HDF\r\n\x1a\n", None, 0), ".hdf5": (b"\x89HDF\r\n\x1a\n", None, 0),
    ".npy": (b"\x93NUMPY", None, 0),
    ".pdf": (b"%PDF", b"%%EOF", 1024),
}
PARSED = {".json", ".jsonl", ".csv", ".tsv"}
# ffprobe messages that mean the data is cut off or unreadable; anything else it prints is only reported for review
BROKEN = ("partial file", "moov atom not found", "invalid data found", "invalid nal unit size", "truncat", "end of file", "error splitting the input")


def _read(target, rel, head=None, tail=None):
    """The first `head` bytes, the last `tail` bytes, or the whole file; None when unreadable."""
    if target.startswith("s3://"):
        bucket, prefix = c.split_uri(target)
        return s3fast.tail(bucket, prefix + rel, tail) if tail else s3fast.get(bucket, prefix + rel, head)
    try:
        with open(Path(target) / rel, "rb") as f:
            if tail:
                f.seek(max(0, (Path(target) / rel).stat().st_size - tail))
                return f.read()
            return f.read(head) if head else f.read()
    except OSError:
        return None


def _ffprobe(url, extra, timeout):
    """(parsed json or None, stderr). None means ffprobe failed or timed out."""
    try:
        r = c.run(["ffprobe", "-v", "error", *extra, "-of", "json", url], timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "timed out"
    if r.returncode != 0:
        return None, r.stderr
    try:
        return json.loads(r.stdout or "{}"), r.stderr
    except ValueError:
        return None, r.stderr


def _last(stderr):
    lines = [x.strip() for x in stderr.splitlines() if x.strip()]
    return (lines[-1].split("] ", 1)[-1] if lines else "no message")[:160]


def media(target, rel, kind, full=False):
    """Open one video or audio file. Returns (level or None, message, tags): BLOCK when it will not play through its
    start and end, REVIEW when ffprobe complained but frames decoded."""
    if target.startswith("s3://"):
        bucket, prefix = c.split_uri(target)
        url = s3fast.presign(bucket, prefix + rel)
    else:
        url = str(Path(target) / rel)
    timeout = 3600 if full else 240
    d, err = _ffprobe(url, ["-count_frames"] + ([] if full else ["-read_intervals", f"%+#{HEAD_FRAMES}"]) +
                      ["-show_entries", "format=duration:format_tags:stream=codec_type,duration,nb_read_frames:stream_tags"], timeout)
    if d is None:
        return ("REVIEW", "not checked, ffprobe timed out", {}) if err == "timed out" else ("BLOCK", f"cannot be opened ({_last(err)})", {})
    tags = dict(d.get("format", {}).get("tags", {}))
    for s in d.get("streams", []):
        tags.update(s.get("tags", {}))
    streams = [s for s in d.get("streams", []) if s.get("codec_type") == kind]
    if not streams:
        return "BLOCK", f"has no {kind} stream", tags
    try:
        dur = float(streams[0].get("duration") or d.get("format", {}).get("duration") or 0)
    except ValueError:
        dur = 0
    if dur <= 0:
        return "BLOCK", "has no duration", tags
    if not str(streams[0].get("nb_read_frames", "")).isdigit() or int(streams[0]["nb_read_frames"]) == 0:
        return "BLOCK", "no frames decode" + ("" if full else " at the start"), tags
    noise = err
    if not full and dur > 2 * EDGE_SECONDS:
        # the end is only read, not decoded: decoding from the last keyframe of every clip is what made this slow
        t, err2 = _ffprobe(url, ["-count_packets", "-select_streams", f"{kind[0]}:0", "-read_intervals", f"{dur - EDGE_SECONDS:.3f}%", "-show_entries", "stream=nb_read_packets"], timeout)
        if t is None:
            return ("REVIEW", "end not checked, ffprobe timed out", tags) if err2 == "timed out" else ("BLOCK", f"the end cannot be read ({_last(err2)})", tags)
        n = (t.get("streams") or [{}])[0].get("nb_read_packets", "")
        if not str(n).isdigit() or int(n) == 0:
            return "BLOCK", f"no data in the last {EDGE_SECONDS} s (cut off?)", tags
        noise += err2
    if any(b in noise.lower() for b in BROKEN):
        return "BLOCK", f"is cut off or damaged ({_last(noise)})", tags
    if noise.strip():
        return "REVIEW", f"decodes, with ffprobe errors ({_last(noise)})", tags
    return None, "", tags


def other(target, rel, size):
    """Signature or parse check of one non-media file. Returns (level or None, message)."""
    ext = Path(rel).suffix.lower()
    if ext in SIGNATURES:
        head, tail, window = SIGNATURES[ext]
        got = _read(target, rel, head=len(head))
        if got is None:
            return "REVIEW", "could not be read"
        if not got.startswith(head):
            return "BLOCK", f"is not a {ext} file (wrong first bytes)"
        if tail:
            end = _read(target, rel, tail=min(window, size))
            if end is None:
                return "REVIEW", "could not be read"
            if tail not in end:
                return "BLOCK", f"{ext} file has no end marker (cut off?)"
        return None, ""
    whole = ext == ".json"
    if whole and size > MAX_JSON:
        return "REVIEW", f"larger than {MAX_JSON // 2**20} MB, not parsed"
    data = _read(target, rel, head=None if whole else MAX_PARSE)
    if data is None:
        return "REVIEW", "could not be read"
    if whole:
        try:
            json.loads(data)
        except ValueError as e:
            return "BLOCK", f"is not valid JSON ({str(e)[:80]})"
        return None, ""
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > MAX_PARSE and lines:
        lines = lines[:-1]  # the read stopped mid-line
    if ext == ".jsonl":
        for n, line in enumerate(lines, 1):
            if line.strip():
                try:
                    json.loads(line)
                except ValueError:
                    return "BLOCK", f"line {n} is not valid JSON"
        return None, ""
    try:
        rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter="\t" if ext == ".tsv" else ","))
    except csv.Error as e:
        return "BLOCK", f"cannot be parsed ({str(e)[:80]})"
    ragged = [n for n, r in enumerate(rows[1:], 2) if r and len(r) != len(rows[0])]
    if ragged:
        return "REVIEW", f"{len(ragged)} rows have a different number of fields than the header (first: line {ragged[0]})"
    return None, ""


def duplicates(target, files):
    """Groups of byte-identical files, as lists of paths; None when it could not be determined (no ETags)."""
    media_ext = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT
    by_size = defaultdict(list)
    for rel, size in files:
        if size and (Path(rel).suffix.lower() in media_ext or size >= DUP_MIN_BYTES):
            by_size[size].append(rel)
    groups = defaultdict(list)
    staged = target.startswith("s3://")
    if staged and not s3fast.ETAGS:
        return None
    prefix = c.split_uri(target)[1] if staged else ""
    for size, rels in by_size.items():
        if len(rels) < 2:
            continue
        for rel in rels:
            if staged:
                mark = s3fast.ETAGS.get(prefix + rel)
            else:
                h = hashlib.md5()
                with open(Path(target) / rel, "rb") as f:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        h.update(block)
                mark = h.hexdigest()
            if mark:
                groups[(size, mark)].append(rel)
    return sorted(sorted(g) for g in groups.values() if len(g) > 1)


def _even(items, n):
    return items if len(items) <= n else [items[int(i * len(items) / n)] for i in range(n)]


def run_all(target, files, full=False, every=False):
    """Check every file (an even sample above the limits unless `every`). Returns (findings, tags, info): findings is {(level, message): [paths]}, tags {path: container
    tags} for the leak scan, info the counts for the receipt."""
    findings, tags = defaultdict(list), {}
    have_ffprobe = shutil.which("ffprobe") is not None
    jobs = []
    for rel, size in files:
        ext = Path(rel).suffix.lower()
        if not size:
            continue  # zero-byte files are reported by the contents check
        if ext in VIDEO_EXT or ext in AUDIO_EXT:
            if have_ffprobe:
                jobs.append(("media", rel, "video" if ext in VIDEO_EXT else "audio"))
        elif ext in SIGNATURES or ext in PARSED:
            jobs.append(("other", rel, size))
    clips, rest = [j for j in jobs if j[0] == "media"], [j for j in jobs if j[0] == "other"]
    skipped = sum(Path(p).suffix.lower() in VIDEO_EXT | AUDIO_EXT for p, s in files if s) - len(clips)
    totals = (len(clips), len(rest))
    if not every:
        clips, rest = _even(clips, MEDIA_LIMIT), _even(rest, OTHER_LIMIT)
    jobs, n_media = clips + rest, len(clips)

    def one(job):
        if job[0] == "media":
            return job, media(target, job[1], job[2], full)
        return job, other(target, job[1], job[2]) + ({},)

    done, last = 0, time.time()
    with ThreadPoolExecutor(THREADS) as pool:
        for job, (level, message, t) in pool.map(one, jobs):
            done += 1
            if t:
                tags[job[1]] = t
            if level:
                # group like messages: the detail in brackets differs per file
                findings[(level, message.split(" (")[0])].append(f"{job[1]}: {message}" if " (" in message else job[1])
            if time.time() - last > 30:
                last = time.time()
                print(f"  ... integrity: {done:,} of {len(jobs):,} files", file=sys.stderr, flush=True)
    info = {"media_checked": n_media, "media_total": totals[0], "media_not_checked": skipped, "other_files_checked": len(jobs) - n_media,
            "other_files_total": totals[1], "full_decode": full,
            "failed": sum(len(v) for (lv, _), v in findings.items() if lv == "BLOCK")}
    return findings, tags, info
