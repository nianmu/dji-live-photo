---
name: dji-live-photo
description: Converts DJI camera live-photo source clips (the ~3-second MP4 files on the SD card) into Google Motion Photos — single JPEG files with the original video embedded — so Android galleries, Google Photos, Windows Photos and Synology Photos play them as live photos. Also covers identifying which clips are live-photo sources, lossless verification, and batch conversion. Use when the user wants to restore, convert, or make DJI / Pocket / Osmo live photos playable outside the camera, or asks why their "live photos" show up as plain videos on a phone or PC.
agent_created: true
---

# DJI 实况照片还原（Motion Photo）

把 DJI 相机拍的实况素材还原成能在手机/电脑相册里长按播放的实况图。

## 核心事实（先读这一条，避免走错方向）

DJI 的实况照片**在存储卡上就是一个 3 秒左右的 MP4，没有配对的 JPG**。
相机只是把它渲染成动态预览，文件本身是裸视频，所以拷到手机或电脑就变回普通视频。
"还原"的本质是：抽一帧作封面 → 写 XMP 元数据 → 把原视频字节原样追加到 JPEG 末尾。

因此**不要**去卡上找"JPG + MP4 同名配对"，那不存在（实测 774 段视频与 73 张照片编号零重叠）。

完整的格式规范、XMP 字段、踩坑清单见 `references/format-spec.md`，动手前读一遍。

## 何时使用

- 用户要把 DJI Pocket / Osmo / Action 拍的素材"还原成实况"、"让安卓相册能动态播放"
- 用户抱怨"在相机上看是实况，拷出来就变成视频了"
- 用户需要批量处理整卡素材，或需要确认转换是否损失画质

若用户目标是 **iPhone**，本 skill 的产物（单文件 Motion Photo）iOS 不识别，
需要改用 Apple Live Photo 双文件方案，参见 `references/format-spec.md` 第 3 节。

## 工作流

### Step 1 — 环境与素材确认

确认 `ffmpeg` / `ffprobe` 可用（`ffmpeg -version`）。若缺失，先提示安装。

列出源目录里的视频，按 `2.5s ≤ duration ≤ 3.5s` 筛出实况素材：

```bash
python scripts/batch_convert.py --src "<DCIM/DJI_001>" --out "<输出目录>" --dry-run
```

`--dry-run` 只统计不转换，用于向用户确认数量与总体积。
扫描阶段对每个片段做一次 ffprobe，整卡 700+ 段在 SD 卡上约需 1.5–2 分钟，属正常，不是卡死；
可加 `--workers 16` 提高扫描并发。不要把输出目录设在只读介质（如插着的 SD 卡）上，写到本地磁盘。

### Step 2 — 单张样张先验证

批量前**必须**先转 1–2 张交给用户在目标手机上试播：

```bash
python scripts/motion_photo.py "<某个3秒片段.MP4>" "<输出.jpg>"
```

脚本会打印结构与无损校验结果。请用户拷到手机相册长按确认能播放，
确认后再进入批量——避免整批返工。

### Step 3 — 批量转换

```bash
python scripts/batch_convert.py \
  --src "<DCIM/DJI_001>" --out "<输出目录>" \
  --workers 8 --hwaccel cuda --group-by-date
```

- `--hwaccel cuda`：有 NVIDIA 显卡时启用。**收益仅约 9%**，瓶颈在 SD 卡 IO；
  没有显卡就传 `none`，不要为此折腾。macOS 用 `--hwaccel videotoolbox`；
  指定 `cuda` 但检测不到 NVIDIA 驱动时会自动降级为 CPU，不会逐个失败重试。
- `--group-by-date`：按 `YYYYMMDD` 分子目录，素材跨多天时推荐。
- 已存在的输出文件会自动跳过，中断后可直接重跑续传。
- 失败会先回退 CPU 解码重试，仍失败则记入 `_convert_report.json`。

### Step 4 — 校验与交付

批量脚本结束时打印成功/失败数与总输出体积，并写 `_convert_report.json`。
若用户关心画质，用以下事实回答（已实测）：

- **动态视频零损失**：原始字节直接追加，MD5 与源文件一致，不转码不重封装
- **封面有损但可忽略**：`-q:v 2` 对无损帧 PSNR ≈ 49.5 dB，肉眼不可辨
- 封面为视频同分辨率（4K 素材即 4K），8-bit 是 JPEG 格式限制

单文件复检：

```bash
python scripts/motion_photo.py --verify "<输出.jpg>" --compare "<源.MP4>"
```

交付时说明用法：把输出文件夹拷到手机 `DCIM` 目录，相册长按照片即可播放。

## 常见问题处置

| 现象 | 原因 | 处理 |
|---|---|---|
| 抽帧无输出但 ffmpeg 返回 0 | `-ss` 超出片段时长 | 用 `min(1.5, duration/2)` 取中点，脚本已内置回退 |
| "Non full-range YUV is non-standard" | 10-bit HEVC 帧喂给 mjpeg | 加 `-vf format=yuvj420p`，脚本已内置 |
| 部分手机相册不认动态 | 只写了旧版 MicroVideo 标记 | 脚本已双写 `MicroVideo*` 与 `Container:Directory` |
| 用户要 iPhone 实况 | iOS 不识别 Motion Photo | 转 Apple Live Photo 双文件方案，见 references |

## 可选延伸

转换完成后，若用户还想按画面内容归类素材，可把每个输出 JPEG 的封面帧拼成
总览图逐张识别，再按类别建目录；建目录时用硬链接（`os.link`）避免重复占用空间。
