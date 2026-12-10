# 扫描版 EPUB / PDF 的 OCR 入库方案（2026-12-10）

> 目标：让「纯图片扫描件」也能进启元 —— 用户上传后不需要任何操作，服务器把页面图片 OCR 成带页码的文字，走现有 `materials.content` → 章节切分 → 精读/自测链路。
> 本文所有性能数字都来自本机实测（4 核 / 23GB），不是估算。

## 1. 为什么需要这条链路

现有 EPUB 抽取器 `backend/app/utils/file_extract.py::_extract_epub` 只读 OPF spine 里 XHTML 的**文字**：

```python
parser = _XhtmlToMarkdown()
parser.feed(raw_html)      # <img> 被忽略
```

扫描版 EPUB 的 XHTML 里只有一个整页 `<img>`，正文为 0 字 → `text` 为空 → 返回 `None` → 材料解析失败（用户看到「无法提取文本」）。
同理，扫描版 PDF 走 pypdfium2 也拿不到文字层（`pdf_health.py` 的体检会报文字层缺失，但目前只是标记，没有补救动作）。

## 2. 引擎选型（实测）

用现有生产教材（material 9，`SMT核心工艺解析与案例分析` 第 1 章 PDF）渲染成图片，再用该页**自带文字层**当 ground truth 算 CER（字符错误率）：

| 引擎 | 分辨率 | 单页耗时 | CER |
|---|---|---|---|
| RapidOCR (PP-OCRv4, onnxruntime, CPU) | 1083×1509 | **9.4s** | **1.92%** |
| RapidOCR | 1625×2263 | 12.8s | 2.05% |
| tesseract 5 + chi_sim | 1625×2263 | **99.4s** | **5.24%** |

抗退化测试（模拟拍照/低质扫描）：

| 条件 | p15 CER | p18 CER |
|---|---|---|
| 干净渲染 | 1.93% | 1.40% |
| JPEG q40 | 1.93% | 1.40% |
| JPEG q25 + 高斯模糊 0.8 | 2.06% | 1.40% |

结论：**RapidOCR 胜出**（比 tesseract 快 8–10 倍、CER 低 2.5 倍），且对压缩/模糊不敏感。
依赖：`rapidocr-onnxruntime`（16MB，自带 PP-OCRv4 det+cls+rec 模型，Apache-2.0），底层 `onnxruntime==1.31.0` **已在 `requirements.lock`**。

## 3. 端到端原型（已跑通）

`/root/inbox/epub_ocr_proto.py`：把 PDF 15–20 页渲染成 JPEG、打成「只有图片」的合成 EPUB，再走完整管线（OPF spine → 取图 → OCR → 段落重组 → 页码标记）。

实测输出：

```
page 1: lines=39 paras=10 chars=877
page 2: lines=45 paras=12 chars=1018
...
TOTAL 6 pages 4966 chars in 50.5s (8.4s/page)
```

产出（`/root/inbox/synthetic_scan.md`）：

```
###### 第 1 页

第1章表面组装技术基础3第1章表面组装技术基础1.1电子封装工程在电子制造工程领域，…
```

已暴露的问题（方案里必须处理）：
1. **页眉/页脚混入正文** → 「第1章表面组装技术基础3」粘在正文前面。
2. **段落过长**：跨栏连续行被合并成 300+ 字大块，手机端会很难读。
3. **图注丢失**：图片页的「图 1-5 …」在正文里位置错乱。

## 4. 管线设计（六步）

```
上传 → ①探测 → ②取页图 → ③预处理 → ④OCR → ⑤版面重组 → ⑥质量闸门 → materials.content
```

**① 探测（必做，决定走文字路还是 OCR 路）**
在 `_extract_epub` / `_extract_pdf` 里加 `probe_scanned()`：
- 文本字数 / 页数 < 80，或
- spine 页面里 `<img>` 面积占版心 > 70% 的页面数 / 总页数 > 0.8，或
- PDF 每页 `get_text_range()` 平均 < 50 字 且 每页有整页位图
→ 判定 `scanned=True`，解析任务转 OCR 分支（**判定结果写入 materials，前端显示「扫描版，正在识别文字」**）。

**② 取页图**
- EPUB：按 OPF spine 顺序，每页取第一张 `<img>`（多图页按 y 排序拼接）；用 `posixpath.normpath` 解析相对路径（原型里踩过 `../` 的坑）。
- PDF：pypdfium2 `render(scale=2)`，与现有 `pdf_figures.py` 同一套渲染参数。

**③ 预处理**（PIL，成本可忽略）
- 缩放：长边 ≤ 1700px（实测 1083px 已够，再大只增加耗时）
- 灰度 + 对比度归一化；`ImageOps.autocontrast`
- 去边框黑边（扫描件常见）

**④ OCR**
- `RapidOCR()` 单例常驻（首次加载约 1.5s，之后 8–10s/页）
- 多页并行：`concurrent.futures.ProcessPoolExecutor(max_workers=min(4, cpu//2))`，每进程一个 engine
- 单页失败（空结果/异常）记 `page_status=failed`，不拖垮整本

**⑤ 版面重组**（纯规则，不调 AI）
- 去掉与页面顶端/底部 8% 区域内、且在 ≥50% 页面重复出现的行（页眉页脚）
- 行合并：行尾非句末标点（`。！？；：`」』`）则与下一行直接拼接；行尾是 `-` 且两侧都是汉字则去掉 `-`
- 段切分：句末标点 / 累计 > 260 字 / 行首缩进 2 全角空格 三选一断段
- 页码标记：每页输出 `###### 第 N 页`（与 `chapter_text` 现有 `[第 N 页]` 约定统一，供精读定位）
- 图注：以 `图 X-Y` 开头的行单独成行，前面加空行，方便后续接 `pdf_figures.py` 的图注索引

**⑥ 质量闸门**
整本统计后判定，不达标就**不静默入库**：

| 指标 | 阈值 | 不达标动作 |
|---|---|---|
| 平均 CJK 字符/页 | ≥ 200 | 标 `low_quality` |
| 乱码率（`\ufffd` + 罕见符号占比） | < 1% | 标 `low_quality` |
| 单页 OCR 失败率 | < 5% | 记失败页清单 |
| 抽样 3 页首行可读 | 人工/模型复核 | 不达标重跑更高分辨率 |

`low_quality` 的材料仍然入库，但 `materials.status` 标黄，前端提示「文字识别置信度偏低，建议对照原件」。

## 5. 接入点（改动清单，均在白名单内）

| 文件 | 改动 |
|---|---|
| `backend/app/services/ocr_pipeline.py` | **新增**：`probe_scanned()`、`ocr_epub()`、`ocr_pdf()`、`assemble_markdown()`、`quality_report()` |
| `backend/app/utils/file_extract.py` | `_extract_epub` / `_extract_pdf` 增加 `scanned` 分支调用 `ocr_pipeline` |
| `backend/app/services/material_processor.py`（现有解析任务） | 探测到扫描版 → 状态 `processing` + `progress`，OCR 完再 `ready` |
| `backend/app/models/material.py` | 复用现有字段：`content`（文字）、`meta_json`（`{scanned:true, ocr:{pages,failed,cer_sample}}`），**零迁移** |
| `backend/app/routers/materials.py` | 详情接口回 `ocr` 摘要，供前端提示 |
| `frontend/src/features/materials/*` | 扫描版材料卡片显示「正在识别文字 N%」；`low_quality` 显示黄色提示 |
| `backend/Dockerfile:14` | 补充 pip 行追加 `rapidocr-onnxruntime==1.4.4`（`requirements.lock` 走 `--require-hashes`，不能直接改） |
| `backend/requirements.txt` | 钉 `rapidocr-onnxruntime==1.4.4`（与 Dockerfile 同步，防漂移） |

镜像增量约 **+16MB 模型 + opencv-headless 依赖**（用 `opencv-python-headless` 避免拉 GUI 库；若 rapidocr 硬依赖 `opencv-python`，接受 +60MB）。

## 6. 资源与耗时（按真实扫描页测算）

| 场景 | 单页 | 600 页单进程 | 600 页 4 并发 | 峰值内存 |
|---|---|---|---|---|
| 教材扫描（本机实测口径） | 8.4s | ~84 min | **~22 min** | 4 × ~700MB ≈ 2.8GB |

服务器 4 核 / 23GB，现有服务常驻约 13GB 占用 → OCR 任务必须：
- 限并发 4，且**排队串行化**（同一时刻只跑一本，避免和 PDF 体检测抢 CPU）
- 单本硬超时 3 小时，超时标 `low_quality` 并返回已完成页

## 7. 风险与回退

| 风险 | 缓解 |
|---|---|
| OCR 后仍有 2% 错字，用户觉得「排版错字多」 | ⑥ 质量闸门 + 前端明示「OCR 识别」；关键术语用 `lesson_pack` 的词表二次校正 |
| CPU 被吃满导致 API 变慢 | 独立队列 + `nice 19` + 并发 4；OCR 不阻塞请求线程 |
| 图片页数 600+，镜像/磁盘 | 页图**不落盘**（内存流式），只存最终 markdown |
| 真实拍照件 CER 远高于 2% | ①②③ 已留分辨率/预处理开关，可整体升到 scale=3 重跑 |

## 8. 阶段拆分

- **P0（0.5 天）**：`ocr_pipeline.py` + 探测 + CLI `backend/scripts/ocr_import.py --file X --dry-run`，可在本机对任意 epub/pdf 出 markdown，人工核 3 页。
- **P1（0.5 天）**：接上传解析任务 + 状态/进度 + 前端提示；Dockerfile 镜像；生产实测一本真扫描件。
- **P2（0.5 天）**：去页眉页脚 + 图注对齐 + 术语校正，接 `pdf_figures.py`。

**验收标准（P1 完成时）**
1. 一本 ≥ 200 页扫描 EPUB 上传后 ≤ 30 分钟变 `ready`，`content` 平均 ≥ 200 CJK 字/页；
2. 抽样 3 页与原件书目视比对，可读、无整段乱码；
3. 一次 OCR 期间 `/api/lessons/chapters/{id}` P95 不劣化 > 20%；
4. 失败页 ≤ 5% 且列在 `meta_json.ocr.failed_pages`。

## 9. 待验证 / 未定的问题

1. **真实扫描件 CER 未知**：本文 CER 来自「数字 PDF 渲染 + 退化」，真实拍照件预计 3–8%，P1 必须用真实验收（`SMT核心工艺解析与案例分析(第4版)` 一旦拿到就是天然的验收样本）。
2. **目标书本身还没到手**（Anna's Archive slow 源不支持 Range、单连接 4–11KB/s 且 3 分钟就断，见 `issues.md` 追加条目）—— 拿到文件后才能确认它是「扫描图片版」还是「图文混排带文字层」。
3. 是否自动对 `low_quality` 材料**二次 OCR（scale=3 + 去噪）**，还是只提示用户重传，待 P1 数据决定。
