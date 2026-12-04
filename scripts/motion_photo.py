#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert a short clip into a Google Motion Photo (single JPEG with embedded video).

The output is one .jpg whose payload is:
    [JPEG cover frame with XMP APP1 segment] + [original video bytes, untouched]

Android galleries (Xiaomi/Huawei/OPPO), Google Photos, Windows Photos and
Synology Photos play it as a live photo.

CLI:
    python motion_photo.py <input.mp4> <output.jpg>
    python motion_photo.py <input.mp4> <output.jpg> --at 1.2 --quality 2
    python motion_photo.py --verify <output.jpg>
"""
import argparse
import os
import struct
import subprocess
import sys
import tempfile

XMP_NS = (
    'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
    'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
    'xmlns:Item="http://ns.google.com/photos/1.0/container/item/"'
)


def ensure_ffmpeg():
    """Fail fast with a readable message when ffmpeg/ffprobe are missing."""
    import shutil

    missing = [b for b in ("ffmpeg", "ffprobe") if shutil.which(b) is None]
    if missing:
        raise SystemExit(
            "missing required binaries: %s\n"
            "Install FFmpeg and make sure it is on PATH "
            "(Windows: winget install Gyan.FFmpeg / macOS: brew install ffmpeg / "
            "Debian: sudo apt install ffmpeg)" % ", ".join(missing)
        )


def probe_duration(video):
    """Return duration in seconds, or 0.0 when unreadable."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", video],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def build_xmp(video_len, ts_us):
    """Emit both legacy MicroVideo keys and the newer Container:Directory block.

    Writing both maximises device compatibility: older Android ROMs read
    GCamera:MicroVideoOffset, newer ones parse Container:Directory.
    """
    xml = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" %s '
        'GCamera:MotionPhoto="1" '
        'GCamera:MotionPhotoVersion="1" '
        'GCamera:MotionPhotoPresentationTimestampUs="%d" '
        'GCamera:MicroVideo="1" '
        'GCamera:MicroVideoVersion="1" '
        'GCamera:MicroVideoOffset="%d" '
        'GCamera:MicroVideoPresentationTimestampUs="%d">'
        '<Container:Directory><rdf:Seq>'
        '<rdf:li rdf:parseType="Resource">'
        '<Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0" Item:Padding="0"/>'
        '</rdf:li>'
        '<rdf:li rdf:parseType="Resource">'
        '<Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="%d" Item:Padding="0"/>'
        '</rdf:li>'
        '</rdf:Seq></Container:Directory>'
        '</rdf:Description></rdf:RDF></x:xmpmeta>'
        '<?xpacket end="w"?>'
    ) % (XMP_NS, ts_us, video_len, ts_us, video_len)
    return xml.encode("utf-8")


def insert_app1(jpg, xmp):
    """Insert the XMP packet as an APP1 segment right after SOI."""
    if not jpg.startswith(b"\xff\xd8"):
        raise ValueError("cover frame is not a JPEG")
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp
    if len(payload) + 2 > 0xFFFF:
        raise ValueError("XMP packet exceeds APP1 segment limit")
    seg = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return jpg[:2] + seg + jpg[2:]


def extract_cover(video, out_jpg, ts, quality=2, hwaccel=None):
    """Grab one frame at `ts`; fall back to the first frame on failure.

    `format=yuvj420p` is mandatory: mjpeg rejects limited-range 10-bit HEVC
    frames with "Non full-range YUV is non-standard".
    """
    base = ["ffmpeg", "-y", "-v", "error"]
    if hwaccel:
        base += ["-hwaccel", hwaccel]
    tail = ["-frames:v", "1", "-vf", "format=yuvj420p", "-q:v", str(quality), out_jpg]
    for seek in (["-ss", "%.3f" % ts], []):
        r = subprocess.run(base + seek + ["-i", video] + tail, capture_output=True)
        if r.returncode == 0 and os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 0:
            return ts if seek else 0.0
    raise RuntimeError("cover extraction failed: %s" % video)


def make_motion_photo(video, out_path, at=None, quality=2, hwaccel=None, duration=None):
    """Build the Motion Photo and return metadata about the result.

    Cover timestamp defaults to the clip midpoint, which for a 3-second live
    clip is exactly the shutter moment (1.5 s before/after).
    Pass `duration` when the caller already probed it, to avoid a second probe.
    """
    dur = duration if duration is not None else probe_duration(video)
    ts = at if at is not None else (min(1.5, dur / 2) if dur > 0 else 1.5)
    tmp = tempfile.mktemp(suffix=".jpg")
    try:
        used = extract_cover(video, tmp, ts, quality, hwaccel)
        cover = open(tmp, "rb").read()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    video_bytes = open(video, "rb").read()
    ts_us = int(round(used * 1_000_000))
    body = insert_app1(cover, build_xmp(len(video_bytes), ts_us))

    out_dir = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(body)
        f.write(video_bytes)

    return {
        "output": out_path,
        "duration": round(dur, 3),
        "cover_ts": round(used, 3),
        "cover_bytes": len(body),
        "video_bytes": len(video_bytes),
        "total_bytes": len(body) + len(video_bytes),
    }


def read_video_offset(path):
    """Return the byte length of the trailing video, or None if absent."""
    data = open(path, "rb").read()
    key = b'MicroVideoOffset="'
    i = data.find(key)
    if i < 0:
        return None
    j = data.find(b'"', i + len(key))
    try:
        return int(data[i + len(key):j])
    except ValueError:
        return None


def verify(path, source_video=None):
    """Structurally validate the file; optionally compare video bytes by hash."""
    import hashlib

    data = open(path, "rb").read()
    off = read_video_offset(path)
    result = {"file": path, "ok": False}
    if off is None:
        result["error"] = "no Motion Photo XMP found"
        return result
    if off <= 0 or off >= len(data):
        result["error"] = "offset out of range: %d" % off
        return result
    tail = data[len(data) - off:]
    result["video_bytes"] = len(tail)
    result["is_mp4"] = tail[4:8] == b"ftyp"
    result["ok"] = result["is_mp4"]
    if source_video:
        orig = open(source_video, "rb").read()
        result["lossless"] = hashlib.md5(tail).hexdigest() == hashlib.md5(orig).hexdigest()
        result["ok"] = result["ok"] and result["lossless"]
    return result


def main():
    ap = argparse.ArgumentParser(description="Build a Google Motion Photo from a short clip")
    ap.add_argument("input", nargs="?", help="source video (mp4/mov)")
    ap.add_argument("output", nargs="?", help="output .jpg path")
    ap.add_argument("--at", type=float, default=None, help="cover timestamp in seconds (default: midpoint)")
    ap.add_argument("--quality", type=int, default=2, help="mjpeg quality 1-31, lower is better (default 2)")
    ap.add_argument("--hwaccel", default=None, help="ffmpeg hwaccel, e.g. cuda / d3d11va (optional)")
    ap.add_argument("--verify", metavar="JPG", help="verify an existing motion photo instead of converting")
    ap.add_argument("--compare", metavar="VIDEO", help="with --verify, also hash-compare the embedded video")
    args = ap.parse_args()

    if args.verify:
        r = verify(args.verify, args.compare)
        for k, v in r.items():
            print("%-14s %s" % (k, v))
        sys.exit(0 if r["ok"] else 1)

    if not args.input or not args.output:
        ap.error("input and output are required unless --verify is used")

    ensure_ffmpeg()
    info = make_motion_photo(args.input, args.output, args.at, args.quality, args.hwaccel)
    print("output        %s" % info["output"])
    print("duration      %.3f s" % info["duration"])
    print("cover at      %.3f s" % info["cover_ts"])
    print("cover bytes   %d" % info["cover_bytes"])
    print("video bytes   %d" % info["video_bytes"])
    print("total         %.1f MB" % (info["total_bytes"] / 1024 / 1024))
    print("verify        %s" % ("OK" if verify(args.output, args.input)["ok"] else "FAILED"))


if __name__ == "__main__":
    main()
