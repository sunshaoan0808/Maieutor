# 配图只读盘点（2026-12-16）

**结论**：共扫描 1826 张配图（可读 1826，不可读 0），其中 1293 张需清洗（70.8%）；分类为 text 134 / color 1556 / photo 136。

- 数据根目录：`/var/lib/docker/volumes/maieutor_uploads/_data/material_assets`
- 生成时间（UTC）：2026-12-16T07:33:34Z
- 扫描耗时：43.9s
- 本报告为只读盘点：未修改、未删除、未备份任何图片。

## 总量（按 material）

| material | 图片 | text | color | photo | 需清洗 | dirty_ratio | 不可读 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 14 | 3 | 9 | 2 | 11 | 0.7857 | 0 |
| 6 | 3 | 1 | 0 | 2 | 2 | 0.6667 | 0 |
| 7 | 32 | 9 | 22 | 1 | 10 | 0.3125 | 0 |
| 9 | 919 | 68 | 765 | 86 | 612 | 0.6659 | 0 |
| 11 | 829 | 46 | 738 | 45 | 652 | 0.7865 | 0 |
| 22 | 29 | 7 | 22 | 0 | 6 | 0.2069 | 0 |
| **合计** | **1826** | **134** | **1556** | **136** | **1293** | **70.8%** | **0** |

扩展名分布：jpg 878, png 948。

## 已评估 / 未评估对照

- 历史记录（`issues.md`）：仅评估过 material 9 的 795 张 `pdf_images`。
- 本轮覆盖 6 个 material、1826 张图；material 9 的 795 张 `pdf_images` 被重新扫描核对，其 `lesson_figures` 及其余 material 此前未评估。
- 从未评估覆盖过的图片约 1031 张（含 material 9 的 `lesson_figures`，以及 material 5, 6, 7, 11, 22 的全部）。

## 最脏的 material（按 dirty_ratio）

- material 11：dirty_ratio 0.7865（652/829），示例：p101_img1.png、p101_img2.png、p101_img3.png
- material 5：dirty_ratio 0.7857（11/14），示例：p19_img1.png、p26_img1.jpg、p31_img75.jpg
- material 6：dirty_ratio 0.6667（2/3），示例：p57_img1.png、p57_img2.png

## 建议下一步

1. 优先复核 dirty_ratio 最高的 material 11（0.7865）, material 5（0.7857）, material 6（0.6667），确认这些图确属需清洗的灰底/线稿，再决定是否纳入清洗范围。
2. color 类共 1556 张（85.2%），若沿用现有清洗策略需先确认彩色档的保色/抬白场门控是否适用，避免洗掉颜色层次。
