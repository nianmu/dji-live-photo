# 实况照片格式规范与实操要点

## 1. DJI 相机在存储卡上的实际形态

对 Osmo Pocket 4 / 4P / 3 等机型的实测结论（`DCIM/DJI_001`）：

- **实况照片在卡上就是一个 3 秒 MP4，没有配对 JPG**。
  774 段视频与 73 张照片的编号完全不重叠，同名配对数为 0。
- 官方规格表述为"支持拍摄 4K 实况照片，自动记录快门前后 1.5 秒的动态影像"，
  因此片段时长 ≈ 3.0 秒。实测 582 段精确落在 3.0 秒，另有少量 2.5–3.5 秒的手动偏差。
- 卡上的 JPG 是**独立静态照片**（拍照键），字节内不含 `MotionPhoto` / `ftyp` 等
  内嵌视频标记，不是 Live Photo 文件。
- 设备相册之所以显示为"实况"，是固件把该 3 秒片段渲染成动态预览；
  文件本身是裸视频，离开相机后任何系统都不认。

**识别实况素材的判据**：`2.5s <= duration <= 3.5s`。用 ffprobe 读 `format=duration`。

## 2. Google Motion Photo（安卓系，本 skill 采用）

单个 JPEG 文件，结构为：

```
[SOI] [APP1: XMP] [其余 JPEG 段] ... [EOI] [原始视频字节]
```

XMP 必须写在 APP1 段，命名空间 `http://ns.adobe.com/xap/1.0/`，
并且要同时提供两套标记以覆盖不同 ROM：

| 标记 | 用途 |
|---|---|
| `GCamera:MotionPhoto="1"` + `MotionPhotoVersion` + `MotionPhotoPresentationTimestampUs` | 新版统一标记 |
| `GCamera:MicroVideo="1"` + `MicroVideoVersion` + `MicroVideoOffset` + `MicroVideoPresentationTimestampUs` | 旧版标记，`MicroVideoOffset` = 末尾视频字节数 |
| `Container:Directory` → `Item:Mime="image/jpeg" Item:Semantic="Primary"` + `Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length=<视频字节数>` | Android 10+ 结构化解析 |

识别方：小米/华为/OPPO 相册、Google 相册、Windows 10/11「照片」、Synology Photos。

## 3. Apple Live Photo（iOS 系，本 skill 未实现，供参考）

两个文件必须同名，且共享同一个 UUID：

- 图片侧：XMP 写 `apple-fi:AssetIdentifier`（或 `com.apple.quicktime.content.identifier`）
- 视频侧：QuickTime metadata 写同名 UUID，并且额外需要一条
  `com.apple.quicktime.still-image-time` 元数据轨，标记静态帧时间点
- 容器用 MOV，导入相册时两者必须一起进入

现成工具（均为单张操作，不支持批量）：

- `W4J1e/Video2LivePhoto` — 纯前端网页，两种格式都能出，可在手机浏览器跑
- `Igloo302/MotionPhotoConverter` — Google Motion Photo → Apple Live Photo

## 4. 抽帧的三个坑

1. **`-ss` 超出片段时长会静默失败**。
   固定写 `-ss 1.5` 遇到 1.07 秒的片段时，ffmpeg 返回 0 但不产出文件，
   表现为 "No filtered frames for output stream"。
   必须按 `min(1.5, duration/2)` 取中点，并保留回退首帧的分支。

2. **10-bit HEVC 必须显式 `format=yuvj420p`**。
   mjpeg 编码器只接受 full-range 8-bit，否则报
   "Non full-range YUV is non-standard, set strict_std_compliance to at most unofficial"，
   且报错发生在编码器初始化阶段，`-strict unofficial` 并不能解决。

3. **`-ss` 放在 `-i` 前（输入定位）比放在后面稳**。
   短视频 GOP 很短，输入定位即可精确命中，且速度快一个数量级。

## 5. 画质边界

| 部分 | 是否损失 | 依据 |
|---|---|---|
| 动态视频 | **零损失** | 原始字节直接追加，未转码未重封装，MD5 与源文件一致 |
| 静态封面 | 有损但可忽略 | 从视频抽帧后 mjpeg 编码，`-q:v 2` 对无损帧 PSNR ≈ 49.5 dB；`-q:v 1` 量化表相同，无提升 |

封面分辨率受限于视频规格（4K 素材 → 3840×2160 封面），色深从 10-bit 降到 8-bit
是 JPEG 格式的固有限制。若需要 8K 封面，只能依赖拍摄时另存的独立照片。

## 6. 性能特征

- 单段耗时约 1.4 s（CPU 解码）/ 1.3 s（CUDA 解码），**GPU 仅快 9%**。
  瓶颈在 SD 卡读取（实测约 25 MB/s）与进程启动，不在解码。
- 8 进程并行即可打满 IO，实测 608 段 / 13.95 GB 用时 9.7 分钟。
- GPU 解码与 CPU 解码输出的封面字节完全相同，无画质差异，可放心启用。

## 7. 交付前必做的两项校验

1. **结构校验**：读 `MicroVideoOffset`，检查 `len(data) - offset` 处是否为
   `ftyp` 标记（即 MP4 头）。
2. **无损校验**：对末尾视频段与源文件做 MD5 比对，确认逐字节一致。
