# Maieutor (`mnemox`) Repository Agent Guidelines

本文件为所有读取、排查、开发或部署 Maieutor（`/home/cloudcli/projects/mnemox`）的 AI Agent 提供持久化项目约束。

## 1. 强制文档维护与宣传素材沉淀（核心规则）

每次完成**用户反馈排查、Bug 修复、产品体验优化或新功能上线**后，无需用户重复提醒，必须自动维护以下文档：

1. **追加维护总账**：更新 [`docs/updates/2026/PROMO_AND_ISSUE_LOG.md`](docs/updates/2026/PROMO_AND_ISSUE_LOG.md)（最新记录放最上方），按固定结构写清：
   - **发现来源**：真实用户反馈 / 站长自查 / 架构演进
   - **问题现象（用户痛点）**：用大白话描述用户实际遇到的卡点
   - **真实根因**：定位到的核心模块与原因
   - **解决思路与落地方式**：简明记录架构与策略选择
   - **宣传 / 复盘亮点**：提炼成后续可直接用于社区帖、公众号或 Release Notes 的用户价值表述
2. **复杂改动配详细设计文档**：涉及多模块改动、数据库迁移或架构演进时，先在 `docs/updates/2026/YYYY-MM-DD-<slug>.md` 落盘设计/更新文档，再实施编码。
3. **文档整洁约束**：所有新增或修改的文档与代码文件严禁留尾随空格（提交前执行 `git diff --check` 保持 0 报错）。

## 2. 版本号与发布约定

- 小修复、体验优化与常规迭代一律递增**三段式 SemVer 补丁位**（例如 `2.5.1 → 2.5.2 → 2.5.3`），留在 `2.5.x` 序列内；除非用户明确要求大版本升级，**不要随意升到 `2.6` 或 `3.0`**，也不要使用四段式版本号（`scripts/release_preflight.py` 与 Electron 更新器严格校验 `^\d+\.\d+\.\d+$`）。
- 发版前必须通过：`python3 scripts/release_preflight.py --version <X.Y.Z> --release`。
- 生产环境容器构建与重启必须携带公开覆盖配置与完整 40 位 commit SHA：
  ```bash
  REV=$(git rev-parse HEAD)
  MNEMOX_REVISION="$REV" docker compose -f docker-compose.yml -f docker-compose.public.yml up -d backend frontend
  ```

## 3. 产品核心理念（不可违背）

- **体验优先于「替用户省钱」**：不偷偷压低用户在「设置 → AI 模型配置」中填写的上下文窗口与最大输出上限；对零成本本地模型（Ollama 等）不施加以云端省费为目的的苛刻限流。
- **宁缺毋滥，不制造无意义 AI 按钮**：需要样本积累的深度画像功能（如学习 DNA）在未达最低有效互动门槛前不展示手动触发按钮，也不允许后端绕过门槛空跑模型。
- **沟通风格**：面向用户的总结优先使用清晰、直接、好懂的大白话，聚焦真实问题、解决思路和可感知体验。
