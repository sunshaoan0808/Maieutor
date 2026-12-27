# 知识蒸馏「值不值得蒸」自动门槛守门（Distillation Worthiness Gate）方案

> 日期：2026-12-27
> 状态：已落地并部署上线（合入 `v2.5.3` 迭代批次）
> 关联台账：[`PROMO_AND_ISSUE_LOG.md`](./PROMO_AND_ISSUE_LOG.md)（`#29`）

---

## 1. 背景与痛点

用户上传整套学习资料包（ZIP / 文件夹）时，目录里往往混着大量**没有学科知识脉络的辅助文件**。对线上真实蒸馏数据抽查发现，此前系统只判断了 `len(text) >= 120`，导致以下非正文文件也被送进大模型白烧 Token、挤占蒸馏队列，还产出「精致废话」：

- **结构化数据 / 配置 / 校验文件**：如 `校验结果.json`、`verification.json`、`questions.json`（77 KB 原始 JSON 题库）、`*.yaml`、`*.csv`、`*.log`；
- **空白记录 / 打卡模板**：如 `自测记录模板.md`（正文明确写着“这是空白模板”，通篇是 `待填写` / `待评` 占位格）；
- **纯目录与跳转索引页**：如 `README.md`（章节清单）、`按书籍章节查题.md`（整页是 Markdown 相对链接映射表）、`LICENSE`、`CHANGELOG`；
- **资料包使用说明 / 流程指南**：如 `AI-学习与自测指南.md`（专门讲“每次发哪几个文件给 AI、怎么打分”的操作手册，而非学科知识本身）；
- **整书里的行政辅助页**：如 `封面`、`扉页`、`版权页`、`目录`、`致谢`、`参考文献`、`索引` 等非知识章节。

同时必须严防**误杀**：像 `11-后记.md`（5,700 字全书核心框架复盘）、`阅读.html`（48 万字完整书籍正文）、真实学科教程（如《Python 学习指南》）都包含高密度学科正文，绝不能因为标题带“后记/指南”或扩展名是 `.html` 就被一刀切误拦。

---

## 2. 方案设计

### 2.1 独立零成本守门模块：`backend/app/services/distillation_worthiness.py`

提供纯 Python、毫秒级、零 Token 的统一评估器 `assess_distillation_worthiness(title, content, *, scope="document", file_type=None, filename=None)`，返回结构化 `DistillationWorthiness(worthy, code, label, detail)`：

| 拦截分类 (`code`) | 判定逻辑（内容特征为主、标题辅助，零误杀） | 展示文案 (`label`) |
|---|---|---|
| `too_short` | 剥离链接/URL/HTML/表格分割线后有效正文不足 120 字（章节不足 80 字） | `无需蒸馏（正文过短）` |
| `data_or_config_file` | `.json/.jsonl/.yaml/.yml/.toml/.xml/.csv/.tsv/.ini/.env/.lock/.log/.css` 等数据配置扩展名，或内容本身为合法 JSON/纯 CSV | `无需蒸馏（数据/配置文件）` |
| `blank_template` | 显式声明空白模板，或标题含模板/记录表且出现多处 `待填写/待评/请填写/[ ]/___` 占位项，或高占比空白待填行 | `无需蒸馏（空白记录模板）` |
| `navigation_index` | `LICENSE/CHANGELOG/版权页/目录/参考文献` 等固定元文件；或 `README/目录/索引/查题` 且相对链接/目录行占比高、实质正文段落少；或任意高链接表占比且无正文段落的纯索引页 | `无需蒸馏（目录/导航索引）` |
| `workflow_guide` | 标题为使用/自测/操作指南 **且** 正文命中多条资料包投喂/模板操作元语句（如 `提供给 AI`、`自测记录模板`、`复制到自己的学习笔记`、`配合原书`），且无实质公式/代码块 | `无需蒸馏（工具/流程说明）` |
| `book_auxiliary_chapter` | 仅 `scope="chapter"`：整书的 `封面/扉页/版权页/目录/内容简介/作者简介/致谢/参考文献/索引` 等行政页（**明确保留**有实质正文的 `前言/序言/后记/导论`） | `辅助页（已自动跳过）` |
| `corrupted_or_unreadable` | 高比例乱码替换符 `\ufffd` 或公式大面积丢失导致的空壳文本 | `无需蒸馏（正文提取不完整）` |

### 2.2 全链路接入 + 尊重用户手动覆盖权

1. **后台自动入队与执行守门**：
   - `queue_book_background_chapters`：自动扫描单篇/多章资料时先过守门，不值得蒸的文件/行政章节**根本不入队**，省去队列拥堵与无谓 LLM 消耗；
   - `run_document_distillation` / `run_chapter_distillation`：后台执行兜底再过一遍守门（除非 `force=True` 或 job payload 带 `force_worthy=True`），返回 `{"status": "skipped", "reason": f"not_worthy:{code}"}`（属永久跳过，不再重试）；
   - `folder_distillation_service.py`：文件夹级进度分母 `distillable_total` 自动剔除不值得蒸的辅助文件（但已蒸馏过的历史记录仍计入），文件夹自动排队也不会浪费在 JSON/模板/README 上，让文件夹跨篇汇总更快达成 100%！
2. **明确透出状态 + 保留用户一键覆盖（「仍要蒸馏」）**：
   - `get_material_distillation_progress` 对被守门自动跳过的单篇资料返回 `status: "skipped_low_value"`、清晰的大白话原因 `label` 与 `detail`，且对非空可读文件设 `can_trigger = True`；
   - 前端 `DistillationProgressBar` 识别 `skipped_low_value`，展示温和的 `已跳过` 状态标签与原因说明，同时保留一个轻量 **「仍要蒸馏」** 按钮——只要用户明确想蒸，点一下就会携带 `force_worthy=True` 立刻执行，绝不把用户锁死。

---

## 3. 涉及文件

- `backend/app/services/distillation_worthiness.py`（新建：统一蒸馏价值守门评估器）
- `backend/app/services/material_distillation_service.py`（入队、执行、进度状态全链路接入 + `force_worthy` 手动覆盖透传）
- `backend/app/services/folder_distillation_service.py`（文件夹进度与触发自动跳过非正文辅助文件）
- `backend/tests/test_distillation_worthiness.py`（新建：覆盖真库样本零误杀、后台跳过、手动强制覆盖与文件夹分母排除回归测试）
- `frontend/src/services/materialApi.ts` & `frontend/src/features/materials/DistillationProgressBar.tsx`（新增 `skipped_low_value` 状态展示与「仍要蒸馏」入口）
