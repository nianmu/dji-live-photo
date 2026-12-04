# dji-live-photo

Turn DJI live-photo clips into **Google Motion Photos** that actually play as live photos on Android, Windows and NAS galleries.

[中文说明](#中文说明)

## The problem

Shoot a "live photo" on a DJI Osmo Pocket 4 / 4P and the camera shows it animating in its own gallery. Copy it to your phone or PC and it becomes a plain video — or nothing at all.

The reason is simple: **the camera stores a live photo as a single ~3-second MP4, with no companion JPEG.** There is no `JPG + MP4` pair to find on the card, because it never writes one. The device gallery just renders that clip as an animated preview. Nothing else understands it.

Verified on a real 1,621-file card: 774 videos and 73 photos, **zero** same-number JPG/MP4 pairs. 582 of those clips land on exactly 3.0 seconds.

## What this does

Wraps each clip into a **Google Motion Photo** — a single JPEG file whose payload is:

```
[JPEG cover frame + XMP APP1 segment] + [original video bytes, untouched]
```

- **Video is bit-identical to the source.** Raw bytes are appended, no transcoding, no remuxing. Verified by MD5.
- **Cover is one frame from the clip**, taken at the shutter moment (midpoint), encoded at PSNR ≈ 49.5 dB against the lossless frame.
- Works with Xiaomi / Huawei / OPPO galleries, Google Photos, Windows 10/11 Photos and Synology Photos.

## Quick start

Requires Python 3.8+ and FFmpeg on `PATH`.

```bash
# single clip
python scripts/motion_photo.py DJI_20260926085329_0331_D.MP4 out.jpg

# see what a card contains, without converting
python scripts/batch_convert.py --src "H:/DCIM/DJI_001" --out "D:/live" --dry-run

# convert everything, grouped by shooting date
python scripts/batch_convert.py \
  --src "H:/DCIM/DJI_001" --out "D:/live" \
  --workers 8 --hwaccel cuda --group-by-date
```

Copy the output folder to your phone's `DCIM` directory. Long-press a photo in the gallery to play it.

On macOS install FFmpeg with `brew install ffmpeg` and pass `--hwaccel videotoolbox`
(or `--hwaccel none`). There are no Python packages to install — the scripts use the
standard library only.

## Verify anything, any time

```bash
python scripts/motion_photo.py --verify out.jpg --compare DJI_20260926085329_0331_D.MP4
```

```
ok             True
video_bytes    27431559
is_mp4         True
lossless       True
```

## How it works

The XMP packet is written into a JPEG APP1 segment and declares **both** the legacy and the modern Google schemas, which is what makes it work across old and new Android ROMs:

| Key | Purpose |
|---|---|
| `GCamera:MotionPhoto="1"` + `MotionPhotoVersion` + `MotionPhotoPresentationTimestampUs` | modern marker |
| `GCamera:MicroVideo="1"` + `MicroVideoVersion` + `MicroVideoOffset` | legacy marker, offset = trailing video length |
| `Container:Directory` with `Item:Mime="video/mp4" Item:Semantic="MotionPhoto"` | Android 10+ structured parse |

Then the original MP4 is appended verbatim.

## Things that will bite you

Three traps, all handled in the scripts but worth knowing if you fork this:

1. **`-ss` past the clip length fails silently.** A fixed `-ss 1.5` on a 1.07 s clip returns exit code 0 and writes nothing. Always use `min(1.5, duration/2)`, with a fallback to the first frame.
2. **10-bit HEVC needs an explicit `format=yuvj420p`.** Otherwise mjpeg aborts with `Non full-range YUV is non-standard`, and `-strict unofficial` does *not* fix it.
3. **Input seeking beats output seeking** on short clips — put `-ss` before `-i`.

## Performance

Measured on a 608-clip card (13.95 GB output), RTX 3050 Laptop, clips read from a microSD card:

| | Time |
|---|---|
| Scan 774 clips (16 threads) | 1 min 42 s |
| Convert 608 clips (8 workers) | 9.7 min |

GPU decoding (`--hwaccel cuda`) is only ~9% faster than CPU: the bottleneck is SD card I/O and process startup, not decoding. Both paths produce **byte-identical** cover frames.

## Limitations

- **iOS does not read Motion Photo.** For iPhone you need the Apple Live Photo format (JPEG + MOV sharing a UUID, plus a `still-image-time` metadata track). See `references/format-spec.md` §3.
- **Cover resolution equals video resolution** — 4K clip gives a 3840×2160 cover, not the 8K a still photo would give.
- **Cover is 8-bit** because JPEG is 8-bit; the embedded video keeps its original 10-bit.

## Using it as a WorkBuddy skill

This repository doubles as a [WorkBuddy](https://www.workbuddy.cn) skill. Drop the folder into `~/.workbuddy-ai/skills/` and it activates on requests like "restore these DJI clips into live photos".

## License

MIT

---

## 中文说明

大疆相机（Pocket 4 / 4P / 3 等）拍的「实况照片」，在存储卡上**只是一个 3 秒左右的 MP4，没有配对的 JPG**。相机只是在自家相册里把它渲染成动态，文件本身是裸视频，所以拷到手机或电脑就变回普通视频。

本工具把它封装成 **Google Motion Photo**：单个 JPG 文件，末尾直接追加原始视频字节。

- 视频**零损失**（MD5 与源文件一致，不转码不重封装）
- 封面取快门时刻那一帧，PSNR ≈ 49.5 dB，肉眼不可辨
- 兼容小米 / 华为 / OPPO 相册、Google 相册、Windows 照片、群晖 Photos

```bash
python scripts/batch_convert.py --src "H:/DCIM/DJI_001" --out "D:/live" --workers 8 --group-by-date
```

iPhone 不识别这个格式，需要 Apple Live Photo 双文件方案，见 `references/format-spec.md`。
