# ChatGPT MCP 真机临时测试实例

> **2026-10-07 状态**：真实 ChatGPT 已通过 OAuth 连上本机正式部署（`https://mnemox.wlohf.com/api/mcp`），读取与 3 轮聊天同步均已跑通。临时实例（两个服务和两条快速隧道）已关闭，临时库里的测试数据（合成的三本财商书资料、笔记、记忆、知识点，以及之前从 ChatGPT 同步来的 3 段聊天和对应的会话关联）已原样迁入正式环境的 `test` 测试账号，临时库随后删除。以后的真机测试直接用正式部署和 `test` 账号，见下文“OAuth 连接测试”。下面关于临时实例的步骤仅作为重新搭建时的参考。

仓库提供 `backend/scripts/mcp_poc_server.py`。它只使用独立 SQLite 和合成数据，不连接正式 Mnemox PostgreSQL，也不读取真实用户资料。

本地启动：

```bash
cd backend
MCP_POC_RESET=true venv/bin/uvicorn scripts.mcp_poc_server:app --host 127.0.0.1 --port 18765
```

默认 MCP 地址：`http://127.0.0.1:18765/api/mcp`。

通过临时 HTTPS 隧道时，把隧道域名加入 Host 白名单后重启 PoC Server：

```bash
MCP_POC_ALLOWED_HOSTS=127.0.0.1,127.0.0.1:*,localhost,localhost:*,<临时域名> \
venv/bin/uvicorn scripts.mcp_poc_server:app --host 127.0.0.1 --port 18765
```

ChatGPT 里添加 MCP 时使用：

```text
https://<临时域名>/api/mcp
```

这个 PoC 明确采用无登录的单测试身份，只能搭配合成测试库与临时地址。测试完成后删除临时隧道和 `/tmp/mnemox-mcp-poc.sqlite3` 即可。

## 清理

临时真机测试完成后：

```bash
backend/scripts/stop_mcp_poc.sh
```

注意：该脚本会同时删除 `/tmp/mnemox-mcp-poc.sqlite3` 和隧道容器，也就是实验证据。还没看完实验结果时不要运行；只想让服务加载新代码，按下面的“重启顺序”重启。

Web 隧道上的 `test` 测试账号和它的弱密码只存在于这个临时库里，库删了账号就没了；在此之前它挂在公开的临时隧道地址上，实验做完应尽快清理。

查看当前临时测试状态和 URL：

```bash
backend/scripts/status_mcp_poc.sh
```

## 重启顺序（代码带数据库迁移时）

两个临时服务共用同一个 SQLite 文件 `/tmp/mnemox-mcp-poc.sqlite3`。**Alembic 迁移只在 Web 服务启动时执行；PoC Server 只做 `create_all`，不迁移。** 所以代码里有新迁移（例如 `20260930_36`）时，必须先重启 Web 服务、再重启 PoC Server：

```bash
systemctl restart mnemox-mcp-web.service   # 先：Alembic 升到 head
systemctl restart mnemox-mcp-poc.service   # 后：加载新工具
backend/scripts/status_mcp_poc.sh
```

反过来会让 PoC Server 抢先用 `create_all` 建出新表，之后 Alembic 因“表已存在”失败，已有表里的新列也不会被补上。动数据库文件之前先用 SQLite 备份接口复制一份（不要用 `cp`，服务运行时文件可能正被写入）。

## OAuth 连接测试（M2，2026-10-04 起在 Web 服务上开启）

**2026-10-06 起，真机测试改在本机的正式部署上做**（尚未对外上线，按用户决定暂不区分测试与正式环境）：Docker 部署已更新到含 MCP 与 OAuth 的版本，ChatGPT 连接地址为 `https://mnemox.wlohf.com/api/mcp`，认证方式选 OAuth，在确认页用 `test` 测试账号登录（密码不写进仓库）。开关在根目录 `.env` 的 `MCP_ENABLED`，对外地址由 `docker-compose.public.yml` 的 `PUBLIC_BASE_URL` 给出；关闭时把 `MCP_ENABLED` 改回 `false` 后重建 backend 容器。服务端记录：`docker logs mnemox-backend-1 2>&1 | grep -E "mnemox.mcp tool=|/api/oauth/"`。下面的步骤和排查同样适用，把 `<Web 隧道域名>` 换成 `mnemox.wlohf.com` 即可；临时隧道上的两个入口仍保留，未删除。

临时隧道上有两个 MCP 入口，互不影响：

| 入口 | 地址 | 身份 |
| --- | --- | --- |
| 旧的免登录 PoC | `https://<MCP 隧道域名>/api/mcp`（`mnemox-mcp-poc.service`） | 固定用户 1（`test`），不需要授权 |
| OAuth 入口 | `https://<Web 隧道域名>/api/mcp`（`mnemox-mcp-web.service`，带 `MCP_ENABLED=true`、`PUBLIC_BASE_URL=https://<Web 隧道域名>`） | 谁在确认页点了“允许连接”，就是谁 |

测试步骤：

1. 在 ChatGPT 开发者模式里新建一个连接（和之前添加 PoC 连接的地方一样），地址填 `https://<Web 隧道域名>/api/mcp`，认证方式选 OAuth。
2. ChatGPT 会打开 Mnemox 的授权页。没登录会先到登录页，登录后自动回到授权页。
3. 核对“ChatGPT 想连接你的 Mnemox”、账号和权限，选好保持连接的时长，点“允许连接”，浏览器会回到 ChatGPT。
4. 在聊天里 @ 这个新连接试一次，例如问学习状态，或者同步当前对话。
5. 在 Mnemox 网页的“设置 → 已连接应用”里能看到这条连接，可以改时长或断开；断开后 ChatGPT 再调用会要求重新连接。

服务端记录：`journalctl -u mnemox-mcp-web.service | grep -E "mnemox.mcp tool=|/api/oauth/"`。经 OAuth 的调用，审计行带 `auth=oauth grant=<编号>`。

卡住时按位置判断：

- ChatGPT 说无法连接或找不到授权：检查 `curl https://<Web 隧道域名>/.well-known/oauth-authorization-server` 是否返回 JSON。
- 授权页显示“这个授权请求已经失效”：授权链接 10 分钟内有效，而且必须在 ChatGPT 打开的那个浏览器里完成，回到 ChatGPT 重新连接即可。
- 点了“允许连接”、回到 ChatGPT 后仍失败：多半卡在换令牌，看日志里 `POST /api/oauth/token` 的状态码。ChatGPT 的客户端文档声明的是签名换令牌（`private_key_jwt`），我们目前只支持不带签名（`none`）；如果它坚持要签名，就把签名校验提前做。
- 快速隧道地址一变，`PUBLIC_BASE_URL` 也要跟着改（重建 Web 服务），并在 ChatGPT 里重新连接。

测完要关掉这个入口时，重建 Web 服务，去掉 `MCP_ENABLED` 和 `PUBLIC_BASE_URL` 即可（数据不受影响）。迁移 `20261004_37`（OAuth 的三张表）同样遵守上面的重启顺序：先 Web 服务，再 PoC Server。

## 两种记忆来源（默认 `internal`）

同步聊天只是把原文存下来，不调用任何模型。“把学到的东西沉淀成记忆”由谁做，每个用户二选一，默认 `internal`：

| | `internal`（默认） | `mcp`（可选） |
| --- | --- | --- |
| 谁提炼 | Mnemox 里配置的 AI，和站内聊天一致 | ChatGPT 在 `sync_conversation` 里附带结构化 `checkpoint` |
| Mnemox 侧模型调用 | 每次同步后台至多 1 次抽取（只看最后一轮）+ 至多 1 次反思；合并排队、不阻塞同步；没配置 AI 提供方时用规则兜底，不花钱 | 0 次模型、0 次向量计算 |
| ChatGPT 没带 checkpoint 时 | 照常提炼 | 不提炼、不记活动事件，也不回退到 `internal` |

PoC 数据库里没有任何 AI 提供方配置，所以 `internal` 在这里走规则兜底，不产生费用。两种来源产生的记忆都是“待确认”，不会直接生效；你已忽略的记忆不会被 `mcp` 路径重新提出。

切换不需要重启，下一次 ChatGPT 调用就读到新值。目前没有网页开关（前端入口需另行设计），用下面任一方式切换。PoC 的 MCP 身份固定是用户 1（`test`）：

```bash
python3 - <<'PY'
import sqlite3
con = sqlite3.connect("/tmp/mnemox-mcp-poc.sqlite3")
with con:
    con.execute(
        "INSERT INTO external_chat_settings (user_id, memory_source) VALUES (1, 'mcp') "   # 改回去就写 'internal'
        "ON CONFLICT(user_id) DO UPDATE SET memory_source = excluded.memory_source, updated_at = CURRENT_TIMESTAMP"
    )
PY
```

或者用账号登录后调用接口（密码放在你自己的环境变量里，不要写进任何文件）：

```bash
WEB=https://<Web 隧道域名>
TOKEN=$(curl -s -X POST "$WEB/api/auth/login" -d "username=test" --data-urlencode "password=$MNEMOX_TEST_PASSWORD" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl -s -X PUT "$WEB/api/external-chat/settings" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"memory_source":"mcp"}'
curl -s "$WEB/api/external-chat/settings" -H "Authorization: Bearer $TOKEN"
```

## 真机实验：@ / 非 @ 与“收尾 @ 一次”

ChatGPT 只会在你 @Mnemox 的那条消息里调用 Mnemox，没有 @ 的追问不会产生任何请求（2026-09-30 真机日志：全天 17 次请求，只有 3 次成功写入）。因此 Mnemox 现在采用“接触时补齐”：每个工具的返回都带 `conversation_sync`（已保存轮数 + 锚点 `anchor`），模型据此用 `sync_conversation` 把锚点之后缺的完整问答一次补齐。**ChatGPT 普通聊天做不到逐轮全自动同步；能做到的是每次 @Mnemox 时补齐之前的聊天，所以建议学习结束时 @ 一次收尾。**

工具列表应为 3 个：`search_context`、`get_learning_state`、`sync_conversation`（后者新增一个可选参数 `checkpoint`，工具数量没有变）。如果 ChatGPT 仍显示旧的 5 个（含 `commit_turn`、`sync_chat_state`），或者 `sync_conversation` 的参数里看不到 `checkpoint`，说明它缓存了旧列表，请在 Developer mode 的 App 配置里重新 Scan tools / 保存。

实验步骤（用一个已有的多轮对话，例如 7 轮的《小狗钱钱》，或新建对话聊 5 轮以上）：

1. 先不 @，正常聊 3～4 轮。在 `/poc-sync` 确认这几轮没有被保存。
2. 发一条“@Mnemox 同步当前对话”（收尾 @）。
3. 打开 `/poc-sync` 对照 ChatGPT 页面；再查看审计日志：`journalctl -u mnemox-mcp-poc.service | grep "mnemox.mcp tool="`。

通过标准：

- 一次收尾 @ 之后，前面所有 N 轮都已保存，顺序正确，文字与 ChatGPT 页面一致（不是摘要）。收尾那条“同步”消息本身正在被回答，不算在内，下次接触时才会补上。
- 这次收尾 @ 最多让你点 1 次确认。
- 再 @ 一次同步，不产生重复。

审计日志每次调用一行，不含聊天内容：`turns=`/`chars=` 是模型这次发来的轮数和字数，`matched_turns`/`appended_turns`/`continuity` 是服务端的合并结果，`stored=` 是合并后已保存的总轮数，`memory=` 是当时生效的记忆来源（`internal`/`mcp`），`status=invalid` 后面是参数不合格的字段。带 checkpoint 的调用还有这些字段：`cp_candidates=` 是 ChatGPT 发来的记忆候选条数，`checkpoint=` 是服务端结果（`applied`/`duplicate`/`skipped`/`empty`/`not_synced`/`error`），`staged=` 是新生成的待确认记忆数，`reviews=` 是新排期的复习项数，`dropped=` 是被丢弃的条数。失败时靠这些行能看出 ChatGPT 到底发了什么：`turns=` 比实际轮数少说明只发了一部分；`status=invalid` 说明参数格式不对；完全没有对应的行，说明请求根本没到服务端，可能是模型没调用，也可能是被页面上的确认弹窗拦住了（这一点日志分辨不出来，需要看 ChatGPT 页面）。

如果收尾 @ 通不过，“接触时补齐”在 ChatGPT 上就不可靠，需要改走确定性路径（ChatGPT 官方数据导出导入，或浏览器扩展）；浏览器扩展与规格书当前“不依赖浏览器脚本”的决定冲突，需要先由你决定。

## 真机实验二：checkpoint（记忆来源切到 `mcp`）

目的：验证 ChatGPT 是否真的按要求附带 `checkpoint`、引用是否逐字，以及 Mnemox 能否不调用任何模型就把它变成待确认记忆。**这些只有真机能回答，自动化测试替代不了；服务端对格式正确的 checkpoint 的处理已有自动化测试覆盖（`backend/tests/test_mcp_bridge.py`、`test_external_chat_checkpoint.py`、`test_mcp_enrichment.py`）。**

前提：实验一（收尾 @）至少能把聊天同步过来；PoC 用户已切到 `mcp`（见上文“两种记忆来源”）。

1. 在 ChatGPT 新建对话，聊 6 轮以上学习内容，中途不 @。其中至少要有：一句你明确说出的长期信息（例如“我总是把 X 和 Y 搞混”“我的目标是……”），以及一处你理解错、被 ChatGPT 纠正的地方。
2. 发一条“@Mnemox 同步当前对话，并总结这次学习”。
3. 查审计日志，再登录 `test` 账号看 Mnemox 的记忆（待确认）和复习列表。

通过标准：

- 这次 `sync_conversation` 一行有 `memory=mcp`、`cp_candidates=N`、`checkpoint=applied`，以及 `staged=`、`reviews=`、`dropped=`；`stored=` 不少于你聊过的轮数。
- 记忆里出现来源为 `chatgpt_checkpoint` 的待确认条目（前端暂时没有这个来源的中文标签，会显示原始值），证据是你说过的原话；你理解错的地方是一条待确认记忆加一个明天到期的复习项，**不会**自动生成错题。
- 被丢弃的条目（`dropped=`）是安全行为而不是故障，ChatGPT 返回里会写明原因（如 `evidence_not_found` 表示引用不在聊天里）。但如果 `cp_candidates` 大多被丢，说明 ChatGPT 没有逐字引用，这一条就不算通过。
- 同一个收尾再发一次，日志是 `checkpoint=duplicate`，记忆和复习都不增加。
- 整个过程 Mnemox 侧没有任何模型调用；如果切回 `internal`，同一个流程会由站内 AI（PoC 里没有配置，走规则兜底）提炼，附带的 checkpoint 会被忽略并提示 `memory_source_internal`。

失败怎么读：

- 这次 `sync_conversation` 一行没有 `checkpoint=`：ChatGPT 没带 checkpoint，不遵从指令。`mcp` 模式下这种情况没有任何兜底，该次学习不会产生记忆。
- `status=invalid` 且 `detail=` 指向 `checkpoint…`：ChatGPT 发来的 checkpoint 格式不对，把 `detail` 里的字段名记下来，多半是字段名或对 `null` 的处理。
- `checkpoint=skipped`：多半是记忆来源还是 `internal`，或者这个聊天已被你删除；`checkpoint=not_synced`：这个聊天还没有保存任何轮次；`checkpoint=empty`：发来的内容全部不可用；`checkpoint=error`：服务端保存失败，看 `checkpoint_failed` 警告行。

如果 ChatGPT 不稳定地带 checkpoint，`mcp` 模式就只适合愿意手动说“总结这次学习”的用户；默认的 `internal` 不依赖 ChatGPT 的配合，不受影响。
