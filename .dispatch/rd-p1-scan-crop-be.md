# 任务 RD-P1：扫描页自动裁边（后端切片）

仓库：`/root/Maieutor`。你**只改后端**的 `scan_page_enhance.py` 与其测试，不碰其他文件。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读 `.env*`、密钥文件。
- 只改「允许改的文件」。不新增第三方依赖（只用 numpy + PIL，已有）。
- 注释用中文，跟现有 `scan_page_enhance.py` 风格一致（说明为什么这么取参数）。

## 背景（已核实）
`backend/app/services/scan_page_enhance.py` 是扫描页/PDF 页图像预处理（纯 numpy + PIL）：
- `_to_gray(im)`、`_block_high_percentile(a, block=32, q=85.0)`、`_background_map(a, block=32)`、`background_stats(im)`、`needs_cleanup(im)`、`enhance_scan_page(im, *, denoise=True, sharpen=0.45, force=False) -> tuple[Image, bool]`。
- 唯一调用方是 `backend/app/services/pdf_ocr_service.py:173`（返回 `enhance_scan_page(image)`），**不要改它**，签名必须兼容。
- 现有测试：`backend/tests/test_scan_page_enhance.py`、`backend/tests/test_scanned_pdf_ocr.py`。

## 允许改的文件
- `backend/app/services/scan_page_enhance.py`
- `backend/tests/test_scan_page_enhance.py`

## 要做的 2 件事

### 1. 新增 `detect_content_bbox(im: Image.Image, *, block: int = 32, white: int = 246, margin: int = 8) -> tuple[int, int, int, int] | None`
- 思路：灰度后按 `block` 分块，块内**高分位（同现有 85 分位思路，自己选合理判据并写注释）**低于 `white` 即视为「有内容块」；把所有有内容块的外接矩形换算成像素坐标，四周外扩 `margin` 像素并 clamp 到图像边界；返回 `(left, top, right, bottom)`（right/bottom 为排他边界）。没有任何内容块 → 返回 `None`。
- 纯 numpy，别用 `Image.getbbox` 之类的捷径（背景不是纯白，不能用非零 alpha/非 255 判定）。
- 允许下采样加速，但 BBox 精度要落在块的尺度内（测试用大块文本，不要求像素级精确）。

### 2. `enhance_scan_page` 增加 `crop: bool = True` 关键字，并真正裁切
- 顺序：先裁边（在 `needs_cleanup` 判定之前对原图做）→ 再走现有 wash/unsharp 流程。
- 裁切条件（全部满足才裁，否则原图尺寸不变）：
  - `crop=True` 且 `bbox` 不为 `None`；
  - 裁后宽、高都 ≥ 200px；
  - 相比原图，宽度或高度至少省 2%（避免无意义裁 1–2px）；
  - 若 bbox 几乎覆盖整页（宽高都 ≥ 原图 99%）视为无需裁。
- 返回值仍为 `(Image, bool)`：`bool` 表示「确实处理过」= 裁过 或 洗过（原来只有洗过）。
- `force=True` 只影响 wash 的 `needs_cleanup` 跳过，不影响裁切条件。
- 不要写日志/文件/全局状态。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_scan_page_enhance.py tests/test_scanned_pdf_ocr.py
```
- 新测试必须覆盖：合成图（如 600×800 白 252 底，中间 100..500 × 150..650 画深色文字块）→ `detect_content_bbox` 落在块外扩 margin 内；`enhance_scan_page(crop=True)` 输出尺寸变小且已洗过 `True`；`crop=False` 尺寸不变；全幅深色/满页内容不裁；纯白空白页不裁且 `False`；输出仍为 RGB。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（通过数 / 错误数 / 耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
