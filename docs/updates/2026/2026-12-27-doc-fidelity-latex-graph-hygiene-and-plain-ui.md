# 文档原版保真（Word/PDF/MD）、LaTeX 公式修复、知识星图降噪批量清理与界面去黑话方案

- **日期**：2026-12-27
- **版本目标**：`v2.5.3`
- **发现来源**：真实用户反馈与线上资料 `#396`（`数学 / 不等式 / 第01讲2.1等式性质与不等式性质-【帮课堂】.docx`）现场复现

---

## 一、四个真实问题与精确根因

### 1. 界面专有名词「GPT 味过重」，增加理解门槛
- **现象**：学习路线与星图页面大量出现 `待开始验证`、`五维证据环`、`能力实测`、`能力证据`、`可追溯学习证据`、`证据不足时不推定掌握度`、`待诊断`、`已验证 0/1 个节点，其余 1 个待推进`、`先修` 等生硬学术/AI 腔术语，且自动生成的路线节点标题直接暴露了目录路径与 `.docx` 后缀。
- **根因**：`RoadmapMap.tsx`、`RoadmapPage.tsx`、`RoadmapSetupPanel.tsx`、`GraphPage.tsx` 及后端 `learning_roadmap_service.py` / `roadmap_canvas_service.py` / `anchor_case_service.py` 沿用了内部架构词汇作为界面文案。

### 2. 聊天中数学公式偶发渲染失败，如 `(a\ge b)`、`(\le)` 原样裸露
- **现象**：AI 回复中出现 `(a<b)`、`(a\ge b)`、`(a\le b)`、`(\le)`、`(\ge)` 未被 KaTeX 渲染。
- **真实根因**：模型输出了标准 LaTeX 行内括号分隔符 `\(...\)`（及块级 `\[...\]`），但 `frontend/src/ui/proseSanitize.ts` 的 `normalizeModelMarkdown` 未将其转换为 `$...$` / `$$...$$`。CommonMark 解析器先将 `\(` 和 `\)` 当作转义括号剥离反斜杠变成纯文本 `(a\ge b)`，导致 `remark-math` + `rehype-katex` 完全无法触发。

### 3. 知识星图误抽大量非知识点（71 节点里 70 个待确认、0 条关系），且缺少批量清理
- **现象**：上传高中数学教辅 `.docx` 后，星图冒出 `单选题`、`多选题`、`填空题`、`解答题`、`下列不等式正确的是`、`一定成立的是`、`对于C`、`故选`、`故答案是`、`高二对外经济贸易大学附属中学`、`则的最大值是______`、`知识点二`、`性质2` 等 70 个垃圾待确认节点，只能逐个点开设为“不是知识点”。
- **真实根因**：
  1. `concept_graph_service.py` 的 `_extract_candidates` 用过于宽泛的正则 `_ALIAS`（匹配任意 `xxx（...）`，导致 `单选题（共8小题）`、`下列不等式正确的是（ ）`、`某中学（九十四中）` 全被抽成概念）和 `_DEFINITION`（匹配任意 `xxx：...`）直接扫描文本，缺乏题型、选项、学校/考卷头、占位空与残缺句过滤；再加上 `.docx` 丢公式后句子断裂，放大了垃圾节点数量。
  2. 星图 API 与前端缺少批量处理接口（`batch-review`）和一键清理待确认交互。

### 4. Word（`.docx`）上传后图片、数学公式与排版大面积丢失；MD 应保持原样
- **实机取证（Material `#396`）**：该 `.docx` 内含 **729 个 MathType OLE2 数学公式（`word/embeddings/oleObject*.bin`，标准 MTEF v5 二进制）+ 501 张 WMF 公式预览图 + 8 张 PNG 配图/思维导图（`<w:drawing>`）**，另有大量现代 Word 文档使用 **OMML `<m:oMath>`** 公式。
- **真实根因**：
  1. `backend/app/utils/file_extract.py` 的 `_extract_docx` 仅调用 `python-docx` 的 `Paragraph.text` 与 `Cell.text`，完全忽略 `<w:object>`（MathType OLE）、`<m:oMath>`（OMML）与 `<w:drawing>`（配图），既丢光公式又未将 Word 配图提取进 `material_assets`（导致人看不到图，AI 教练也看不到 Word 里的图）。
  2. `MaterialReader.tsx` 直接把 `.docx` 当成纯 Markdown 渲染，不像 PDF 那样走原版页面保真预览（`PdfCanvasViewer`）。
  3. 对用户上传的 `.md` 文档，`MaterialReader.tsx` 调用了 `stripLeadingTitle` 静默裁掉了首行 `# 标题`，违背“用户上传 MD 保持原样”的原则。

---

## 二、解决思路与落地方案

### 1. Word / PDF / MD 原版保真展示 + AI 全量读公式与看图
- **双轨架构（人看原版排版，AI 读完整公式与配图）**：
  - **展示层（Word 与 PDF 均 100% 还原原件）**：
    - `backend/Dockerfile` 引入轻量无头 `libreoffice-writer-nogui` + 中文字体 `fonts-wqy-zenhei` / `fonts-dejavu-core` / `fonts-liberation`。
    - 新增 `GET /api/materials/{material_id}/preview-pdf`：对 `.docx`（及 `.pptx`）自动用 LibreOffice 无头转换并缓存原版 `data/material_assets/{id}/preview.pdf`（支持上传时异步/按需懒生成，老文档 `#396` 打开即自动生效）。
    - 前端 `MaterialReader.tsx` 对 `.docx` 默认使用既有 `PdfCanvasViewer` 渲染原版页面（公式、彩色标签、思维导图、表格、分页与 Word 100% 一致），顶部提供「原版排版 / 提取文本」一键切换；无 LibreOffice 的环境自动无缝回退提取文本。
  - **AI 理解与检索层（`backend/app/utils/docx_rich_extract.py`）**：
    - **纯 Python OMML `<m:oMath>` / `<m:oMathPara>` → LaTeX 转换器**（覆盖分式、上下标、根号、括号、求和/积分、矩阵、上划线/向量等）。
    - **纯 Python OLE2 CFB + MathType MTEF v3/v5 → LaTeX 解码器**（直接解析国内教辅最常见的 `oleObject*.bin` 中 `Equation Native` 流，恢复 `$a>b$`、`$a^2+b^2\ge 2ab$`、`$\forall a,b\in\mathbb{R}$` 等行内公式）。
    - **Word 配图全量提取**：提取所有 `<w:drawing>` 与非 WMF 插图存入 `data/material_assets/{id}/docx_images/img_NNN.{ext}`，在提取文本原位置写入标准站内图链接；同步扩展 `material_image_service.py` 识别 `docx_images/`，使主教练通过 `list_material_images` + `inspect_material_image` **直接看懂 Word 里的思维导图与几何插图**（与 PDF、MD 看图能力完全拉齐）。
  - **Markdown（`.md`）原样保真**：
    - 后端上传 `.md` 字节级保持原文不改写；前端 `MaterialReader` 对用户 `.md` 不再静默剥离首行 `# 标题`，`Prose` 对用户文档开启 `preserveUserContent` 模式（仅做安全公式分隔符归一化，不删改用户原文）。

### 2. LaTeX 公式全兼容修复（`frontend/src/ui/proseSanitize.ts`）
- 在 `normalizeModelMarkdown` 中新增安全数学分隔符归一化 `normalizeMathDelimiters`：
  - 严格跳过围栏代码块（` ``` ` / `~~~`）与行内代码（`` `...` ``）；
  - 将 `\[...\]` 转为块级 `$$...$$`，将 `\(...\)` 转为行内 `$...$`（自动清理内部首尾多余空格，兼容紧邻中文标点与文字如 `用 \(\le\)；`、`写成 \(a>b\)。`）。
  - 历史已入库消息与实时流式消息同时生效。

### 3. 知识星图概念降噪与批量一键清理
- **源头严格准入（`backend/app/services/concept_graph_service.py`）**：
  - 新增 `_is_valid_concept_candidate` 质量守门：拦截试卷题型（单选/多选/填空/解答/典例/题型/能力提升/综合素养）、题干与选项碎片（`下列...的是`、`一定成立的是`、`正确的是`、`错误的是`、`故选`、`故答案`、`对于A/B/C/D`、`则...为`、`的最大值`、`的最小值`、`则有`、`因为...`、`所以...`）、填空占位（`___`/`（）`）、学校/考卷头（`中学`/`附中`/`期中`/`期末`/`月考`/`高一二三`）、纯序号标签（`知识点一二三`、`性质1/2/3`、`例1`）及不完整句段。
  - `_ALIAS` 括号匹配增加严格守卫：括弧内为空白、题数说明、年份/期中期末、单字母选项时一律跳过。
- **批量治理能力（`backend/app/routers/concepts.py` + `frontend/src/features/graph/GraphPage.tsx`）**：
  - 后端新增 `POST /api/concepts/batch-review`，支持按勾选 `concept_ids` 或 `scope="all_pending"`（可按 `material_id` 筛选）批量执行 `reject`（设为不是知识点）/ `confirm` / `delete`。
  - 前端星图页在「待确认 N」旁新增清爽的「批量整理」浮层面板：支持关键词筛选、全选/单选、批量设为「不是知识点」、批量确认与「一键清空待确认」。

### 4. 全站界面术语「去黑话、说人话」
- 统一梳理学习路线与知识星图文案（含中英文 `en-US.json` 及后端状态标签）：
  - `待开始验证` → `待开始`
  - `已验证 X / Y 个节点，其余 Z 个待推进` → `已掌握 X / Y 个，还剩 Z 个待学`
  - `完成节点独立实测后，对应证据环与路径进度会同步更新。` → `做完自测后，进度会自动更新。`
  - `五维证据环` → `掌握进度环`
  - `能力实测` → `掌握进度`
  - `五维能力证据` / `能力证据` → `掌握情况`
  - `学习证据与知识星图` → `学习记录与知识星图`
  - `可追溯学习证据` → `练习记录`
  - `暂无实测证据` → `还没测过`
  - `证据不足时不推定掌握度。` → `还没做过自测，暂不判定掌握程度。`
  - `尚无与该节点准确匹配的个人概念练习证据。` → `这个知识点还没有练习记录。`
  - `在知识星图查看证据` → `在星图里查看`
  - `待诊断` / `待实测` → `未测`
  - `先修` → `前置知识`（图例/标签简洁写 `前置` 或 `需要先会`）
  - 清洗自动生成的学习路线目标与节点标题中的文件夹前缀与 `.docx`/`.pdf`/`.md` 后缀。
