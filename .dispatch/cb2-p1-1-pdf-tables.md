# 任务 CB2-P1-1：PDF 规则表格 → GFM 表格

## 现状（已核实，别重复调研）
- `backend/app/utils/file_extract.py` 里 PDF 走 pypdf 的 `page.extract_text()`，整页纯文本按 `[第 N 页]` 拼接；**PDF 表格零处理**，有框线的表格抽出来是散行文本（`SMT 核心工艺解析` id=9 这类教材里表格密集，抽出来完全读不懂）。
- 全仓 `table` 命中只有 `file_extract.py` 的 `from docx.table import Table`（docx 路径），PDF 侧没有任何 table 逻辑。
- 依赖现状：`pypdfium2==5.15.2` 已装（Dockerfile:14 单独钉版本装），`pdfplumber` 未装。

## 契约（只做 PDF 表格，别动 docx/图片/OCR 路径）
1. 新增依赖 `pdfplumber`（MIT，纯 Python，依赖 pdfminer.six；Pillow/charset-normalizer/cryptography 已满足）：
   - 写入 `backend/requirements.txt`；
   - `requirements.lock` 走 `--require-hashes` **不要改**；在 `backend/Dockerfile:14` 那条 `RUN pip install --no-cache-dir jieba==... fonttools==... pypdfium2==...` 末尾追加 `pdfplumber==<实际安装成功的版本>`。
   - 同时在本地 venv 装上：`/root/.venvs/maieutor-m1/bin/pip install pdfplumber`（跑测试用）。
2. 在 `file_extract.py` 增加 PDF 表格抽取函数（例如 `_pdf_tables_gfm(page)`）：
   - 用 `pdfplumber.page.find_tables()`（`table_settings={"vertical_strategy":"lines","horizontal_strategy":"lines"}` 起步，可再放宽到 `text` 策略）只取有 ≥2 行 ≥2 列的规则表；
   - 输出 GitHub Flavored Markdown 表格，首行作表头；单元格内换行替换成空格，`|` 转义为 `\|`；空单元格留空但保留列数；单行或单列表不算表格，跳过；
   - 定位：该页文本里表格区域对应的行**从纯文本里剔除**，改为在该页正文末尾追加 `\n\n[表格 1]\n<GFM>\n`。要求：表格内容不得同时以散行文本和表格两种形态出现（会重复喂给模型）。
3. 保持向后兼容：`extract_text` 的返回类型、`[第 N 页]` 标记、图片占位符 `![第 N 页插图 k](pdf_images/...)` 全部不变；扫描件（无文字层）路径不变。
4. 失败要降级：pdfplumber 抛异常或超时（单页 > 2s）就跳过该页表格，只保留纯文本，不许整篇解析失败。

## 落点
- `backend/app/utils/file_extract.py`（主）、`backend/requirements.txt`、`backend/Dockerfile:14`。
- 新增单测 `backend/tests/test_file_extract_pdf_tables.py`：用手写最小 PDF（可用 `reportlab`？没有就用 `pdfplumber` 仓库 fixture 或 `pypdf` 空白页 + 程序化绘制不可行时，改为直接对 `_pdf_tables_gfm` 传 mock 的 `Table` 对象测格式化逻辑；另外必须有一个真实文件测试用下面 id=9）。

## 禁止
- 禁止 `git commit/push/reset/checkout`，禁止 `docker` 任何命令，禁止重启服务。
- 禁止引入 docling/torch/unstructured（重依赖），只准 pdfplumber。
- 不许改 chunk 切分、embedding、RAG 检索逻辑；本任务只负责"把表格从乱文本变成 GFM"。

## 验收（必须贴真实输出）
1. 单测全绿：`cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_file_extract_pdf_tables.py -q`。
2. **真实教材取样**（不需要 DB、不需要 docker，PDF 就在磁盘上）：
   - 主教材 `/var/lib/docker/volumes/maieutor_uploads/_data/2e94687652db4279abeca20c8ef8cfc5.pdf`（40MB，材料 id=9「SMT 表面贴装工艺」，表格密集）
   - 备用 `/var/lib/docker/volumes/maieutor_uploads/_data/13b250ab53cf4cdea03544e8bd496749.pdf`（材料 id=6）
   - 用新函数抽其中 3 个含表格的页，把 GFM 输出原样贴出来（至少一个表格 ≥3 列）。这俩路径只读即可，别写、别复制整份 40MB。
3. 对比：同一页改前/改后文本长度与行数，说明表格行已从纯文本剔除（不许两处都有）。
4. 耗时：单页表格抽取耗时（打印每页 ms），PDF 解析总耗时不得比改前慢 2 倍以上。

## 交付
回复里给：改动文件 + 关键 diff + 真实 PDF 页的 GFM 片段 + 耗时数字。不要写计划，不要问问题，做完再回。
