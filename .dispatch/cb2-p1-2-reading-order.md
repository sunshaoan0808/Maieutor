# 任务 CB2-P1-2：PDF 双栏阅读顺序（按坐标分栏，别串栏）

## 现状（已核实）
- `backend/app/utils/file_extract.py` 的 PDF 文本按 pypdf `page.extract_text()` 的默认顺序拼接，**没有坐标、没有列切分**。教材 PDF 里双栏/双列页面拼出来左右栏交错，句子断裂（例如「SMT 核心工艺解析与 | 案例分析（第 4 版）」这类页眉/栏交错）。
- `pypdfium2==5.15.2` 已装（Dockerfile:14），其 textpage 能取**矩形坐标**：`textpage.count_rects()` / `textpage.get_rect(i)`（返回 `(l,b,r,t)`，PDF 坐标原点在左下，y 越大越靠上，排序时注意反转）、字符级可用 `count_chars()/get_charbox(i)`。无新依赖。
- 已有图片占位 `![第 N 页插图 k](pdf_images/pNNN_imgk.png)` 与 `[第 N 页]` 标记，**必须保持**。

## 契约（只做阅读顺序，别动表格/OCR/切分）
1. 新增 `_pdf_ordered_text(page) -> str`（`file_extract.py` 内或新模块 `utils/pdf_reading_order.py`）：
   - 用 pypdfium2 取每个 text rect 的 bbox `(x0,y0,x1,y1)`；
   - 判定是否双栏：把 rect 的 x 中心做一维聚类/直方图，若存在两个簇、两簇横向不重叠比例 > 60%、且簇内行数都 ≥ 3 → 视为双栏；否则走单栏（按 y 排序，同 y 按 x）；
   - 双栏时：左栏全部按 y 升序，再右栏按 y 升序；栏间若出现跨栏元素（x 跨度 > 页宽 60%）单独作为一个整宽块，按 y 插入到两栏之间（跨栏标题/通栏表格各自成块）；
   - 单栏时：按 y 升序，同 y 按 x 升序；行内 rect 用空格拼接，行间距 > 1.5 倍行高时插入换行。
2. 降级：任何异常 → 回退到现有 pypdf 顺序，且 `logger.warning` 一次；单页耗时 > 300ms 直接回退。
3. 开关：读 env `PDF_READING_ORDER`（`auto|off`，默认 `auto`），`off` 时行为与现在完全一致（便于回滚）。

## 落点
- `backend/app/utils/file_extract.py`（调用点）+ 可选 `backend/app/utils/pdf_reading_order.py`。
- 新增单测 `backend/tests/test_pdf_reading_order.py`：用合成 rect 数据（不依赖真实 PDF）覆盖 单栏/双栏/跨栏标题/乱序输入 四种，断言输出顺序。

## 禁止
- 禁止 `git commit/push/reset/checkout`，禁止 `docker`，禁止重启服务。
- 禁止引入新依赖（pypdfium2 已够）；禁止改表格抽取（并行任务在做）、切分、embedding。
- 不许动 `[第 N 页]` 与插图占位符格式。

## 验收（必须贴真实输出）
1. 单测全绿：`cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_pdf_reading_order.py -q`。
2. 真实双栏 PDF（不需要 DB）：主教材 `/var/lib/docker/volumes/maieutor_uploads/_data/2e94687652db4279abeca20c8ef8cfc5.pdf`（材料 id=9，40MB，双栏/页眉交错明显），备用 `/var/lib/docker/volumes/maieutor_uploads/_data/13b250ab53cf4cdea03544e8bd496749.pdf`。把同一页 **改前 vs 改后** 前 400 字并排贴出来，必须能看出左栏整段接左栏；单栏页面改前改后一致（贴一页对比）。
3. 耗时：打印 10 页平均耗时（改前/改后），不得慢 2 倍以上。

## 交付
回复里给：改动文件 + 关键 diff + 双栏页改前改后文本 + 耗时。不要写计划，不要问问题，做完再回。
