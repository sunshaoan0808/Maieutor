<div align="center">

[English](README.en.md) · **中文**

<img src="frontend/public/favicon.svg" alt="启问 Maieutor 标志" width="68" />

# 启问 Maieutor

**不替你学，教你会学。** · *Learn how to learn*

**启问接入你已有的资料和工具，看懂你是怎么学的，再给你配最适合你的学习方法。**

开源、可自部署的 AI 学习教练，原名 Mnemox。

[在线体验](https://maieutor.wlohf.com) · [自己部署](#5-分钟自己部署) · [文档](docs/README.md) · [MIT 许可证](LICENSE)

</div>

## 界面预览

以下是实际应用的登录和注册界面截图。「示例数据 → 今天 → 证据 → 复习」的完整动图，需要隔离环境验收通过后再补充，录制不使用线上账号。

<p align="center">
  <img src="docs/assets/maieutor-login.png" alt="启问登录页" width="49%" />
  <img src="docs/assets/maieutor-register.png" alt="启问注册页" width="49%" />
</p>

## 三个亮点

- **会追问，不直接给答案**：通过苏格拉底式追问与费曼复述，帮助你自己形成理解。
- **记得你卡在哪里**：结合资料、错题、计划和复习记录，安排今天最值得做的一件事，提醒到期内容。
- **建议可以追溯，写入前先问你**：查看学习记录中的依据，笔记、任务、错题等先起草，确认后才保存。

**也能和 ChatGPT 一起用**：在 ChatGPT 里学习，通过 MCP 连接启问，让对话成为待确认的学习记忆和复习线索。这一入口不必另外配置启问的模型 Key。

## 5 分钟自己部署

### 方式一：预构建 Docker 镜像（推荐，免本地编译）

准备 Docker 和 Docker Compose，拉取仓库配置后直接启动 GHCR 预构建镜像：

~~~bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.prebuilt.yml -f docker-compose.local.yml up -d
~~~

### 方式二：拉代码本地构建

~~~bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
~~~

配置 `.env` 时请修改 **DB_PASSWORD**（强随机数据库密码）和 **SECRET_KEY**（至少 32 位的随机密钥）。可用 Python 生成密钥：<code>python -c "import secrets; print(secrets.token_urlsafe(48))"</code>。不要把 `.env` 提交到 Git。

启动后访问 [http://localhost](http://localhost) 并注册（全新安装的首位注册用户自动成为管理员）。

**AI 在网页里配置**：首次登录引导或「设置 → AI 模型」里可直接选择 **DeepSeek / OpenAI / Claude / 硅基流动 / Ollama / LM Studio** 快捷预设，粘贴 API Key（或本地模型地址）并测试连接即可提问。如在 Docker 中连接宿主机 Ollama / LM Studio，请将地址设为 `http://host.docker.internal:11434/v1` 并在 `.env` 中设置 `ALLOW_PRIVATE_AI_ENDPOINTS=true`。

公网部署与生产安全配置见 [部署指南](docs/deployment.md)。

## 功能一览

- **学习教练与图表渲染**：多轮对话、10 个内置学习 Skill（`/mindmap` 思维导图、`/diagram` 原理图解、`/deepread` 原文精读、`/feynman`、`/socratic`、`/compare`、`/quiz` 等）、Mermaid 思维导图/流程图与沙箱 HTML/SVG 图文渲染、Skill 本地 `.md/.json` 拖拽导入。
- **临时概念追问小窗**：主线或原文划词即可开启独立小窗追问生僻术语，不污染主线记录；快模型提炼盲点，轻量告知主线并同步到「记忆卡」页一键制成 Anki 复习卡。
- **资料批量导入与右侧 PDF 精读**：支持单文件、嵌套文件夹、`.zip` 压缩包及网页 URL 安全剪藏导入（覆盖 PDF/Word/PPT/EPUB/Markdown/TXT）；对话页右侧可随时打开可调宽的 PDF 原件与原文精读分栏，支持点击引用页码 `[P.N]` 直跳 PDF 对应页及划词联动。
- **计划、专注与主动回忆**：今日行动、学习路线画布、番茄钟、错题本、FSRS 间隔复习卡与延迟独立复测闭环。
- **外部连接**：ChatGPT MCP / OAuth、本地 Ollama / LM Studio 与可选 Obsidian 同步。

## 常见问题

**必须配置 API Key 吗？** 资料、计划、专注、复习及示例数据不需要模型 Key。在启问里使用 AI 教练，需要自行配置模型服务；通过 ChatGPT MCP 可以复用已有的 ChatGPT 入口。

**忘记密码怎么办？** 如果站点还没有配置邮件服务，请联系管理员在「设置 → 用户管理」生成一次性重置链接。管理员自己忘记密码时，在服务器的 backend 目录执行 `python -m app.cli.accounts reset-link <用户名>`；Docker 部署执行 `docker compose exec backend python -m app.cli.accounts reset-link <用户名>`，只把生成的链接发给本人。也可在服务器使用 `set-password <用户名>` 安全交互式设置。重置成功后所有旧登录会话失效。

**如何开启邮件找回和验证？** 邮件功能是可选的。需要在服务器部署配置中同时设置 SMTP_HOST、SMTP_FROM 和 PUBLIC_BASE_URL，并根据邮箱服务商填写 SMTP_PORT、SMTP_USERNAME、SMTP_PASSWORD、SMTP_SECURITY（starttls、ssl 或 none），然后重启后端；没配置这三项就不会显示邮件找回/验证按钮，管理员仍然可以生成重置链接。不要把 SMTP 密码提交到 GitHub。启用后可在「设置 → 用户管理 → 邮件」发送测试邮件。正式上线前请先在隔离环境验证发信和链接地址。

**怎样设置第一个管理员、管理注册？** 全新安装时首位注册用户自动成为管理员；**已有用户的实例不会自动提升任何人**，管理员需在服务器执行 `python -m app.cli.accounts promote <用户名>`。之后可在「设置 → 用户管理」选择开放注册、仅邀请码或关闭注册，并管理用户、邀请码及重置链接。无 SMTP 也能使用这些管理功能。

**如何导出数据或注销账号？** 登录后进入「设置 → 账号 → 你的数据」可以导出学习数据、笔记与上传文件；导出 ZIP 默认 24 小时内可下载，不包含登录密码、API Key。要注销，进入同一页面的「危险操作」，输入密码和精确用户名确认。账号会立即停用，在线 SQL、向量图和上传文件按可恢复作业清理；处理失败会保留状态并重试，不会谎报删除完成。历史数据库备份按实际时间最多保留 14 天，**自部署管理员必须开启独立的备份过期清理定时器**。独立的 data/account_deletions.jsonl 注销日志不得随旧库快照一起覆盖，数据库恢复后应先用 python -m app.cli.accounts reapply-deletions 重放，再开放服务；详见 [备份与恢复](docs/daily-backup.md)。管理员还可执行 list-deletions、retry-deletion 和 delete 用户名 --yes 命令（仅在可信服务器控制台）。

**学习数据保存在哪里？** 自部署实例的数据保存在你配置的数据库和数据卷里。备份、安全和升级由部署者负责，详见 [部署文档](docs/deployment.md)。

**新仓库还没有发布更新怎么办？** 应用会安静处理不可访问的更新清单，不影响其他功能。

**想了解技术实现？** 请阅读 [技术基线](docs/technical.md)、[技术概览存档](docs/readme-technical-archive.md)、[贡献指南](CONTRIBUTING.md) 和 [文档导航](docs/README.md)。

## 许可证

[MIT License](LICENSE)：保留版权和许可证声明后，可以使用、修改、复制及分发，包括商业用途。MIT 不强制要求公开通过网络提供服务时所做的修改。

**名字的由来**：「启」来自《论语》“不愤不启”；Maieutor 来自苏格拉底的产婆术（*maieutics*）——用提问帮助学习者自己想明白。
