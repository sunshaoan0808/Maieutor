# 蒸馏引擎 v2 统一认知底座：零额外 Token 思维导图升级与知识星图三层净化

- **日期**：2026-12-29
- **目标**：彻底结束「笨正则硬扒全文喂星图、导图只抄死板章节目录、蒸馏单独孤岛运行」三套割裂格局，以 **v2 无损蒸馏引擎** 作为统一认知底座，实现**一次蒸馏、零额外 Token 同时驱动【思维导图】+【知识星图】+【主教练教学】**，并严格锁死用户手动修改保护。

---

## 一、蒸馏 v2 底座驱动思维导图（单章 / 全书 / 文件夹，0 额外 Token）

### 1.1 渐进升级优先级（绝不覆盖手改）
1. **最高优先级：用户手动编辑 / 教练定稿导图**（`chapter.mindmap_source`、自定义 `material.book_mindmap_source`、`FolderMindmap.is_custom_edited` / `reorganized_by_ai`）—— 100% 锁定保留，永不被自动覆盖。
2. **第二优先级：蒸馏 v2（兼容 v1）结构化认知底座**（`status in ("auto_verified", "human_confirmed")`，严格跳过 `disabled`）：
   - **单章/单篇导图**（`build_chapter_distillation_mindmap`）：将蒸馏产出的核心概念卡直接渲染为「核心概念 → `直觉：` / `前提：` / `边界：`」三层结构，在单章学习页 `ChapterFocusHero` 中自动兜底展示（用户点击编辑保存后即转为自有自定义导图）。
   - **全书总导图**（`build_book_distillation_mindmap`）：若存在整书蒸馏 `mental_models`，顶部前置「核心心智模型」分支；各章按 `用户定稿 > 蒸馏概念（含简明直觉）> 清洗后的子目录大纲` 合并，输出诚实的 `mindmap_origin`（`custom` / `distillation` / `hybrid` / `outline`）与 `chapters_from_distillation`。
   - **文件夹多文档总导图**（`folder_mindmap_service.py`）：在未手动编辑且未 AI 重整的确定性合并模式下，自动读取文件夹内各资料的章节/单篇蒸馏及文件夹级蒸馏（前置「跨资料核心脉络」分支），替代原先死板的目录与 Markdown 标题拼接。
3. **兜底优先级：清洗后的章节目录骨架**：刚上传未蒸馏、未配置 AI 模型或手动停用蒸馏时平滑展示目录骨架，确保秒级可见、不出现空白。

---

## 二、知识星图「三层合体」架构与去粗暴正则

1. **主力层（Tier 1）：蒸馏落盘零额外 Token 自动同步星图**（`sync_distillation_to_concept_graph`）：
   - 在 `run_chapter_distillation`、`run_document_distillation`、`run_book_distillation` 与 `update_material_distillation_by_user` 落盘后通过独立 Savepoint 安全触发，不影响蒸馏主流程；
   - `_normalize_distilled_concept_name` 自动剥离编号与套话前缀（如 `1. `、`范式一 · `），拆分括号英文/缩写为 `ConceptAlias`，以 `source="distillation"`、`review_status="confirmed"` 写入，并把 `core_intuition` 回填为通俗释义（绝不覆盖已有手写释义）；
   - 仅当 `requires` 与全书 `concept_chain` 精确命中真实概念/别名时建立无环 `prerequisite_of` 边（绝不拿整句前提造假节点），并连接同章相邻概念的 `related_to` 边；
   - **拒绝永久记忆**：凡已被用户标为 `rejected` 的概念及其别名，后续蒸馏与导图回流一律跳过、绝不复活。
2. **结构补全层（Tier 2）：停掉多章资料粗暴正文正则抓取**：
   - `sync_material_concepts` 优先走已有蒸馏同步；对尚未蒸馏的多章教材，不再拿正则盲扒正文冒号与括号，改为只收割已保存导图节点与严格过滤后的章节骨架（上限 16 个待确认骨架节点）；
   - 对无目录短文档兜底抽取 `_extract_candidates` 追加去除代码块（```` ``` ````）、跳过缩进与 JSON/YAML 键名、收紧括号别名正则；
   - `mindmap_graph_service.py` 同步接入 `is_valid_concept_candidate` 校验与 `rejected` 概念免疫；
   - `material_service.py` 仅当同步确实产生 `pending` 节点时才入队 AI 筛查，避免对蒸馏直出的干净节点空跑筛查。
3. **前端明面纠偏与来源可视化**：
   - `GraphInspector.tsx` 为已确认节点在明面提供克制的「不是知识点」（永久拦截不再复出）与「删除概念」快捷操作，并在标题眉区展示「来自蒸馏 / 来自导图 / 手动添加」来源标签；
   - `MaterialWorkspacePanel.tsx` 与 `FolderMindmapView.tsx` 展示轻量的暖纸来源标识（`基于蒸馏底座` / `蒸馏 + 章节骨架` / `已自定义导图` / `章节目录骨架`）。
