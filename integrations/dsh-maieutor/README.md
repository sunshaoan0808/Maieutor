# 启问学习记忆 × DSH（本地候选包）

**让你的大肥鱼记住你学到哪了。**

这是 Mnemox（启问）与 DeepSeek Harness（DSH）的 Cordis 插件：从用户授权的学习记录生成简短学习接续卡，提供只读 MCP 工具，并在用户**明确开启**的情况下把完整回合的用户提问与助手可见回答同步回启问。

## 三步连接

**1. 先部署启问的阶段六版本。** 必须先完成数据库迁移 `20261113_68` 并启动 MCP 服务；后端设置 `MCP_ENABLED=true`，公网连接须使用 HTTPS 并配置 `PUBLIC_BASE_URL`。实际 MCP 地址是 `https://你的启问域名/api/mcp`。**本地候选包尚未对生产环境部署。**

**2. 在启问创建一次性连接令牌。** 登录 →「设置」→「已连接应用」→「连接令牌」。备注例如「我的 DSH」，有效期选 30/90 天或永不过期。若只阅读学习数据，选择 `mnemox.read`；若准备开启自动回合同步，同时选 `mnemox.sync`。完整 `mxp_…` 令牌只显示一次，保存后无法找回；丢失时撤销旧令牌并重新创建。

**3. 安装 DSH 包并设置环境变量。** 本包与 `@deepseek-ai/dsh` **0.2.2-rc.1** 和 Cordis **4.1.0** 的接口进行了编译与本地工具验证。推荐先在临时 profile 试用，不要直接覆盖正在运行的 DSH。

```bash
# 将绝对路径换成实际克隆的仓库目录
DSH_PLUGIN_DIR=/absolute/path/to/mnemox/integrations/dsh-maieutor

# 使用真实 DSH 自带的 pnpm 插件管理命令（使用其 profile）
dsh plugin --profile tui add "$DSH_PLUGIN_DIR"

# MCP 地址必须与用户部署的 Mnemox 对应；非本机建议 HTTPS
export MNEMOX_MCP_URL='https://example.com/api/mcp'
read -rsp 'Paste Mnemox mxp_ token: ' MNEMOX_MCP_TOKEN; echo
export MNEMOX_MCP_TOKEN

# 默认不自动同步对话；本人决定打开后才改为 true
export MNEMOX_SYNC_ENABLED=false

dsh tui --patch "$DSH_PLUGIN_DIR/cordis.patch.yml"
```

`cordis.patch.yml` 插入两个 Host 插件：`@deepseek-ai/dsh-mcp-client` 把服务注册成 `mcp__maieutor__get_today_brief`、`mcp__maieutor__get_due_reviews` 等工具；`@local/dsh-maieutor` 注入接续卡并在显式允许时同步已完成回合。你也可以通过 DSH 自身的插件管理界面启用这个 bundle；不要重复启用两份。

> **安全边界**：模型能调用的 DSH MCP 工具请求始终带 `X-Mnemox-Read-Only: 1`，服务端强制剔除同步权限；即使令牌本身拥有同步权限，模型调用 `sync_conversation` 也会失败。插件只有在 `MNEMOX_SYNC_ENABLED=true` 时，才在完整回合结束后单独发送同步请求。关闭这个开关或撤销令牌后，不会再主动上传后续对话；已保存的数据不会自动删除。

## 行为和隐私

- **首次接续卡**：只从当前启问账号的进行中任务、到期复习和上次客观评估提取证据；不超过 600 字。没有证据或网络不可用时不注入、不编造进度。
- **后续注入**：只有用户明确提到学习、复习、概念等学习话题才尝试读取；普通闲聊不注入。
- **自动同步**：默认为 **关闭**。开启后，仅上传单个已完成回合的**真实用户纯文本输入**和**最终可见助手文字**。不上传工具调用/结果、推理/思考内容、系统或开发者提示、接续卡注入内容、附件或令牌。
- **断网/重试**：进程运行期间按回合顺序排队，失败退避重试；相同 `turn/end` 不会重复入队，每次增量提交附上一轮服务端已确认的回合，只有收到 `continuity=verified` 才推进发送队列。队列最多 80 回合，超限不上传并写不含内容的警告。**当前队列只在内存**，如果进程直接崩溃而待发回合仍未送达，无法保证跨进程自动恢复；这也是正式上线前需要进一步确认的边界。
- **权限隔离**：以每个 DSH profile 的令牌绑定一个启问账号；不同用户不要共用令牌。令牌撤销/过期后，下次请求返回 401；自动同步因权限错误会停下并提示重连。若想绝对避免拥有同步能力，创建只包含 `mnemox.read` 的令牌。
- **模型费用**：生成学习卡不调用 LLM。若开启同步，启问的既有记忆提炼链路可能按照用户自己配置的模型产生费用；插件自身不购买或调用模型。

## 快速验收

1. 打开 DSH，尝试调用 `mcp__maieutor__get_today_brief`；无待学证据时应返回空卡，不虚构任务；`mcp__maieutor__get_due_reviews` 仅提供数量、题名/概念，不含答案。
2. 关闭 `MNEMOX_SYNC_ENABLED` 发起学习与闲聊，对话不应写入启问。明确设置为 `true` 并重启 DSH 后，完成两轮纯文本对话：在启问的记忆/对话页核对账号、会话和内容。重复相同回合不应产生新记录。
3. 在启问撤销令牌：DSH 下次请求应显示 401/鉴权失败；重新创建并替换 token 才能恢复。不要复制日志、环境变量或含明文 token 的 DSH 配置诊断输出给他人。

## 开发验证（独立环境）

在临时目录安装 `@deepseek-ai/dsh@0.2.2-rc.1`，用 `tsc -p tsconfig.json` 编译；`node --test test/*.test.mjs` 验证真实 DSH 库对象与模拟事件。已通过 `dsh plugin --profile headless add /absolute/path/to/this/package --offline` 在隔离 profile 装包，并以 `dsh --profile headless --patch /absolute/path/to/cordis.patch.yml --dump-config` 验证插件配置构成。**这些测试不等于已用收费模型完成真实聊天闭环，也不等于已经生产部署。**

发布到 GitHub 并添加 `dsh-plugin` 话题、公开 npm、线上安装和含真实模型的端到端验收，均须另获授权。
