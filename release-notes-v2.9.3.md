# 启问 Maieutor v2.9.3 发布说明

- 版本：`2.9.3`
- 安装包：`Maieutor-Setup-2.9.3.exe`
- 发布时间：2026-12-12T20:09:38+08:00

## 更新内容

## v2.9.3

- 上传扫描件 PDF 不再得到空阅读器：抽不到文字（<200 字）时自动进 OCR 队列，`content_status=pending`，阅读器显示「正文还在解析」；可用 `MATERIAL_AUTO_OCR_ON_UPLOAD=false` 关闭
- App 内「导入 PDF」遇到扫描件不再判死：改为原样上传原件，由服务端识别，成功提示「已导入：xxx（扫描件，服务端识别中）」
- `version_bump.py --dry-run` 修成真 dry-run：只打印改动清单，不再改 `__version__`/`CHANGELOG`/manifest/notes
- 瘦壳构建加构建后自检：versionCode/versionName、签名指纹（现算比对）、`REQUEST_INSTALL_PACKAGES` 缺席，任一不符直接失败
