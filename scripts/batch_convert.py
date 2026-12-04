#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Batch-convert live-photo source clips into Motion Photos.

Scans a DJI DCIM folder (or any folder of clips), keeps clips whose duration
falls inside the live-photo window, and writes one .jpg per clip.

CLI:
    python batch_convert.py --src "H:/DCIM/DJI_001" --out "D:/live"
    python batch_convert.py --src . --out ./live --dry-run
    python batch_convert.py --src . --out ./live --workers 8 --hwaccel cuda
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import motion_photo

VIDEO_EXT = (".mp4", ".mov", ".m4v")


def collect(src, min_dur, max_dur, workers=8):
    """Return [(path, duration)] for clips inside the live-photo window.

    Probing is parallelised: a full DJI card holds hundreds of clips and
    serial ffprobe calls dominate the runtime on slow SD cards.
    """
    paths = []
    for name in sorted(os.listdir(src)):
        if not name.lower().endswith(VIDEO_EXT):
            continue
        p = os.path.join(src, name)
        if os.path.isfile(p):
            paths.append(p)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        durs = list(ex.map(motion_photo.probe_duration, paths))
    return [(p, d) for p, d in zip(paths, durs) if min_dur <= d <= max_dur]


def convert_one(job):
    src, dst, hwaccel, quality, dur = job
    if os.path.exists(dst) and os.path.getsize(dst) > 1024:
        return src, "skip", 0, ""
    try:
        info = motion_photo.make_motion_photo(src, dst, quality=quality,
                                              hwaccel=hwaccel, duration=dur)
        return src, "ok", info["total_bytes"], ""
    except Exception as first_err:
        try:
            info = motion_photo.make_motion_photo(src, dst, quality=quality,
                                                  hwaccel=None, duration=dur)
            return src, "ok-cpu", info["total_bytes"], ""
        except Exception as second_err:
            return src, "fail", 0, "%s | %s" % (first_err, second_err)


def day_of(filename):
    """DJI_20260926085329_0331_D.MP4 -> 20260926; falls back to the file mtime."""
    parts = os.path.basename(filename).split("_")
    if len(parts) > 1 and len(parts[1]) >= 8 and parts[1][:8].isdigit():
        return parts[1][:8]
    try:
        return time.strftime("%Y%m%d", time.localtime(os.path.getmtime(filename)))
    except OSError:
        return "undated"


def resolve_hwaccel(requested):
    """Downgrade to CPU when the requested decoder clearly is not available.

    Without this, every clip on a Mac or a non-NVIDIA box pays a failed attempt
    before the CPU retry inside convert_one, roughly doubling the runtime.
    """
    import shutil

    if requested == "none":
        return None
    if requested == "cuda" and shutil.which("nvidia-smi") is None:
        print("note: --hwaccel cuda requested but no NVIDIA driver found, using CPU", flush=True)
        return None
    return requested


def main():
    ap = argparse.ArgumentParser(description="Batch convert clips to Motion Photos")
    ap.add_argument("--src", required=True, help="folder containing the clips")
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--min-dur", type=float, default=2.5, help="min clip duration in seconds")
    ap.add_argument("--max-dur", type=float, default=3.5, help="max clip duration in seconds")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--hwaccel", default="cuda",
                    choices=["cuda", "d3d11va", "videotoolbox", "none"],
                    help="ffmpeg hwaccel; use videotoolbox on macOS, none to force CPU")
    ap.add_argument("--quality", type=int, default=2)
    ap.add_argument("--group-by-date", action="store_true", help="write into YYYYMMDD subfolders")
    ap.add_argument("--dry-run", action="store_true", help="list what would be converted")
    ap.add_argument("--limit", type=int, default=0, help="convert only the first N clips (for a trial run)")
    args = ap.parse_args()

    if not os.path.isdir(args.src):
        sys.exit("source folder not found: %s" % args.src)

    motion_photo.ensure_ffmpeg()

    print("scanning %s ..." % args.src, flush=True)
    clips = collect(args.src, args.min_dur, args.max_dur, args.workers)
    if args.limit:
        clips = clips[: args.limit]
    total_dur = sum(d for _, d in clips)
    print("matched %d clips (%.1f min) in [%.1f, %.1f]s window"
          % (len(clips), total_dur / 60, args.min_dur, args.max_dur), flush=True)

    if args.dry_run:
        for p, d in clips[:20]:
            print("  %-42s %.2fs" % (os.path.basename(p), d))
        if len(clips) > 20:
            print("  ... and %d more" % (len(clips) - 20))
        return

    hw = resolve_hwaccel(args.hwaccel)
    jobs = []
    for p, d in clips:
        sub = day_of(p) if args.group_by_date else ""
        dst = os.path.join(args.out, sub, os.path.splitext(os.path.basename(p))[0] + ".jpg")
        jobs.append((p, dst, hw, args.quality, d))

    t0 = time.perf_counter()
    ok = skip = fail = 0
    total_bytes = 0
    errors = []

    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(convert_one, j) for j in jobs]
        for i, fut in enumerate(as_completed(futs), 1):
            src, status, size, err = fut.result()
            if status in ("ok", "ok-cpu"):
                ok += 1
                total_bytes += size
            elif status == "skip":
                skip += 1
            else:
                fail += 1
                errors.append({"file": os.path.basename(src), "error": err})
            if i % 25 == 0 or i == len(jobs):
                el = time.perf_counter() - t0
                print("  %d/%d  ok=%d skip=%d fail=%d  %.0fs  %.2f/s"
                      % (i, len(jobs), ok, skip, fail, el, i / el), flush=True)

    elapsed = time.perf_counter() - t0
    print("\ndone: ok=%d skip=%d fail=%d in %.1f min, wrote %.2f GB"
          % (ok, skip, fail, elapsed / 60, total_bytes / 1024 ** 3))
    for e in errors[:10]:
        print("  FAILED %s -> %s" % (e["file"], e["error"][:150]))

    os.makedirs(args.out, exist_ok=True)
    report = os.path.join(args.out, "_convert_report.json")
    json.dump({"ok": ok, "skip": skip, "fail": fail, "seconds": round(elapsed, 1),
               "bytes": total_bytes, "errors": errors},
              open(report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("report:", report)


if __name__ == "__main__":
    main()
