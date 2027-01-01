# 任务：PDF 提取文本的「段级原位图」——保守锚定，失败回退页末

仓库：`/root/dispatch/wt-20261222-s4d`（Maieutor 后端：FastAPI + SQLAlchemy async；PDF 库只用 `pypdfium2`（Apache-2.0）与 `pypdf`，**绝对不能用 PyMuPDF/fitz**（AGPL，禁止引入））。你**只改后端**。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止删除、移走、覆盖别人或已有的文件；不要改 `issues.md`、不要跑 docker、不要动数据库/生产服务。
- 只允许改/建这些文件：
  - 新建 `backend/app/services/pdf_figure_placement.py`
  - 修改 `backend/app/services/material_service.py`（**只动 `attach_pdf_figures` 及其邻近私有辅助函数**）
  - 新建 `backend/tests/test_pdf_figure_placement.py`
  - 如确需复用/扩展，可改 `backend/app/services/pdf_figures.py`（只允许新增纯函数 helper，不改已有函数行为）
- 不要改 `backend/app/utils/file_extract.py`（抽取文件命名 `p{page}_img{idx}` 是对外契约）。

## 现状（先读代码确认）
- `backend/app/services/material_service.py` 的 `attach_pdf_figures()`：先 `_strip_pdf_figure_refs()` 清掉旧图引用，再分批调用 `extract_pdf_embedded_images()` 抽图，最后按 `[第 N 页]` 标记把该页所有 `![alt](pdf_images/...)` 追加到**页块末尾**。
- `backend/app/utils/file_extract.py::extract_pdf_embedded_images` 用 `pypdf` 的 `page.images` 顺序抽取，`rel_path = pdf_images/p{page}_img{idx+1}.{ext}`，返回 `{page, rel_path, width, height, alt}`。
- 参考：`backend/app/services/pdf_figures.py` 已用 `pypdfium2` 做图注裁图（`_lines()` 把字符框聚成行，PDF 坐标原点左下）。

## 目标
把每页追加在页末的图片，改为**保守地插到与图片垂直位置最相关的那一段正文之后**；任何不确定的情况一律回退到现行「页末追加」行为（宁可不挪，绝不插错）。

## 行为契约
1. 新建 `pdf_figure_placement.py`：
   - 纯函数 `place_figure_refs(page_text: str, placements: list[dict]) -> tuple[str, int]`：
     - `page_text` 是该页正文（`[第 N 页]` 标记之后到下一个标记之前的文本）；`placements` 元素 `{ref: "![...](pdf_images/...)", anchor_text: str | None, order: int}`。
     - 段落切分：`re.split(r"\n\s*\n", ...)`。
     - 匹配规则：对 `anchor_text` 做「空白折叠 + strip」归一化（CJK 不能按词分词，只折叠连续空白）；要求归一化后长度 ≥ 8 字符；在归一化后的 `page_text` 中**恰好出现一次**（用 offset 映射回原始段落），否则视为不可定位。定位成功则把该 ref 插到该段落末尾（同一段落多个 ref 保持 `order`，ref 之间 `\n\n`）；定位失败/NULL 的 ref 按原顺序收进页末追加列表。
     - 不修改、不丢正文（只允许在段落间插入 `\n\n` 分隔）；没有可放置 ref 时原样返回；返回值第二个元素 = 成功原位插入的 ref 数。
     - 幂等前提：调用方仍先 `_strip_pdf_figure_refs()`。
   - 纯函数 `anchor_for_image(rect, page_h, lines) -> str | None`（或等价）：`rect=(left,bottom,right,top)` 为 PDF 坐标；在 `lines` 中找**紧邻该图上方**的文字行（`line.bottom >= rect.top - 2` 且垂直间隙最小，间隙上限 ~140pt，且不要跨栏/跨距过大），找不到上方行时可退而取**紧邻下方**一行；行文本长度 8..80 字符、不含句首「图 X-Y」图注（可以当锚也保守跳过）时返回该行文本，否则 `None`。图区域面积占比 >45% 页面积（整页扫描）→ `None`。
   - 函数 `collect_page_anchors(pdf_path: str, page: int, extracted: list[dict]) -> dict[str, str | None]`（`extracted` 是该页抽取结果列表，含 `rel_path,width,height`）：
     - 用 `pypdfium2.PdfDocument` 打开；若 pypdfium2 导入/读页失败 → 返回空 dict（调用方回退页末）。
     - 取该页 `page.get_objects(filter=(pypdfium2.raw.FPDF_PAGEOBJ_IMAGE,))` 的图片对象；**只有当对象数 == 本页抽取图数**，才按顺序做配对，并校验两者宽高比（abs(ratio差) ≤ 0.15）与最小尺寸；任一校验不过 → 该图 `None`。数量不等/无法校验 → 全部 `None`（绝不准按顺序硬配）。
     - 收集文本行：`textpage = page.get_textpage()`；每行用 `textpage.get_text_bounded(l, b, r, t)` 取文本（或按 `_lines()` 的字符框归行后取文本），`page.get_height()` 归一坐标；关闭 textpage/page/doc（try/finally）。
     - 返回 `{rel_path: anchor_text | None}`。
2. 修改 `attach_pdf_figures()`：
   - 保持分批抽取、预算、`_strip_pdf_figure_refs` 逻辑不变；
   - 按页把该页抽取结果交给 `collect_page_anchors`（可用 `asyncio.to_thread`，逐页或仅对有图的页），把 `by_page` 从 `list[str]` 改为带 `anchor_text/order` 的列表；在按 `[第 N 页]` 重建时对每个页块调用 `place_figure_refs` 得到新页块；失败的 ref 仍按页末追加（与原行为一致）；没有 `[第 N 页]` 标记的 leftovers 仍走末尾追加。
   - 返回值仍为文档图片引用总数（`len(images)`）。
   - 添一行 logger.info 记录「原位 x / 页末 y」（不含敏感路径以外的信息），便于线上观察。

## 验证（必须真实跑）
- `cd /root/dispatch/wt-20261222-s4d/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_pdf_figure_placement.py -q`（全绿；用例覆盖：单图命中一段、同段两图顺序、未命中回落页末、无锚文本不改正文、空白差异/全角空格容错、锚文本出现两次不定位、短锚拒绝、anchor_for_image 上方最近行/无行/整页图、collect_page_anchors 在导入失败或数量不等时返回 None 的安全路径）。
- 找仓库现成 PDF（`find /root/dispatch/wt-20261222-s4d/backend -name '*.pdf' | head`）写个只读临时脚本 smoke 一下 `collect_page_anchors`（不提交脚本），输出锚定覆盖率；同时跑既有相关测试：`tests/test_material_pdf*.py` / 任何覆盖 `attach_pdf_figures` 的测试（自行 grep 找，全部通过）。
- 静态检查：`/root/.venvs/maieutor-m1/bin/python -m compileall -q app/services/pdf_figure_placement.py app/services/material_service.py`。

## 交付总结（最后输出）
列出改动文件、测试命令与真实结果（粘贴通过/失败数）、smoke 覆盖率数字、任何没做或有疑虑的点。不要自造「已验证」。