<img width="934" height="170" alt="image" src="https://github.com/user-attachments/assets/99396a08-8b1e-4cc8-962a-eb5cde284d3b" /><div align="center">

[English](README.en.md) · **中文**

<img src="frontend/public/favicon.svg" alt="启问 Maieutor 标志" width="68" />

# 启问 Maieutor

**不替你学，教你会学。** · *Learn how to learn*

**把私有混合 RAG 知识库、苏格拉底追问、费曼检验、自适应学习路线、墨砚番茄钟、FSRS 间隔记忆卡与知识星图融为一体——开源、可自部署的 AI 学习教练（原名 Mnemox）。**

[![License: MIT](https://img.shields.io/badge/License-MIT-2f6f4e.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-GHCR%20Prebuilt-2496ed.svg)](#5-分钟自己部署)
[![Backend](https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLAlchemy%202-009688.svg)](#系统架构与技术栈)
[![Frontend](https://img.shields.io/badge/Frontend-React%2018%20%2B%20TypeScript-3178c6.svg)](#系统架构与技术栈)

[在线体验](https://maieutor.com) · [Windows 桌面版下载](https://github.com/wlohf/Maieutor/releases/latest) · [核心功能](#核心功能与界面预览) · [系统架构](#系统架构与技术栈) · [5 分钟部署](#5-分钟自己部署) · [文档导航](docs/README.md)

<br />

<img src="docs/assets/maieutor-landing.png" alt="启问 Maieutor 首页与四幕核心学习闭环" width="96%" />

</div>

---

## 为什么选择启问？

普通 AI 聊天工具擅长直接给你标准答案，却容易制造「看懂了就会了」的**流利度错觉**。启问把经过验证的认知科学机制写进产品交互与数据闭环中：

- **会追问，不替你思考**：内置苏格拉底式追问（`/socratic`）、费曼无术语复述（`/feynman`）与递进自测（`/quiz`），先暴露理解漏洞，再通过独立作答与延迟复测验证真实掌握。
- **建议可追溯，写入前先问你**：每条今日行动与教练建议均可追溯到你的真实资料、错题、专注与复习记录；笔记、任务、错题、记忆卡与路线变更一律**先起草、经确认后落库**。
- **主线与划词追问分离，盲点自动沉淀**：精读原文或对话时遇到生僻概念，划词弹出独立「临时追问小窗」，不污染主线上下文；快模型提炼原卡点与核心结论后，一键生成 FSRS 复习卡。
- **跨工具学习中间层，数据完全自控**：支持通过 **ChatGPT MCP / OAuth** 协同沉淀外部对话、**Obsidian** 定时同步，以及接入本地 **Ollama / LM Studio**；MIT 开源，所有学习数据只保存在你自己的数据库与存储卷中。

---

## 核心功能与界面预览

> 以下全部界面截图均采自隔离演示环境中的真实运行画面（合成多学科测试数据，不含任何真实用户隐私），支持**宣纸暖色**与**炭墨深色**双主题及中英双语界面。

### 1. 学习教练对话、内置 Skill、思维导图与划词追问小窗

- **10+ 内置学习 Skill 与自定义导入**：在输入框键入 `/` 即可调用 `/mindmap`（交互式思维导图）、`/diagram`（原理图解/架构图）、`/deepread`（原文精读）、`/socratic`（苏格拉底追问）、`/feynman`（费曼检验）、`/compare`（概念对比）、`/quiz`（递进自测）、`/roadmap`、`/review`、`/plan`，并支持拖拽导入本地 `.md/.json` 自定义 Skill。
- **自研交互式图表渲染**：支持思维导图画布（缩放、布局切换、导出 SVG、一键保存为笔记）、Mermaid 流程图以及沙箱化 HTML/SVG 图文卡片。
- **流式中途转向（Turn Steering）与项目工作区**：对话生成过程中支持实时微调方向；按学习项目聚合对话与关联资料；支持自定义教练人格与场景鼓励语录。
- **临时概念追问小窗**：主线或原文划词即可开启独立分支小窗追问术语，提炼卡点摘要并轻量同步回主线，同时自动进入记忆卡收件箱。

<p align="center">
  <img src="docs/assets/maieutor-coach.png" alt="启问学习教练对话、交互式思维导图与临时追问小窗" width="96%" />
</p>

### 2. 今日行动与自适应学习路线画布

- **「今天这一件事」行动面板**：综合到期复习、学习路线进度、近期专注节律与待处理错题，聚焦今天最值得做的一件事，并在旁展示清晰依据，减少决策内耗。
- **诊断式学习路线画布**：可将对话或外部大纲一键导入为路线草案，按阶段拆解知识节点、学习目标、先修依赖与独立验收标准；确认版本后与五维能力证据、延迟复测闭环联动。

<p align="center">
  <img src="docs/assets/maieutor-today.png" alt="启问今日行动面板与学习进展" width="49%" />
  <img src="docs/assets/maieutor-roadmap.png" alt="启问自适应学习路线画布与阶段节点" width="49%" />
</p>

### 3. 多格式资料库、混合 RAG 检索与原文精读分栏

- **多源批量导入与安全网页剪藏**：支持拖拽上传单文件、嵌套文件夹与 `.zip` 压缩包（覆盖 **PDF、DOCX、PPTX、EPUB、Markdown、HTML、TXT 及常见代码文件**），同时支持内置 SSRF 防护的公网 URL 网页剪藏转 Markdown。
- **混合检索与精细重排**：采用语义切片 + PostgreSQL `pg_trgm` 稀疏预过滤 + ChromaDB 稠密向量召回 + RRF 排名融合 + 可选 Cross-Encoder 重排，兼顾代码/术语精确匹配与跨词语义召回。
- **右侧可调宽原文精读分栏**：对话时随时展开 PDF 原件或 Markdown 目录精读，支持点击回答中的页码引用 `[P.N]` 直跳 PDF 对应页，并与划词追问联动。

<p align="center">
  <img src="docs/assets/maieutor-materials.png" alt="启问私有资料库、章节目录与知识点进展" width="96%" />
</p>

### 4. 墨砚日晷番茄钟与 FSRS 间隔记忆卡

- **专注仪表盘**：提供「墨砚日晷」与「液态沙漏」双视觉器物模式，可直接绑定今日学习任务、记录每日/每周/累计专注时长与历史落印。
- **FSRS 主动回忆闭环**：采用 FSRS 间隔重复算法调度复习卡与错题本；对话中通过划词小窗理清的概念盲点会自动汇总到页面顶部，一键转为复习卡进入长期巩固。

<p align="center">
  <img src="docs/assets/maieutor-focus.png" alt="启问墨砚日晷番茄钟与专注清单" width="49%" />
  <img src="docs/assets/maieutor-cards.png" alt="启问 FSRS 间隔记忆卡与划词盲点待制卡收件箱" width="49%" />
</p>

### 5. 知识星图（Knowledge Nebula）与学习洞察报告

- **多领域知识星图**：将从资料、笔记与练习中沉淀的知识点与先修/相关/对比关系绘制为交互式星图，支持按**掌握度**或**资料星云**视角着色、筛选薄弱与待确认节点，直观定位知识缺口。
- **动态学习报告与长期记忆治理**：持续分析高效时段、专注完成率与节奏波动，给出下阶段可执行建议；所有长期记忆均区分「待确认（Staged）」与「已确认（Confirmed）」，可随时审查、纠错或锁定。

<p align="center">
  <img src="docs/assets/maieutor-graph.png" alt="启问多领域知识星图 Knowledge Nebula" width="49%" />
  <img src="docs/assets/maieutor-report.png" alt="启问动态学习报告与节律分析" width="49%" />
</p>

---

## 系统架构与技术栈

### 整体分层架构

```mermaid
flowchart TB
    subgraph Client["客户端与外部入口层"]
        Web["Web 工作台<br/>React 18 · TypeScript · Vite · IndexedDB 离线同步"]
        Desktop["Windows 桌面端<br/>Electron · 启动画面 · 自动更新 · 本地后端托管"]
        Ext["外部协同生态<br/>ChatGPT MCP / OAuth · Obsidian 定时同步"]
    end

    subgraph Gateway["API 与协议网关层 (FastAPI · Uvicorn)"]
        REST["REST API & SSE 流式引擎<br/>JWT 认证 · 速率限制 · 流式中途转向"]
        MCP["Streamable HTTP MCP Server<br/>OAuth 2.0 / PAT · 外部学习记忆桥接"]
    end

    subgraph Core["核心智能与教学引擎 (app/services & app/agents)"]
        Coach["主动学习教练 Agent<br/>策略引擎 · 人格预设 · 红线护栏 · 草稿确认"]
        Skills["Skill & 副线程引擎<br/>10+ 内置 Skill · 划词追问小窗 · 盲点蒸馏"]
        RAG["混合 RAG 检索引擎<br/>语义分块 · pg_trgm 稀疏过滤 · 向量召回 · RRF · 重排"]
        Loop["学习闭环与调度引擎<br/>路线画布 · FSRS 调度 · 延迟复测 · 五维证据画像"]
    end

    subgraph AI["AI 模型与工具路由层 (app/ai)"]
        Router["多场景模型路由<br/>主对话 / 快模型蒸馏 / 向量化 / 重排独立配置"]
        Providers["多协议 Provider 适配<br/>OpenAI · Claude · Gemini · DeepSeek · 硅基流动 · Ollama / LM Studio"]
        WebTools["安全外部工具<br/>多源联网搜索 · 缓存 · SSRF 安全网页剪藏"]
    end

    subgraph Storage["规范存储与异步投影层"]
        SQL[("Canonical SQL 数据库<br/>SQLite (本地) / PostgreSQL 16 (生产)<br/>88 版 Alembic 迁移")]
        Vector[("向量与文件存储<br/>ChromaDB · 本地加密上传卷")]
        Outbox["Projection Outbox & 后台 Worker<br/>检索投影 · 记忆巩固 · 会话摘要 · 外部事件收件箱"]
        Graph[("可选图扩展后端<br/>Neo4j 路径查询 · Graphiti 时态切片")]
    end

    Web -->|REST / SSE| REST
    Desktop -->|本地回环| Web
    Ext -->|MCP / OAuth| MCP

    REST --> Coach
    REST --> Skills
    REST --> RAG
    REST --> Loop
    MCP --> Coach
    MCP --> Loop

    Coach --> Router
    Skills --> Router
    RAG --> Router
    Router --> Providers
    Coach --> WebTools

    Coach --> SQL
    Loop --> SQL
    RAG --> SQL
    RAG --> Vector
    SQL --> Outbox
    Outbox --> Vector
    Outbox -.->|可选灰度| Graph
```

### 核心学习闭环与数据流

```mermaid
flowchart LR
    A["1. 资料输入<br/>PDF / Office / ZIP / 网页剪藏 / Obsidian"] --> B["2. 知识建库<br/>语义分块 · 混合 RAG · 概念抽取"]
    B --> C["3. 深度共学<br/>苏格拉底 / 费曼教练<br/>思维导图 + 划词小窗"]
    C --> D["4. 确认式沉淀<br/>先生成草稿 -> 用户确认<br/>笔记 / 错题 / 记忆卡 / 路线"]
    D --> E["5. 专注与提取<br/>墨砚番茄钟 · FSRS 间隔复习<br/>主动回忆与延迟独立复测"]
    E --> F["6. 证据回流<br/>更新五维掌握度与知识星图<br/>驱动明日「今天这一件事」"]
    F -.->|闭环演化| C
```

### 核心技术栈

| 层级 | 技术选型 |
| --- | --- |
| **前端工作台** | React 18、TypeScript 5、Vite、React Router 6、TanStack Query、Zustand、CSS Modules + Design Tokens |
| **内容与可视化** | 自研 MindmapCanvas、Mermaid、沙箱 HTML/SVG、PDF.js（页码精读）、ECharts、KaTeX、Toast UI Editor、Dexie (IndexedDB 离线同步) |
| **后端服务** | Python 3.10+、FastAPI、Uvicorn、Pydantic Settings、MCP Streamable HTTP |
| **数据与检索** | SQLAlchemy 2 Async、SQLite（本地）/ PostgreSQL 16 + `pg_trgm`（生产）、Alembic、ChromaDB、可选 Neo4j / Graphiti |
| **AI 协议与模型** | 统一编解码适配 OpenAI (Chat / Responses)、Anthropic Messages、Google Gemini、DeepSeek、硅基流动、Ollama、LM Studio |
| **桌面端与部署** | Electron（含独立启动画面、日志轮转与自动更新）、Docker Compose、GHCR 预构建镜像、GitHub Actions CI & Secret Scan |

### 仓库核心目录

```text
Maieutor/
├── backend/                  # FastAPI 后端、学习闭环服务、混合 RAG、MCP Server 与 Alembic 迁移
│   ├── app/ai/               # 多协议 Provider 编解码、模型目录、工具路由与检索服务
│   ├── app/agents/           # Agent Kernel 与学习计划执行器
│   ├── app/mcp/              # ChatGPT MCP Server、OAuth 鉴权与学习导入协议
│   ├── app/models/           # SQLAlchemy 规范领域模型
│   ├── app/routers/          # 分领域 REST / SSE API 路由
│   ├── app/services/         # 教练策略、混合检索、FSRS、学习路线、划词小窗、Outbox Worker
│   └── alembic/versions/     # SQLite / PostgreSQL 统一增量迁移脚本
├── frontend/                 # React + TypeScript 学习工作台与官网 Landing Page
│   └── src/features/         # 按领域组织：landing / today / coach / roadmap / materials / focus / cards / graph / report / memory / settings
├── desktop/                  # Windows Electron 桌面端壳、后端生命周期托管与自动更新
├── integrations/             # 外部生态集成插件（如 DSH-Maieutor MCP 桥接）
├── docs/                     # 架构决策 ADR、技术基线、部署与备份运维指南及预览资源
└── docker-compose*.yml       # 本地自部署、GHCR 预构建镜像与公网反向代理编排配置
```

---

## 5 分钟自己部署

### 方式一：Windows 桌面版（开箱即用，免配置环境）

前往 [GitHub Releases](https://github.com/wlohf/Maieutor/releases/latest) 下载最新的 **`Maieutor-Setup-x.y.z.exe`** 安装包，双击即可在本地运行（内置 SQLite 与后端服务，无需安装 Python / Node.js / Docker）。

### 方式二：预构建 Docker 镜像（推荐，免本地编译）

准备 Docker 与 Docker Compose，克隆仓库并拉取 GHCR 预构建镜像即可启动：

```bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.prebuilt.yml -f docker-compose.local.yml up -d
```

### 方式三：拉源码本地构建

```bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

配置 `.env` 时请务必修改 **`DB_PASSWORD`**（强随机数据库密码）和 **`SECRET_KEY`**（至少 32 位随机密钥，可用 `python -c "import secrets; print(secrets.token_urlsafe(48))"` 生成）。**切勿将 `.env` 提交到 Git。**

启动完成后访问 [http://localhost](http://localhost) 注册账号（全新安装的首位注册用户自动成为管理员）。

### 方式四：本地开发环境运行

```bash
# 1. 启动后端（默认使用本地 SQLite，自动执行迁移）
cd backend && python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 2. 另开终端启动前端
cd frontend && npm install && npm run dev
```

### 在网页中配置 AI 模型与工具路由

- **快捷接入**：首次登录引导或进入 **「设置 → AI 模型」**，可直接选择 **DeepSeek / OpenAI / Claude / 硅基流动 / Ollama / LM Studio** 快捷预设，填入 API Key（或本地服务地址）并一键测试连通性。
- **按场景分流**：可在工具路由面板分别为「主对话」「划词/摘要快模型」「向量 Embedding」「Cross-Encoder 重排」配置不同模型或直连凭据，兼顾质量与成本。
- **Docker 连接宿主机本地模型**：连接宿主机 Ollama / LM Studio 时，将接口地址设为 `http://host.docker.internal:11434/v1`，并在 `.env` 中设置 `ALLOW_PRIVATE_AI_ENDPOINTS=true`。

公网 HTTPS 部署、反向代理、备份恢复与生产安全检查请阅读 [部署指南](docs/deployment.md) 与 [备份与恢复](docs/daily-backup.md)。

---

## 常见问题

<details>
<summary><strong>1. 必须配置 API Key 才能使用吗？</strong></summary>

不需要。资料管理、PDF/Markdown 精读、学习计划、墨砚番茄钟、错题本、FSRS 记忆卡、知识星图及示例体验都不依赖模型 Key。只有在启问内使用原生 AI 教练对话、语义向量检索或快模型蒸馏时才需要配置自己的模型服务；此外也可通过 **ChatGPT MCP** 复用已有的 ChatGPT 入口。
</details>

<details>
<summary><strong>2. 怎样设置首位管理员、管理注册方式？</strong></summary>

全新安装时首位注册用户自动成为管理员；**已有用户的实例不会自动提升任何人**，管理员需在服务器执行 `python -m app.cli.accounts promote <用户名>`（Docker 下加 `docker compose exec backend`）。之后可在「设置 → 用户管理」切换开放注册、仅邀请码或关闭注册，并管理邀请码与重置链接（不依赖 SMTP）。
</details>

<details>
<summary><strong>3. 忘记密码或开启邮件找回怎么办？</strong></summary>

- **无邮件服务时**：联系管理员在「设置 → 用户管理」生成一次性重置链接。管理员本人忘记密码时，在服务器执行 `docker compose exec backend python -m app.cli.accounts reset-link <用户名>` 或 `set-password <用户名>`。重置成功后旧会话自动失效。
- **开启邮件服务（可选）**：在部署 `.env` 中配置 `SMTP_HOST`、`SMTP_FROM`、`PUBLIC_BASE_URL` 及对应 `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_SECURITY`（`starttls` / `ssl` / `none`）并重启后端，即可在用户管理页发送测试邮件。
</details>

<details>
<summary><strong>4. 如何导出全部学习数据或安全注销账号？</strong></summary>

登录后进入 **「设置 → 账号 → 你的数据」** 即可导出学习记录、笔记与上传原件（导出 ZIP 默认 24 小时内有效，不含密码与 API Key）。

如需注销，在同页「危险操作」输入密码和精确用户名确认：账号立即停用，在线 SQL、向量/图谱投影和上传文件通过可恢复作业清理，失败保留状态并可重试。历史备份保留不超过 14 天（自部署管理员须启用定时清理）；恢复旧库后应保留独立的 `data/account_deletions.jsonl` 并执行 `python -m app.cli.accounts reapply-deletions` 重放注销记录，详见 [备份与恢复](docs/daily-backup.md)。
</details>

<details>
<summary><strong>5. 学习数据保存在哪里？如何升级？</strong></summary>

自部署实例的所有数据均保存在你配置的数据库和 Docker 数据卷中。备份、安全策略与版本升级由部署者自主掌控，详见 [部署指南](docs/deployment.md)。如果仓库暂未发布桌面更新清单，应用会安静跳过检查，不影响任何功能。
</details>

---

## 文档与贡献

- [文档总导航](docs/README.md) · [技术基线](docs/technical.md) · [部署指南](docs/deployment.md) · [安全说明](docs/security.md) · [贡献指南](CONTRIBUTING.md)
- Windows 本地一键启动请查看 [启动指南](启动指南.md)。

## 社区支持
[LINUX DO](https://linux.do/)：交流使用经验、反馈问题与建议。

## 许可证

本项目基于 [MIT License](LICENSE) 开源：在保留版权和许可证声明的前提下，你可以自由使用、修改、复制、分发及用于商业用途，且不强制要求公开基于网络服务所做的修改。

> **名字的由来**：「启」源自《论语》“不愤不启，不悱不发”；**Maieutor** 源自苏格拉底的产婆术（*maieutics*）——不直接把结论塞给你，而是用恰到好处的追问，帮助你把知识真正想明白。
