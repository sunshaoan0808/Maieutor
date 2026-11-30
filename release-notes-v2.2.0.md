# 启问 Maieutor v2.2.0

发布时间：2026-11-30 · 官网：[https://maieutor.com](https://maieutor.com)

> **不替你学，教你会学。** — 开源、可自部署的 AI 学习教练（原名 Mnemox）。

## 本次重点更新

### 1. 学习教练、视觉渲染与划词追问小窗
- **10+ 内置学习 Skill 与自定义导入**：内置 `/mindmap`、`/diagram`、`/deepread`、`/socratic`、`/feynman`、`/compare`、`/quiz`、`/roadmap`、`/review`、`/plan`，支持本地 `.md/.json` 拖拽导入自定义 Skill。
- **自研交互式思维导图画布（MindmapCanvas）**：支持缩放、布局切换、SVG 导出、一键保存笔记，以及 Mermaid 流程图与沙箱化 HTML/SVG 图文渲染。
- **临时概念追问小窗**：主线或原文划词即可开启独立分支小窗追问术语，不污染主线上下文；快模型提炼原卡点与核心结论后，一键生成 FSRS 记忆卡。
- **流式中途转向（Turn Steering）与教练人格预设**：支持生成中途动态转向、按项目组织对话与资料，以及角色金句预设与红线安全规则。

### 2. 多格式资料库、混合 RAG 与 PDF 页码精读
- 支持单文件、嵌套文件夹、`.zip` 压缩包导入（PDF / DOCX / PPTX / EPUB / Markdown / HTML / TXT / 代码文件）与内置 SSRF 防护的网页 URL 剪藏。
- 混合检索引擎升级为语义分块 + PostgreSQL `pg_trgm` 稀疏预过滤 + ChromaDB 向量召回 + RRF 融合 + 可选 Cross-Encoder 重排。
- 对话页右侧可调宽 PDF / Markdown 精读分栏，支持点击 `[P.N]` 页码引用直跳 PDF 对应页。

### 3. 自适应学习路线、专注仪表盘与知识星图
- **自适应学习路线画布**：支持大纲/对话导入路线草案、分阶段验收与延迟独立复测闭环。
- **墨砚日晷 / 液态沙漏番茄钟**、**FSRS 间隔记忆卡**、**多领域知识星图（Knowledge Nebula）**与**动态学习洞察报告**。
- **全新宣纸暖色 & 炭墨深色双主题**，彻底清理遗留全局 CSS，全面支持中英双语界面。

### 4. Windows 桌面端与安全加固
- **Windows 桌面端增强**：新增主题自适应启动画面、后端子进程生命周期托管、日志滚动轮转与自动更新流程加固。
- **安全与凭据边界**：强制已保存 API Key 与 `base_url` 源站绑定、自定义 Skill 不可信上下文隔离、支持共享演示账号安全锁定（`LOCKED_DEMO_USERNAMES`）。

## Windows 桌面版安装说明

1. 下载下方资产中的 **`Maieutor-Setup-2.2.0.exe`** 并双击安装。
2. 首次运行为开箱即用的本地 SQLite 环境，无需单独安装 Python、Node.js 或 Docker；打开应用注册账号后，在「设置 → AI 模型」填入自己的模型 Key（或本地 Ollama / LM Studio 地址）即可使用。
3. **关于 Windows SmartScreen 提示**：本开源版本暂未购买商业 Authenticode 代码签名证书，首次运行若系统弹出「Windows 已保护你的电脑」，可先对照 `SHA256SUMS.txt` 校验文件哈希，确认一致后点击「更多信息 → 仍要运行」。

## Docker 自部署（预构建镜像）

本标签同步触发 GHCR 预构建镜像发布，自部署用户可直接拉取运行：

```bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.prebuilt.yml -f docker-compose.local.yml up -d
```

## 发布资产

- Windows 安装包：`Maieutor-Setup-2.2.0.exe`
- 自动更新清单：`latest.yml`
- 差分更新文件：`Maieutor-Setup-2.2.0.exe.blockmap`
- 校验清单：`SHA256SUMS.txt`
