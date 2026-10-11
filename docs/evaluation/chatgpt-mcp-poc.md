# ChatGPT MCP 学习桥接 PoC 验证指南

> 状态：服务端与自动化测试已完成（2026-10-02）；M1“记忆来源与 checkpoint”后端与自动化测试已完成（2026-10-03，2026-10-04 本地提交 `be5c008`、未推送，未部署到正式环境，只加载进了临时 PoC）；M2“OAuth + 用户隔离”后端、确认页与“已连接应用”页面及自动化测试已完成（2026-10-04，2026-10-06 本地提交、未推送），临时 PoC 的 Web 入口已开启 OAuth，待真机连接。“收尾 @ 一次”能否在真实 ChatGPT 上补齐聊天记录、ChatGPT 是否会按要求附带 `checkpoint`，都尚未验证。本文用于验证 ChatGPT 平台侧真实行为，不代表生产 OAuth 已完成。

## 当前已实现

- Streamable HTTP MCP：`/api/mcp`，3 个工具
- `search_context`：复用 `RetrievalRouter`
- `get_learning_state`：确定性学习状态快照，不新增 LLM 调用
- `sync_conversation`：保存当前 ChatGPT 对话里已完成的问答；读取 `_meta["openai/session"]`，外部 session -> 原生 `ChatConversation / ChatMessage`
- 每个工具的返回都带 `conversation_sync`（已保存轮数 `stored_turns`、锚点 `anchor`、下一步指令）；没有 `openai/session` 时为 `null`，读工具不会因此报错
- 宽容合并：按用户文本对齐（忽略大小写、空白、标点和 ChatGPT 应用标签），可以接受“从锚点起发”“只发新增”“整段历史”“文字被轻微改写”；已保存文字不会被覆盖
- 没有重叠时仍然保存，返回 `continuity: unverified` 和 `previous_anchor`，提示模型补发中间缺口；返回 `stored_turns` 让模型核对自己看到的轮数，少于它看到的就补发一次，重发没有新增内容则明确叫停
- 不设固定 turn 数量上限；快照由 MCP 请求体字节数限制，过大的对齐请求会被拒绝而不是卡住
- 删除原生外部会话后保留 tombstone，避免旧窗口重新创建会话
- 每次工具调用一行审计日志（logger `mnemox.mcp`）：工具、短 session 摘要、耗时、轮数/字数、合并结果；不记录聊天与查询内容
- 认证：配置 `PUBLIC_BASE_URL` 后支持 OAuth，每个用户在 ChatGPT 里授权自己的 Mnemox 账号（规格书 11.1）；开发阶段仍接受 Mnemox 登录 JWT 和显式的开发测试身份模式
- 旧的 `commit_turn`、`sync_chat_state` 已移除，原因见下一节
- 记忆来源（每个用户二选一，默认 `internal`，`GET/PUT /api/external-chat/settings`）：`internal` 由 Mnemox 里配置的 AI 提炼，每次同步后台至多 1 次抽取 + 至多 1 次反思，没配置 AI 提供方时走规则兜底；`mcp` 由 ChatGPT 在 `sync_conversation` 里附带可选的 `checkpoint`（摘要、提问、困惑、误解、带逐字引用的记忆候选、复习题），Mnemox 侧 0 次模型调用、0 次向量计算
- `checkpoint` 经过校验才落库：数量和长度有上限，引用必须在已保存的聊天里逐字出现（长期目标/风格/偏好的引用只能来自用户的话），保留键和你已忽略的键被丢弃，被丢弃的原因随返回告诉模型；通过的内容只生成待确认记忆，误解变成一条待确认记忆加一个明天到期的复习项，同一份 checkpoint 重发是空操作
- `conversation_sync` 在 `mcp` 来源下多出 `checkpointed_turns`、`unsummarized_turns`、`checkpoint_due`（累计 5 轮未总结时为真）

当前 PoC **尚未**接入：真实 ChatGPT 的 OAuth 连接验证（确认页和“已连接应用”页面已完成，测试步骤见[真机临时测试实例](chatgpt-mcp-live-poc.md)的“OAuth 连接测试”；旧的免登录入口仍以固定测试用户工作）、MCP Apps Widget、写入类的意图工具（创建任务/目标等），也不会为同步来的聊天自动识别错题。学习活动事件只有每次提炼或每份 checkpoint 一条聚合的 `ai.question.asked`。`mcp` 来源下 ChatGPT 不带 checkpoint 就没有任何记忆产出，也不会回退到 `internal`。

## 为什么是“接触时补齐”

2026-09-30 的真机日志显示：3 个真实 ChatGPT 对话里，只有 @Mnemox 的那条消息会调用 Mnemox，没有 @ 的追问一次请求都没有（全天 17 次请求，只有 3 次成功写入）。OpenAI 帮助文档对应的说法是应用选择只对使用它的那条消息生效，后续需要再次 @。目前没有每轮回调或对话记录接口，所以“每轮自动 `commit_turn`”在 ChatGPT 普通聊天里不成立，服务端也无法让一个没被调用的工具补记。

因此 Mnemox 改为在被调用的那一刻把缺的前文一次补齐，并明确边界：**ChatGPT 普通聊天无法逐轮全自动同步；能做到的是每次 @Mnemox 时补齐之前的聊天，建议学习结束时 @ 一次收尾。** 补得是否完整取决于 ChatGPT 的模型是否照指令把完整历史逐字发来，这只能靠真机验证。

## 先做本地/私有验证

默认配置 `MCP_ENABLED=false`，不会暴露 MCP。

正常 Bearer 模式：

```env
MCP_ENABLED=true
MCP_DEV_NO_AUTH=false
```

开发测试模式只能用于一次性测试账号和私有/临时入口：

```env
ENVIRONMENT=development
MCP_ENABLED=true
MCP_DEV_NO_AUTH=true
MCP_DEV_USER_ID=<一次性测试用户 ID>
```

`MCP_DEV_NO_AUTH=true` 会把指定用户的数据暴露给所有能访问该 MCP URL 的调用方；生产环境或设置了 `DB_PASSWORD` 时配置会直接拒绝启动。不要把真实主账号用于该模式。

如果通过临时 HTTPS 域名测试，把域名加入 `MCP_ALLOWED_HOSTS`，例如：

```env
MCP_ALLOWED_HOSTS=["localhost","localhost:*","127.0.0.1","127.0.0.1:*","your-temporary-host.example.com"]
```

重启后，公网 MCP URL 为：

```text
https://<你的临时域名>/api/mcp
```

测试结束立即关闭临时入口，并把 `MCP_ENABLED` 或 `MCP_DEV_NO_AUTH` 恢复为 `false`。

## ChatGPT 真实 PoC 重点观察

不要只验证“能调用工具”，至少用一个 7 轮以上的真实学习对话做 @ / 非 @ 实验（操作步骤见[真机临时测试实例](chatgpt-mcp-live-poc.md)），并记录：

1. `search_context` 是否能读到正确用户的资料、笔记、记忆、概念与学习状态。
2. 同一 ChatGPT Conversation 多次 tool call 的 `openai/session` 是否稳定映射到同一个 Mnemox Conversation。
3. **收尾 @**：先不 @ 聊几轮，最后 @Mnemox 同步，是否把前面所有轮次一次保存，顺序正确，文字与页面一致（不是摘要）。
4. 模型是否只发了一部分历史（2026-09-30 真机里它在 7 轮中只发了最后 3 轮）；返回的 `stored_turns` 核对是否让它补发。
5. 再次 @ 同步是否 0 条重复写入。
6. 每次写入是否要人工确认；收尾一次最多 1 次确认视为可接受，每轮都要确认则体验不通过。
7. 长对话（20 轮以上）模型是否还会完整、逐字发送，还是开始省略或概括。
8. 同步后的会话能否直接从 Mnemox `/conversations/:id` 打开，顺序、Markdown 和分页是否正常。
9. `mcp` 记忆来源下，ChatGPT 是否在累计 5 轮后或你说“总结这次学习”时真的附带 `checkpoint`；引用是否逐字（被 `evidence_not_found` 丢弃的比例）；`anyOf [Checkpoint, null]` 这种可选对象参数它能否正确填写。步骤和判定见[真机临时测试实例](chatgpt-mcp-live-poc.md)的“真机实验二”。

10. （确认页做好之后）OAuth 连接：ChatGPT 添加连接时能否自动发现授权地址；它取的是 `https://chatgpt.com/oauth/client.json`（固定回调）还是带 callback id 的客户端文档；元数据只声明 `none` 时它是否照此换令牌（它的客户端文档声明的是 `private_key_jwt`）；令牌过期后是否自动刷新；断开或 scope 不够时是否弹出重新连接。

判定：第 3、6 条任一不通过，说明“收尾 @”在 ChatGPT 上不可靠，应改走确定性路径（ChatGPT 官方数据导出导入，或浏览器扩展），不要继续调整提示词。第 9 条不通过只影响可选的 `mcp` 记忆来源（默认的 `internal` 不依赖 ChatGPT 配合）：这时保留 `internal`，是否简化 checkpoint 或改用技能包装，另行决定。第 10 条里如果 ChatGPT 坚持用 `private_key_jwt`，就把“签名校验”从“正式开放前”提前到下一步。

## 当前服务端验收结果（2026-10-02）

只覆盖服务端与自动化测试，**不包含真实 ChatGPT**：

- 合并引擎 `tests/test_external_chat_service.py`（38 个测试，真实 SQLite）：对齐规则、重复短消息按出现次序对齐、顺序不交叉、改写文字、前缀与中间缺口原地修复（已保存行与时间不变）、删除 tombstone、用户隔离、并发同步只存一次、过大对齐被拒绝。另有一个“接触模式回放”：9 轮对话在第 1/4/7 轮被 @，模型分别按“从锚点起发 / 只发新增 / 整段历史 / 改写锚点 / 过期锚点”发送，最终都是同样的 6 轮已保存、没有重建；对话结束再补发第 6–9 轮，得到完整 9 轮。
- MCP 传输层 `tests/test_mcp_bridge.py`（当时 11 个测试 + 子测试，M1 之后共 23 个）：通过真实 Streamable HTTP（`httpx.ASGITransport` 挂载 `/api/mcp`）调用 3 个工具，检查工具 schema 严格（不接受 `external_session_id` 之类参数）、`conversation_sync` 出现在每个工具返回的最前面、无 `openai/session` 时的可读错误、非法参数不写库、审计日志不含用户/助手/查询/异常文本。
- 对 MCP 服务端做了 15 个人为破坏（如去掉审计、放宽 schema、改掉错误包装），测试全部能发现。

## M1 服务端验收结果（2026-10-03）

同样只覆盖服务端与自动化测试，**不包含真实 ChatGPT**：

- checkpoint 契约与落库 `tests/test_external_chat_checkpoint.py`（28 个测试）：数量和长度上限、逐字引用校验（找不到/只在助手侧/太短）、保留键、重复键、已被用户忽略的键、幂等重发、0 次模型调用、两个用户互不影响。
- 内部 AI 提炼 `tests/test_mcp_enrichment.py`（11 个测试）：只处理最后一轮、合并排队、后台某一步失败只记录异常类名且不阻塞后面的步骤、执行时重新检查记忆来源（已切到 `mcp` 则什么都不做）、没有 AI 提供方时走规则兜底。
- MCP 传输层 `tests/test_mcp_bridge.py`：`sync_conversation` 的 schema 里 `checkpoint` 是可选且严格的，未知字段与顶层多余参数都被拒绝；checkpoint 在 `internal` 下被忽略、在 `mcp` 下落库；审计日志只有计数。
- 设置接口 `tests/test_external_chat_settings_api.py`（4 个测试）：必须登录、默认 `internal`、非法值被拒绝且不改动、用户之间互不可见。
- 迁移 `tests/test_external_chat_checkpoint_migration.py`（3 个测试）：35→36 保留已同步的聊天且不给任何人写入设置行（沿用默认 `internal`），数据库层拒绝非法来源和非法覆盖轮数，降级再升级可重复。
- 全量后端回归 `993 passed, 52 skipped, 96 subtests passed`，仅排除 `tests/test_transaction_ownership_architecture.py`。该文件单独运行有 1 项失败，违规点是另一个会话正在修改的 `agent_memory_learning_service.run_agent_memory_learning_if_due`，与本次改动无关；M1 新增的服务都没有调用 `.commit()`。
- 一次性真实进程验证（未入库）：在 PoC 数据库副本上，经真实 HTTP JSON-RPC 走完 26 项检查——默认 `internal` 的后台提炼只产生一条事件、中途切到 `mcp` 后 6 轮时提示需要 checkpoint、一份含编造引用的 checkpoint 只保存了可核实的那条并报告丢弃原因、重发为空操作、切回 `internal` 后 checkpoint 又被忽略、日志中没有聊天内容和异常堆栈。
- 临时 PoC 已升级到迁移 `20260930_36`，各表行数与升级前备份一致；设置表为空，所以仍是默认 `internal`。

## M2 服务端验收结果（2026-10-04）

同样只覆盖服务端，**不包含真实 ChatGPT**：确认页前端还没做，真实连接现在走不完。

- OAuth 专项 `tests/test_mcp_oauth.py`（34 个测试）：
  - 用官方 MCP SDK 自带的 OAuth 客户端，从 401 开始走完发现、客户端文档、授权、确认、换令牌、调用工具、自动刷新，`iss` 由 SDK 自己校验；
  - 授权地址：不在白名单的客户端、内容对不上的客户端文档、未登记的回调地址都只显示错误、不跳转；其余错误带 `state` 和 `iss` 跳回；
  - 确认请求只能决定一次、过期作废，并且只能在打开授权地址的那个浏览器里查看和同意；
  - 换令牌校验客户端、回调地址、PKCE 和 resource；授权码重放、刷新令牌重放都会作废整条连接；刷新只能缩小 scope；超过连接时长要重新连接；库里只存哈希；
  - Mnemox 换了对外地址后旧令牌失效；连接被标记撤销后，没逐个撤销的令牌也不能用；scope 不够时返回重新授权提示而不执行工具；
  - 登录 JWT 暂时仍可用；OAuth 令牌打不开网页 API；两个用户的数据、连接和同名 ChatGPT 会话互不影响；审计日志带连接编号，但没有任何令牌和聊天内容。
- 客户端白名单与文档抓取 `tests/test_mcp_oauth_clients.py`（9 个测试）：通配只匹配一段路径；不在白名单的地址从不请求；不跟随跳转；文档过大、不是 JSON、client_id 对不上、回调不是 https 都拒绝；按缓存头缓存；主机不可达时短期沿用上次的合格文档，但从不沿用被拒绝的文档。
- 迁移 `tests/test_mcp_oauth_migration.py`（2 个测试）：36→37 不动现有数据；数据库层约束生效；删除账号时连接和令牌一起删除；可降级再升级。
- 后端全量回归 `1039 passed, 52 skipped, 140 subtests passed`（仍只排除另一个会话正在修改的事务归属测试；OAuth 服务没有调用 `.commit()`）。
- 变异检查：在副本上把 39 处安全检查逐一改坏，38 处都有测试失败。剩下 1 处是刷新令牌重放的第一道检查：去掉它后，后面的一次性占用更新照样发现重放并作废连接，行为不变。
- 真实进程演练（一次性脚本，未入库）：在 PoC 库副本上起独立实例（迁移 36→37 正常）；服务端实时抓取 chatgpt.com 上真实的 ChatGPT 客户端文档；官方 SDK 客户端完成连接、同步一轮聊天、透明刷新；重放旧刷新令牌后连接作废；19 项检查全过，日志里没有令牌和聊天内容。
- 临时 PoC 已迁移到 `20261004_37`，各表行数与升级前备份一致；PoC 上的 OAuth 仍关闭。

## 更正：此前的“V2 公网实测”不是 ChatGPT

2026-09-30 的旧版本写过“V2 公网实测”以及“第一次真实 7 轮 PoC 会话已由 3 turns 原地修复为 7 turns”。那些是在本机用脚本经公网隧道重放的请求（日志里的来源地址是本机自己的 IPv6，不是 ChatGPT 的出口），只能说明当时的服务端合并逻辑可用。ChatGPT 自己从未完整发送过一次全量快照：它在 7 轮对话里只发过最后 3 轮。
