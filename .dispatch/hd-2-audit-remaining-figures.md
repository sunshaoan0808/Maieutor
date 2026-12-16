# 任务 HD-2：剩余配图只读评估（脚本 + 报告，不改图不删图）

仓库：`/root/Maieutor`。这是一个**只读盘点**任务：给未评估过的资料配图做分类与脏度统计，产出可复查的 JSON + Markdown 报告。**不许修改/删除/写入任何图片或备份目录。**

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读 `.env*`、密钥文件。
- 只改「允许改的文件」。
- 只读访问图片目录：不写入 `material_assets`、不建备份、不跑 `enhance_figure_assets.py` 的处理模式。

## 已知事实
- 生产图片在宿主机 `/var/lib/docker/volumes/maieutor_uploads/_data/material_assets/<material_id>/...`（本机可直接读；共约 1828 个文件、7 个 material 目录，含 `pdf_images/` 子目录）。仓库内 `backend/data/uploads` 是空的，别用。
- 分类/脏度判定已有实现：`backend/app/services/figure_enhance.py` 的 `classify_figure(image) -> "text" | "color" | "photo"`、`flatten_on_white` 等；`backend/app/services/scan_page_enhance.py` 的 `background_stats(im)` / `needs_cleanup(im)`。
- 现有 CLI：`backend/scripts/enhance_figure_assets.py`（可 `--root` / `--dry-run`），里面有 `iter_assets(materials_dir, material, only)` 可复用（或照它的目录遍历方式）。

## 允许改的文件
- 新增 `backend/scripts/audit_figures_readonly.py`
- 新增 `docs/qa/figure-audit-20261216.json`
- 新增 `docs/qa/figure-audit-20261216.md`

## 要做的 2 件事

### 1. 脚本 `audit_figures_readonly.py`
- CLI：`--root`（默认 `/var/lib/docker/volumes/maieutor_uploads/_data/material_assets`）、`--out-json`、`--out-md`。用 `python -m scripts.audit_figures_readonly ...` 和直接 `python scripts/audit_figures_readonly.py` 都能跑（照 `enhance_figure_assets.py` 顶部的 `__package__` 处理）。
- 遍历所有 material 目录下的图片（扩展名 png/jpg/jpeg/webp；跳过备份/manifest 等非图片文件；目录名不是数字的跳过），逐个 `classify_figure` + `needs_cleanup`（灰度/白度用 `background_stats`），**顺带用 `detect_content_bbox` 若已存在则记录裁边可省比例，不存在就跳过、别去改它**。
- 不支持的/打不开的图计 `unreadable`，不要抛异常中断整轮。
- 输出 JSON 结构：
  ```json
  {
    "root": "...",
    "generated_at": "ISO8601(UTC)",
    "totals": {"images": 0, "text": 0, "color": 0, "photo": 0, "needs_cleanup": 0, "clean": 0, "unreadable": 0, "by_ext": {"png": 0}},
    "materials": [
      {"material_id": 22, "images": 0, "class": {"text": 0, "color": 0, "photo": 0}, "needs_cleanup": 0, "dirty_ratio": 0.0,
       "dirty_examples": ["p13_img2.png", "...最多 10 个"], "unreadable": 0}
    ]
  }
  ```
  （字段名照此，值按真实扫描填；materials 按 material_id 升序。）
- Markdown 报告：一句话结论 + 总量表（按 material）+ 已评估/未评估对照说明（issues.md 记录过只评估了 material 9 的 795 张）+ 「建议下一步」只写基于数据的 2–3 条，不承诺动手。
- 纯 PIL，读取即 `with Image.open(p) as im: im.load()`，不开多线程也行；1800 张应在 2 分钟内跑完。若超过 4 分钟说明代码太慢，自己去掉不必要的逐像素转换。

### 2. 真跑一遍并落盘
```bash
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m scripts.audit_figures_readonly --out-json /root/Maieutor/docs/qa/figure-audit-20261216.json --out-md /root/Maieutor/docs/qa/figure-audit-20261216.md
```
确认两个文件真的生成、JSON 能 `python -m json.tool` 解析、totals.images 与目录里图片总数大致一致（\u00b1 读不了的）。

## 交付前必须自己跑（把真实输出贴进报告）
- 上面那条命令 + `python -m json.tool` 校验（贴 `totals` 片段）。
- 报告里说明扫描耗时、totals 数字、发现的最脏的 2–3 个 material 及其 dirty_ratio。

## 报告格式（最后一条消息）
1. 改动文件清单
2. 真实输出（耗时、totals、各 material 关键数字）
3. 未完成 / 有疑虑的地方（没有就写「无」）
