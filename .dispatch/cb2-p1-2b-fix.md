# 任务 CB2-P1-2b：修上一轮双栏改造的两个真实回归（我复验抓到的，不是猜）

上一轮的 `app/utils/pdf_reading_order.py` + `file_extract.py` 已落地并 8 passed，但**我用真实教材逐页对比后抓到两个必须修的回归**。你只需修这两个，不要重构别处。

真实样本：`/var/lib/docker/volumes/maieutor_uploads/_data/2e94687652db4279abeca20c8ef8cfc5.pdf`（460 页），页码按下标 0 基准：第 23 页（下标 22）、第 57 页（下标 56）。

## 回归 1：CJK 被塞入多余空格（严重，影响向量检索与引用原文）

改前（`page.get_textpage().get_text_bounded()`）：
```
2006 年 7 月 1 日，RoHS（Restriction of Hazardous Substances）即关于限制在电
1）有铅工艺
（1）能够承受 5 次标准有铅再流焊接
```
改后（`pdf_page_ordered_text(page)`）：
```
2006 年 7 月 1 日， RoHS （ Restriction of Hazardous Substances ）即关于限制在电
1 ）有铅工艺
（ 1 ）能够承受 5 次标准有铅再流焊接
```
即：**中文标点、全角括号两侧被插了空格**。

- 病根：拼接同一行内的多个 rect 时无条件加分隔空格。
- 要求：只在「左右两侧都是拉丁字母/数字」时才插空格；只要一侧是 CJK 字符或全角标点（`，。（）、；：？！“”‘’《》【】—…`），就不插。无分隔的情况下直接相连。
- 验收：上面两页输出与改前**逐字一致**（除换行位置可按阅读顺序变化），CJK 行内不得出现 `（ 1 ）`、`， RoHS`、` ）` 这类模式；写一个单测 `test_cjk_no_extra_spaces` 断言这两条具体字符串。

## 回归 2：竖直侧栏注记被逐行插进正文（严重）

第 23 页左上有一列窄条竖排注记「片式元件（Chip）类封装」，改前成组出现在开头：
```
1.5 表面组装元器件的封装形式（2）
片式
元件
（Chip）
类封装
1．范围
```
改后它被按行**混进正文**：
```
1.5 表面组装元器件的封装形式（2）
1．范围
片式元件（ Chip ）类，一般指…
片式 2．耐焊接性
元件 根据 PCBA 组装…
（ Chip ） 一般片式元件…
```
- 病根：窄条竖排文字的每个字符各自成 line，按 y 坐标与正文行对齐后就被合并进同一行。
- 要求：在 `order_rects` 之前先切出**注记条带**：某 rect 集合若满足「宽度 < 页面宽度 12%」且「水平位置固定在左右边距内（left < 8% 或 right > 92% 页宽）」且「字符数 ≥ 3 且每个 rect 高度 ≥ 宽度」，则视为注记条带，**整体**按其 y 从上到下拼成一段，输出在该页正文**之前**（或之后，二者择一并写进 docstring，不许插进正文行）。
- 验收：第 23 页输出中「片式元件（Chip）类封装」必须连续成段出现在正文之前/之后，正文行里不得再出现「片式 2．耐焊接性」「元件 根据 PCBA」这类混排；第 57 页（无侧栏）输出不受影响。

## 约束

- 只改 `backend/app/utils/pdf_reading_order.py`（必要时 `file_extract.py` 的调用参数），**不要动表格抽取逻辑、不要动 `[第 N 页]` 拼接、不要动 requirements/Dockerfile**。
- 新增/更新单测放 `backend/tests/test_pdf_reading_order.py`；跑 `pytest tests/test_pdf_reading_order.py tests/test_file_extract_pdf_tables.py -q` 必须全绿（现有 8 个用例不许删）。
- 改完用真实 PDF 贴出「第 23 页 / 第 57 页」改后文本各 300 字，以及 `PDF_READING_ORDER=off` 与 `auto` 在这两页的**字符级差异数**（期望：差异仅来自阅读顺序重排，不得出现空格/标点差异）。
- 禁 git、禁 docker 写操作、禁重启容器、禁改业务其它文件。
