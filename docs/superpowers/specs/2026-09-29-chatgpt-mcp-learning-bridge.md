# Mnemox ChatGPT MCP 学习桥接：需求与技术方案

> 日期：2026-09-29
>
> 状态：**服务端 PoC 已实现；2026-10-02 起同步策略由“逐轮 `commit_turn`”改为“接触时补齐”（3 个工具），待真机 @ / 非 @ 实验确认模型会补发**
>
> 目标入口：**ChatGPT 普通聊天模式 + Mnemox MCP / Plugin**
>
> 关联文档：[需求基线](../../requirements.md) · [路线图](../../roadmap.md) · [技术基线](../../technical.md) · [笔记、上下文与记忆边界](2026-08-13-note-context-memory-architecture.md) · [动态用户理解与连续辅导](2026-09-28-dynamic-user-understanding.md)

## 1. 决策摘要

Mnemox 增加一个面向 ChatGPT 等外部 AI 客户端的 MCP 学习桥接层，使用户可以继续使用 ChatGPT **普通聊天模式**完成学习对话，同时复用 Mnemox 的资料检索、长期记忆、学习状态、概念图谱和学习行为闭环。

本方向不把 ChatGPT 当成 Mnemox 的数据源或规范存储，而把它视为一个可替换的智能交互入口：

```text
ChatGPT 普通聊天
        │
        │ MCP
        ▼
Mnemox MCP Adapter
        │
        ├── RetrievalRouter / Context
        ├── Learner State
        ├── Conversation Ingest
        └── Memory Candidate Ingest
        │
        ▼
Mnemox Domain Services
        │
        ├── SQL canonical data
        ├── Chroma / retrieval projections
        ├── Knowledge / Concept Graph
        ├── Memory
        └── Learning Events
```

核心原则：

1. **只同步明确使用 Mnemox 的学习对话，不同步用户全部 ChatGPT 历史。**
2. **Mnemox 保持数据所有权。** ChatGPT 负责推理和生成，Mnemox 负责规范存储、检索、记忆、学习状态与可追溯证据。
3. **外部聊天复用原生 `ChatConversation / ChatMessage`。** 同步后必须能直接通过现有 Mnemox 会话页面正常打开和渲染，不建立另一套“外部聊天日志 UI”。
4. **同步发生在“接触”时，不是每一轮。** ChatGPT 只在用户 @Mnemox 的那条消息上调用 MCP（见 §4），Mnemox 无法收到每一轮。因此每一次接触（包括只读的 `search_context` / `get_learning_state`）都返回“这个对话已存到哪里”的 `conversation_sync` 与锚点，让模型在同一次回答里把上次接触之后新增的已完成轮次一次补发。
5. **允许重复上报，禁止重复落库。** `sync_conversation` 必须幂等；网络重试、重复窗口、重叠窗口都不得制造重复消息；已存文本不可被后来的重打字覆盖。
6. **合并是容错的有序并集，不是严格校验。** 模型会重打字、截断，或只发新轮次；服务端按归一化后的文本对齐，对不上也照样写入并标记 `continuity: unverified`，而不是拒绝（一次被拒绝的写入会让用户多点一次确认）。完整快照只是窗口的特例。Mnemox 不能被动读取未发生 tool call 的 ChatGPT 历史，因此不能凭空补齐不可见内容。
7. **读取与同步共用一个接触面。** 所有工具结果都带同一个 `conversation_sync` 块；`sync_conversation` 是唯一的会话写入工具。
8. **记忆候选尽量在 ChatGPT 本轮推理中一并产生。** MCP 路径默认不为同一轮聊天再次调用 LLM 做记忆抽取，从而减少额外 API 开销。
9. **模型输出仍是候选，不是事实。** memory candidates、learning signals、mistake candidates 必须经过 Mnemox 现有校验、来源、staged/review/confirmed 等边界，不能直接变成已确认长期事实或掌握度。
10. **知识图谱继续以 Mnemox Web 为完整体验。** ChatGPT 内可后置增加轻量 MCP Apps 图谱预览，但不替代 Mnemox 的完整图谱、Claim、Evidence、审核和编辑能力。
11. **不以绕过平台限制为目标。** 当前 ChatGPT App/MCP 是否能在普通聊天中连续无确认写入，必须先通过真实 PoC；若平台权限或确认流程导致每轮都需要人工操作，则自动同步目标视为未通过。

## 2. 用户问题与产品目标

### 2.1 当前问题

Mnemox 原生聊天可以完整接入 RAG、记忆、学习状态和 Agent，但如果主要推理依赖外部模型 API，会产生持续模型费用。

与此同时，ChatGPT 普通聊天模式已经提供较充足的订阅内推理能力，但默认无法：

- 读取 Mnemox 的个人资料、笔记、记忆和学习状态；
- 把学习过程持续写回 Mnemox；
- 让 Mnemox 的长期记忆和学习模型继续从外部聊天中获得数据；
- 在 Mnemox 中以原生会话方式查看这些学习对话。

目标不是“把 Mnemox 变成 ChatGPT 的聊天备份工具”，而是：

> 让 ChatGPT 成为 Mnemox 的一个可选智能入口；用户在 ChatGPT 中学习，Mnemox 继续承担长期上下文、知识、记忆和学习状态的职责。

### 2.2 目标体验

理想体验：

```text
用户新建 ChatGPT 对话
        ↓
本轮选择 / 使用 Mnemox
        ↓
Mnemox 提供相关学习上下文
        ↓
ChatGPT 正常回答
        ↓
回答同时形成 memory / learning candidates
        ↓
同步最近对话窗口到 Mnemox
        ↓
后续即使偶尔 1～2 轮未调用 Mnemox
        ↓
下一次 MCP 调用自动补齐缺失 turn
        ↓
Mnemox 中始终只有一条对应 Conversation
        ↓
打开 /conversations/:id 即为正常聊天页面
```

用户不应该需要每轮手动点击“保存到 Mnemox”。

落库时机以 §4 的平台事实为准：没有 @Mnemox 的轮次不会实时入库，而是在下一次接触（任何 Mnemox 工具调用）时一并补齐；对话收尾时再发一句 “@Mnemox 同步” 即可补上最后几轮。

## 3. 明确范围

### 3.1 第一阶段必须支持

- ChatGPT 普通聊天模式连接 Mnemox MCP。
- 身份认证和用户隔离。
- 从 Mnemox 查询相关学习上下文。
- 获取当前学习状态的精简快照。
- 将外部 ChatGPT 会话映射为一个 Mnemox `ChatConversation`。
- 将 user / assistant turn 写入现有 `ChatMessage`。
- 接触时补齐：每个工具结果返回同步状态与锚点，模型补发锚点之后的已完成轮次；重叠识别、漏 turn 补齐。
- 重试和重复上报不重复写入。
- 对话列表和详情页能像原生聊天一样显示外部会话。
- 可标识来源为 ChatGPT / external MCP，但来源标识不能改变原生聊天读取协议。
- 同步 memory candidates，并进入现有 staged/review 记忆生命周期。
- 同步基础 learning signals，但不能仅凭模型自述直接提升 mastery。
- MCP 同步失败不阻断用户继续聊天，下一次调用可恢复。

### 3.2 后续可选

- ChatGPT 内的轻量知识图谱 Widget。
- 相关概念、Claim、Evidence 卡片。
- 学习路径预览。
- 复习建议、错题和任务卡片。
- MCP Apps fullscreen 图谱浏览。
- Claude、Codex 或其他 MCP 客户端复用同一桥接协议。

### 3.3 明确不做

- 不同步用户全部 ChatGPT 历史。
- 不扫描或监听没有调用 Mnemox 的普通对话。
- 不依赖浏览器脚本、网页抓取或未授权手段读取 ChatGPT 历史。
- 不把 ChatGPT 会话当作 Mnemox 的唯一事实来源。
- 不把 MCP 工具直接映射成 SQL CRUD。
- 不让外部模型绕过 user scope、审核、删除、失效和来源追踪。
- 不为了 ChatGPT 内展示而复制一套完整 Mnemox Web。
- 不假设一次选择 Mnemox 后平台会永久把 App 挂载到整个 ChatGPT Conversation。

## 4. 当前平台事实与限制

以下平台边界按 2026-09-29 官方文档记录，实施前仍需复核：

1. ChatGPT 可以连接远程 MCP / Plugin，并由 MCP Server 提供工具、认证和可选 UI。
2. ChatGPT 工具调用会提供 `_meta["openai/session"]`，它是匿名 conversation id，可用于关联同一 ChatGPT session 内的多次 MCP 调用。
3. `openai/session` 只在 MCP tool call 发生时可见，它不是被动聊天监听接口。
4. 普通 ChatGPT 中，App selection 当前作用于**使用它的那一条消息**，不是自动永久作用于整条 Conversation；后续需要新数据或动作时可能需要再次调用 / @mention。
5. 写入 / 修改动作的可用范围与确认行为受 ChatGPT 套餐、组织权限和工具上下文影响；平台可能要求用户确认。
6. MCP Apps 可以返回 iframe Widget，因此未来可以在 ChatGPT 内展示轻量图谱或学习状态卡片。
7. **真机观察（2026-09-30，PoC 日志）：** 3 个真实 ChatGPT 测试对话里，ChatGPT 只在明确 @Mnemox 的消息上发出 MCP 请求，不带 @ 的追问为 0 次请求；当天共 17 次请求，只有 3 次成功写入（一次只带了 7 轮中的第 5–7 轮，两次都是第 1 轮）。因此服务端无法让 ChatGPT 每轮都调用，改工具描述或提示词也不行；官方文档也没有逐轮回调或对话转录接口。

由此得出一个重要约束：

> 不能依赖“每轮一定调用 MCP”来保证完整性（V2 的逐轮 `commit_turn` 主路径据此废弃并删除）。采用“接触时补齐”：每次接触都返回锚点，让模型把锚点之后已完成的轮次补发；服务端容错合并、幂等。新窗口与已存历史对不上时仍然写入，但标记 `continuity: unverified` 并返回 `previous_anchor`，不伪造或猜测中间历史。最后几轮只能在下一次接触时入库，对话收尾时需要用户 @Mnemox 一次。

## 5. 总体架构

```text
                         ChatGPT 普通聊天
                                │
                                │ Streamable HTTP MCP
                                ▼
┌────────────────────────────────────────────────────────────┐
│                    Mnemox MCP Adapter                      │
│                                                            │
│  Read tools                      Sync / write tool          │
│  ──────────                      ─────────────────          │
│  search_context                  sync_conversation          │
│  get_learning_state                                         │
│  (every result carries conversation_sync)                   │
│  get_related_concepts(optional)                            │
│                                                            │
│  Auth / User Scope / Rate Limit / Audit / Schema Validate  │
└──────────────────────┬─────────────────────────────────────┘
                       │
                       │ 仅调用领域服务，不直接写任意 SQL
                       ▼
┌────────────────────────────────────────────────────────────┐
│                  Mnemox Domain Services                    │
│                                                            │
│ RetrievalRouter   Conversation Ingest   Memory Lifecycle    │
│ LearnerModel      Learning Events       Knowledge Services  │
└──────────────┬───────────────┬──────────────┬──────────────┘
               │               │              │
               ▼               ▼              ▼
          SQL canonical     Chroma        Graph projection
```

## 6. MCP 工具契约

第一版工具必须少而稳定，按用户目标设计，不做 REST API 的一对一镜像。

### 6.1 `search_context`

目的：让 ChatGPT 在回答前按需检索 Mnemox 上下文。

内部直接复用现有 `RetrievalRouter`，可检索：

- material
- note
- memory
- concept
- learner_state

建议输入：

```json
{
  "query": "RAG 评测最近学到哪里",
  "source_types": ["memory", "concept", "learner_state", "note"],
  "top_k": 8
}
```

返回必须保留稳定来源标识、标题、摘录、相关度和必要 metadata，不直接返回无法追溯的模型总结。

返回体的第一个键是 `conversation_sync`（见 6.3），随后是 `hits`（摘录截断到 4000 字符）与 `diagnostics`；同步状态放在最前，避免很长的命中列表把它挤出模型的注意范围。

### 6.2 `get_learning_state`

目的：给 ChatGPT 一个低成本、结构化的当前学习快照，避免每轮都做宽检索。

建议返回：

```json
{
  "current_focus": "...",
  "recent_topics": [],
  "weak_concepts": [],
  "due_reviews": [],
  "active_goals": [],
  "recent_learning_signals": []
}
```

这是一份派生快照，不替代 SQL 中的规范事件与状态。返回体的第一个键同样是 `conversation_sync`。

### 6.3 `conversation_sync`（每个工具结果都带）

目的：ChatGPT 只在用户 @Mnemox 的消息上调用 MCP，所以每一次接触都必须告诉模型“这个对话在 Mnemox 里存到哪里了”，让它在同一次回答里补齐缺口。

```json
{
  "conversation_sync": {
    "stored_turns": 3,
    "anchor": {"user": "最后一个已存用户消息（前 100 字…）", "assistant": "最后一个已存回答（前 100 字…）"},
    "instruction": "Mnemox has this chat up to `anchor`. If the chat has complete exchanges after the anchor ..."
  }
}
```

- Tool handler 从 MCP request `_meta` 读取 `openai/session`，不让模型自行提供外部会话身份。没有 `openai/session`（例如非 ChatGPT 客户端）时 `conversation_sync` 为 `null`，只读工具不会因此报错。
- 对话尚未保存时 `stored_turns=0`、`anchor=null`，指示模型把已完成的轮次（不含正在回答的消息）从第一轮起一次同步。
- `anchor` 只是最后一个已存轮次的预览（各 100 字），用来告诉模型“从哪一轮开始补发”；它不是授权凭据，也不是对话内容的权威副本。
- 对话已被用户在 Mnemox 中删除时返回 `status: "deleted"` 并指示不要再同步（§8.5）。
- 同步放在每个结果的第一个键；读取与同步使用同一个块，模型只需要记住一条规则。

### 6.4 `sync_conversation`

目的：把 ChatGPT 对话里**已经完成**的 user/assistant 轮次补进 Mnemox 原生 Conversation。输入按从旧到新排列，从 `anchor` 对应的那一轮开始（尚未保存时从第一轮开始）。

关键规则：

- 模型只发送逐字复制的、已经完成的轮次；不发送正在回答的那条消息，不发送概括或编造的文本。
- 不设置业务上的 turn 数量上限；请求安全边界是 MCP HTTP 请求体大小（默认 2 MiB），另有单次 1000 轮、单条 100000 字符的 schema 上限，只用于限制合并计算量。
- 容错的有序并集（§8.3）：对得上的轮次视为已存，新轮次追加到末尾；窗口落在已存历史之前或之间时，原地重建受影响的尾段，保持原生 `ChatMessage` 顺序。
- 已存文本不可变：后来的重打字、截断或改写不会覆盖已存内容，只用于对齐。
- 对不上也写入：窗口与已存历史没有任何重叠时仍然追加，返回 `continuity: "unverified"` 和 `previous_anchor`；模型若确实知道中间有轮次，应再补发一次。
- 单次比较规模超过上限（约 10 万个格子）时返回可读错误，要求只发送从 `anchor` 起的最新轮次，已存对话保持不变。
- 缺少 `openai/session` 时返回可读错误（需要在 ChatGPT 对话中使用），不创建任何数据。
- conversation_id 与 external session 映射保持不变；仅重建该外部 conversation 自己拥有的消息序列，Mnemox 原生追加的消息不会被删除。

输入：

```json
{
  "turns": [
    {"user": "第一问", "assistant": "第一答"},
    {"user": "第二问", "assistant": "第二答"}
  ]
}
```

返回：

```json
{
  "status": "ok",
  "conversation_id": 891,
  "received_turns": 4,
  "matched_turns": 1,
  "appended_turns": 3,
  "confirmed_turns": 0,
  "rebuilt": false,
  "continuity": "verified",
  "conversation_sync": {"stored_turns": 6, "anchor": {"user": "...", "assistant": "..."}, "instruction": "Saved up to `anchor`. ..."}
}
```

### 6.5 服务端指令与工具描述

模型只会在工具列表与说明里看到规则，因此：

- MCP server instructions 在前 512 个字符内给出核心规则（`conversation_sync`、`anchor`、`sync_conversation`、oldest first、verbatim、Never invent），避免客户端截断较长的 instructions 后丢失关键规则。
- 每个工具描述都提到结果带 `conversation_sync`；`sync_conversation` 的描述写明：逐字、最旧在前、从 `anchor` 起、只发已完成轮次、不含正在回答的消息、可安全重复、已存文本不会被覆盖。
- 单测会断言以上措辞仍然存在；它们是协议的一部分，不是文案。

## 7. 会话映射

### 7.1 外部 Session → 原生 Conversation

新增轻量映射表，外部会话内容本身仍存现有 `chat_conversations / chat_messages`。

建议：

```text
external_chat_sessions
────────────────────────────────
id
user_id
provider                 # chatgpt
external_subject         # 可选，仅关联/审计，不作为授权依据
external_session_id
conversation_id
status
created_at
last_synced_at
```

唯一约束：

```text
UNIQUE(user_id, provider, external_session_id)
```

认证仍由 Mnemox token / OAuth 身份完成；`openai/subject`、`openai/session` 只用于关联，不得作为授权凭据。

### 7.2 原生页面复用

外部会话创建后：

```text
ChatGPT session abc
      ↓
external_chat_sessions
      ↓
ChatConversation #891
      ↓
ChatMessage(user)
ChatMessage(assistant)
      ↓
现有 /conversations/891
```

前端只增加可选来源标识，例如“ChatGPT”，聊天正文、Markdown 渲染、分页和历史加载继续复用现有逻辑。

## 8. 幂等、去重与补洞协议

这是整个方案的核心工程约束。

### 8.1 目标

必须同时满足：

- 同一个 sync 请求重复调用 2 次，不增加重复消息。
- 上一次请求服务端已成功但客户端超时，重试不重复。
- 每次都提交最近 4～8 个 turn，重叠内容不重复。
- 中间漏掉 1～2 个 MCP 调用，后续窗口能够补齐。
- 用户真实重复问同一句话时，不能因为内容相同而被误判为旧消息。

### 8.2 为什么不能只用消息文本 Hash

仅做：

```text
hash("Recall 是什么？")
```

会把用户后面真实重复提出的同一句问题误判为重复，因此内容 fingerprint 只能作为对齐信号，不能单独作为全局唯一身份。

### 8.3 接触时补齐：容错的有序并集

典型对话：用户只在第 1、4、7 条消息 @Mnemox，第 10 条发 “@Mnemox 同步” 收尾。

```text
第 1 条 (@)   接触：stored_turns=0，没有已完成的轮次 → 无需同步
第 2、3 条    没有任何 MCP 请求
第 4 条 (@)   接触：stored_turns=0 → 模型补发第 1–3 轮（不含正在回答的第 4 条）
第 5、6 条    没有任何 MCP 请求
第 7 条 (@)   接触：anchor=第 3 轮 → 模型补发第 3–6 轮（从锚点起）
第 8、9 条    没有任何 MCP 请求
第 10 条 (@)  接触：anchor=第 6 轮 → 模型补发第 6–9 轮 → 全部入库
```

模型实际发送的内容并不可控：可能从锚点起、只发新轮次、发全部历史、把锚点重新打字、或带着更早的锚点。服务端必须把它们都收敛为同一份对话。

对齐规则（`external_chat_service.align_turns`）：

1. **文本归一化**：NFKC、大小写折叠、去掉标点与空白，并先剥掉 ChatGPT 的 App 标签（`[$mnemox](app://…)`）。
2. **同一轮的判定**：用户文本相关（相等，或较短者是较长者的前缀且至少 24 个归一化字符）；若用户文本很短（少于 20 个归一化字符，如“继续”，会真实重复），还要求助手文本相似（前 1500 字符的 4-gram 包含度 ≥ 60%）。
3. **对齐**：先裁掉公共头部，再对剩余部分求最长公共子序列；重复的短消息因此按出现次序对齐，不会串到别的位置。剩余部分的比较规模超过上限时拒绝并要求模型只发最新轮次。
4. **已存文本不可变**（先写者胜）：重打字只用于对齐，不覆盖已存内容。历史遗留的 `provisional` 轮次在匹配到时升级为 `confirmed`。
5. **追加或原地重建**：新轮次都在末尾时直接追加；新轮次落在已存轮次之前或之间（补前缀、补洞）时，删除并按正确顺序重建受影响的尾段，保留已存轮次的文本、状态和 `created_at`。新轮次排在与它同处一个缺口的已存轮次之后。原生（非外部）消息永远不会被删除。
6. **对不上也写入**：没有任何重叠且已有历史时，仍然追加，返回 `continuity: "unverified"` 与 `previous_anchor`，由指示让模型必要时再补一次；不拒绝（一次被拒绝的写入会让用户多点一次确认）。

补前缀/补洞示例：

```text
Mnemox 已有：E F G

后来获得 A B C D E F

E F 对齐 → A B C D 排在 E 之前 → 重建尾段
        ↓
最终：A B C D E F G
```

该重建是必要的，因为原生 `ChatMessage` 详情按 message id 排序；若仅把 A-D 追加到尾部，网页顺序会错误。

### 8.4 服务端分配内部 turn id

对新追加的每个外部 turn，由 Mnemox 生成内部 `turn_id`，然后复用现有约束：

```text
UNIQUE(conversation_id, turn_id, role)
```

因此同一内部 turn 的 user/assistant 写入具备数据库级幂等保护。

建议增加同步账本：

```text
external_chat_turns
────────────────────────────────
id
external_session_row_id
conversation_id
sequence_no
internal_turn_id
turn_fingerprint
sync_status              # confirmed；历史遗留的 provisional 在匹配时升级
created_at
updated_at
```

约束：

```text
UNIQUE(external_session_row_id, sequence_no)
UNIQUE(conversation_id, internal_turn_id)
```

`sequence_no` 由服务端在对齐后分配，不信任模型自行提供的绝对序号。`turn_fingerprint`（用户与助手文本的哈希）只用于审计和排查，不再用于对齐：模型重打字会让精确哈希失配。

并发同步必须在服务端事务内串行化当前用户/session 的“读取尾部 -> 对齐 -> 分配序号 -> 写入消息/账本”过程；数据库唯一约束只负责最后一道防线，不能替代事务级并发控制。当前实现复用用户级 mutation lock，并在映射查询上请求行锁；并行同步同一对话只会存一次。

### 8.5 删除与墓碑；不实现 Cursor

用户在 Mnemox 中删除外部会话后，映射保留为墓碑：后续同步返回 `session_deleted`，`conversation_sync` 带 `status: "deleted"`，不会用旧窗口把对话复活。

不实现 opaque `sync_cursor`：`anchor`（最后一轮的预览）已经承担“告诉模型从哪里开始”的作用，且不要求模型保存或原样回传不透明状态。

### 8.6 最终原则

> **ChatGPT 宁可重复提交；Mnemox 必须保证只保存一次。**

## 9. 记忆与学习信号

### 9.1 为什么在 ChatGPT 本轮直接形成候选

现有 Mnemox 聊天在完成回复后，会再次调用模型提取长期记忆。外部 ChatGPT 场景中，同一模型已经完整理解本轮问题和回答，再额外调用一次 API 重新阅读同一内容属于重复推理成本。

MCP 路径改为：

```text
ChatGPT 一次推理
      │
      ├── assistant reply
      ├── memory candidates
      ├── learning signals
      └── optional mistake candidates
              │
              ▼
       sync_conversation（`mcp` 记忆来源下附带 checkpoint，见 9.4）
              │
              ▼
       Mnemox 校验与入库
```

### 9.2 硬边界

- memory candidate 默认进入现有 staged/review 生命周期。
- 不能因为 ChatGPT 说“用户掌握了 X”就直接更新 mastery。
- 用户自述、模型观察、客观答题结果必须区分证据类型。
- 候选必须能回链到 external session、conversation、turn 和原始文本。
- 被用户忽略、纠正、删除或锁定的记忆不能被下一次同步静默恢复。
- 普通知识内容不能错误写入“关于用户的长期记忆”。

### 9.3 两种记忆来源（每个用户选一种，默认 `internal`）

同步进来的 ChatGPT 对话还要经过“二次记忆”：提炼长期记忆、反思、记学习事件。原生聊天里这一步由 Mnemox 里配置的 AI 完成。用户通过 `GET/PUT /api/external-chat/settings` 选择 `memory_source`，没有设置记录即 `internal`。前端开关另行设计，目前只能调 API。

| | `internal`（默认） | `mcp`（可选） |
| --- | --- | --- |
| 谁来提炼 | Mnemox 里用户自己配置的 AI，与原生聊天一致 | ChatGPT：`sync_conversation` 附带结构化 `checkpoint`（见 9.4） |
| Mnemox 侧模型调用 | 同步提交之后在后台做一遍：最多 1 次记忆抽取（只看最后一问一答）+ 最多 1 次经门控的反思（看最近 20 条消息，每条截 300 字）。同一对话连续同步会合并，只留一遍在跑、一遍排队。每次同步有界，**没有每日上限**；未配置 AI 提供商时两步都回退到启发式，不花钱 | 0 次模型调用、0 次向量化 |
| 没有提炼内容时 | 不适用 | 不补跑、不回退：没有 `checkpoint` 就没有新记忆，也没有学习事件 |
| 学习事件 | 每个对话状态一条 `ai.question.asked`（`source=chatgpt_sync`） | 每个生效的 checkpoint 一条（`source=chatgpt_checkpoint`） |
| 花的是谁的额度 | 用户配置的 AI 提供商 | ChatGPT 订阅 |

两种模式共同的规则：

- 同步本身（对齐、去重、落库）不调用模型。
- 记忆一律先进入 staged/review 生命周期，不经确认不生效；锁定的记忆不被覆盖。`mcp` 路径还会尊重用户已忽略的键（报告为 `already_decided_by_user`）；`internal` 路径沿用原生抽取，已知行为是用户忽略某条后，同一个键再次被抽到会重新生成一条待审核记忆，与原生聊天一致，本阶段未改。
- 自动错题检测不对 ChatGPT 同步的对话运行（原生聊天里它是额外一次 LLM 调用）。`mcp` 路径里的“误解”只生成一条待审核记忆加一条次日到期的复习项，不自动建错题。
- Graphiti 不参与：它读取经历（Experience）而不是聊天，默认关闭，本阶段不改。
- 设置按用户隔离；用户是 `internal` 时收到的 `checkpoint` 会被丢弃，并告知 ChatGPT 不要再发。

### 9.4 `checkpoint` 契约（`mcp` 记忆来源）

`sync_conversation` 增加可选参数 `checkpoint`，每一层都拒绝多余字段：

| 字段 | 说明 | 服务端上限 |
| --- | --- | --- |
| `summary`（必填） | 到目前为止学了什么，由 ChatGPT 写 | 500 字 |
| `questions_asked` | 用户问过的问题 | 5 条，每条 200 字 |
| `confusions` | 用户表现出的困惑 | 3 条 |
| `misconceptions` | 用户的错误理解 | 3 条 |
| `review_prompts` | 值得复习的问题 | 3 条 |
| `memory_candidates` | 长期记忆候选：`memory_key`、`memory_value`（300 字）、`evidence`（用户原话的逐字引文，300 字），可选 `category`（`weakness`/`goal`/`style`/`preference`）、`memory_type`（`semantic`/`episodic`）、`confidence`（0～1） | 5 条 |

工具 schema 里的上限比服务端宽松，方便模型一次发全；超出服务端上限的条目被忽略并在返回里告知，不会让整个调用失败。

何时请求：`mcp` 记忆来源下，已保存但还没被 checkpoint 覆盖的轮数 ≥5（`checkpoint_due`），或用户说“总结/保存这次学习”。`conversation_sync` 因此多出 `checkpointed_turns`、`unsummarized_turns`、`checkpoint_due`；本次调用已带 `checkpoint` 时不再请求，避免反复追问。`internal` 来源下只带 `memory_source`，不带这三个字段。

服务端流程（0 次模型调用、0 次向量化）：

1. 先同步 `turns`；`checkpoint` 的任何失败都不影响聊天已保存。
2. 清洗：去掉控制/零宽字符、折叠空白、按上限截断；记忆键规范成 `[a-z0-9_]`，拒绝保留键（`agent_`、`demo_`、`misconception_` 前缀和系统保留键）。
3. 逐条验证证据：`evidence` 必须逐字出现在**已保存**的聊天里（忽略大小写、空白、标点差异，去掉标点空白后至少 8 个字符）；`goal`/`style`/`preference` 必须出自用户消息，`weakness` 可出自任一方。不合格的候选被丢弃，返回里告诉 ChatGPT 原因：`evidence_not_found`、`evidence_not_from_user`、`evidence_too_short`、`reserved_key`、`duplicate_key`、`empty_value`、`already_decided_by_user`。
4. 经原生反思的同一个落库函数写入：候选成为 staged 记忆（`source_type=chatgpt_checkpoint`，引文存入 evidence，当前界面不展示）；每条误解成为一条 staged 的“误解”记忆加一条次日到期的复习项（待处理的反思复习已达 10 条时不再新增，与原生一致）；记一条聚合的 `ai.question.asked` 学习事件。
5. 幂等：账本 `external_chat_checkpoints` 以（会话，内容指纹）唯一；同一个 checkpoint 重发是空操作，内容不同的新 checkpoint 增量生效，`checkpointed_turns` 推进到当前已保存的轮数。
6. 失败隔离：保存 checkpoint 出错时聊天轮次仍已保存，返回 `error`，日志里只记异常类名；下一次接触会再次请求 checkpoint。

附带修复：原生“误解”记忆的键原先用 Python `hash()`，每个进程结果不同，重启后同一条误解会被当成新的。现改为 sha256；旧键不会与新键合并，升级后可能出现一次性重复，可在记忆审核里忽略。已被用户忽略的误解不再重新安排复习。

本阶段不做：自动建错题、Graphiti、前端改动、`mcp` 来源下服务端补调模型。

只有真机能回答、服务端无法判断：ChatGPT 是否按指示在合适时机发 `checkpoint`；引文是否逐字；长对话是否被它截断后只发一部分；它如何处理 `checkpoint` 这种 `anyOf [对象, null]` 的可选参数 schema；每次写入是否都要用户点确认。

## 10. 知识图谱与 ChatGPT UI

### 10.1 Mnemox Web 仍是完整图谱入口

现有：

- Concept Graph
- Claim
- Evidence
- Association
- Learning Path
- Review / Edit

继续在 Mnemox Web 中正常展示和操作。

MCP 只提供额外入口，不改变图谱的规范来源和投影边界。

### 10.2 ChatGPT 内的轻量图谱

后续可增加：

```text
get_related_concepts
render_graph_preview
```

利用 MCP Apps UI 在 ChatGPT 中展示一个小规模、当前任务相关的互动图谱。

建议范围：

- 只展示当前问题相关的少量节点和关系；
- 点击可查看概念摘要、Claim 或来源；
- 提供“在 Mnemox 中打开完整图谱”；
- 不把完整管理后台、审核页和大规模图谱嵌入 ChatGPT。

第一版同步 PoC 不依赖该 UI。

## 11. 认证与安全

### 11.1 身份

原则：

- 生产方案采用 MCP / ChatGPT 支持的标准 OAuth 流程和最小权限 scope。
- PoC 可以使用受限测试身份，但不得把长期主账号密码、数据库凭据或通用管理员 token 写入配置。
- `openai/subject` 和 `openai/session` 不作为认证凭据。

**M2 实现（2026-10-04，后端）**：Mnemox 后端同时是授权服务器和资源服务器。配置了 `PUBLIC_BASE_URL`（对外 https 源，无路径）且 `MCP_ENABLED=true` 时开启，否则这些路由都不存在。

| 环节 | 做法 |
| --- | --- |
| 发现 | 无令牌访问 `/api/mcp` 返回 401，`WWW-Authenticate: Bearer resource_metadata=".../.well-known/oauth-protected-resource/api/mcp", scope="mnemox.read mnemox.sync"`；资源元数据（根路径也有一份）指向授权服务器元数据 `/.well-known/oauth-authorization-server`。反向代理要把 `/.well-known/oauth-*` 转给后端（`frontend/nginx.conf` 已加） |
| 客户端 | 只支持 Client ID Metadata Document（CIMD），不开放动态注册。`client_id` 必须命中白名单 `MCP_OAUTH_ALLOWED_CLIENTS`（默认 ChatGPT 的 `https://chatgpt.com/oauth/client.json` 和 `…/oauth/*/client.json`；以后可加 Claude、Gemini）。只抓白名单 URL，HTTPS、不跟随跳转、16 KB 上限、5 秒超时、按缓存头缓存，主机不可达时最多沿用上次的合格文档 7 天 |
| 授权 | `GET /api/oauth/authorize` 校验客户端、回调地址（与文档逐字一致，否则不跳转、直接报错）、`response_type=code`、PKCE `S256`、`resource` 必须是本服务；未知 scope 名忽略，不传 scope 即两项全给。通过后生成 10 分钟有效的授权请求，跳到前端 `/oauth/consent?request=…` |
| 确认 | 需要登录：`GET /api/oauth/requests/{id}` 返回谁在申请、回调主机、权限说明、当前账号、可选连接时长；`POST …/decision {approve, lifetime_days}` 只能决定一次，同意后发 5 分钟一次性授权码，每个跳回（成功和错误）都带 `iss`。请求只能在打开授权地址的那个浏览器里查看和决定（授权时下发 10 分钟的 HttpOnly 绑定 Cookie），确认链接被转发或从访问日志里拿到也无法被别人同意 |
| 令牌 | `POST /api/oauth/token`：公共客户端（`none`）+ PKCE，`resource` 必须与授权一致；访问令牌 1 小时；刷新令牌每次使用都换新，旧的再被使用就整条连接作废；授权码重放也会作废它发出的连接；刷新只能缩小 scope。库里只存 sha256 |
| 连接时长 | 每条连接的不用即失效时长由用户选 7 / 30 / 90 天（默认 30），确认页选择，`PATCH /api/oauth/grants/{id}` 可改 |
| 撤销 | `POST /api/oauth/revoke`（RFC 7009，撤销任一令牌即断开整条连接）；“已连接应用”接口 `GET /api/oauth/grants`、`DELETE /api/oauth/grants/{id}` |
| 调用 | MCP 每次请求按哈希查令牌：未过期、未撤销、连接仍有效、发给的就是本 MCP、账号仍启用；工具按 scope 放行，不够时返回带 `_meta["mcp/www_authenticate"]`（`error="insufficient_scope"`）的工具错误；工具在 `_meta.securitySchemes` 声明所需 scope（SDK 会丢掉顶层字段） |

开发阶段的简化（用户 2026-10-04 决定“先用简单的方式，后续再做复杂的验证”）：`/api/mcp` 仍接受 Mnemox 登录 JWT 和开发免登录模式；令牌端点不校验客户端签名（ChatGPT 文档声明的 `private_key_jwt` 暂不支持，元数据只声明 `none`）。正式开放前要收紧为只认 OAuth，并评估 `private_key_jwt`。确认页和“已连接应用”的前端页面是下一阶段，单独设计；在它完成之前，真实 ChatGPT 无法走完连接。

### 11.2 权限

实现的 scope（M2）：

```text
mnemox.read   search_context、get_learning_state
mnemox.sync   sync_conversation（含 checkpoint）
mnemox.write  预留给 M3 的写入类意图工具，需重新授权
```

早期设想的 `context.read / learning.read / conversation.write / memory.candidate.write` 合并成上面两项：连接时一次申请，确认页逐项说明。

Tool 层和领域服务层都必须校验当前用户，不能只靠 Prompt。

### 11.3 输入安全

- 限制单次最近 turn 数量、单条消息长度和总 payload。
- 检索内容继续按 untrusted context 处理。
- Tool description 不能授权模型绕过 Mnemox 的审核、删除或用户隔离。
- 外部同步不得写任意 SQL、文件路径或系统设置。
- 日志不得记录 token、密码或完整敏感凭据。

## 12. 失败与降级

### 12.1 检索失败

```text
search_context 失败
    ↓
ChatGPT 可以继续回答
    ↓
明确本轮没有获得新的 Mnemox 上下文
```

不能伪装成“已经读取 Mnemox”。

### 12.2 同步失败

```text
sync_conversation 失败
    ↓
不阻断聊天主流程
    ↓
下一次接触返回的 conversation_sync 仍指向旧锚点
    ↓
模型再次补发，服务端补齐
```

被拒绝的合并（例如单次比较规模过大）与缺少 `openai/session` 都返回模型可读的错误文本；未预期的服务端异常只返回通用错误，细节留在服务端日志。

### 12.3 平台每轮要求确认

如果真实 ChatGPT 普通聊天环境下，低风险会话写入仍持续要求人工逐轮确认，则：

- PoC 判定“自动同步体验未达标”；
- 不通过 UI 伪装或其他方式绕过确认；
- 保留 read-only MCP 能力；
- 再评估用户可接受的低频批量同步或平台后续能力。

### 12.4 没有 @ 的轮次

两次接触之间没有 @Mnemox 的轮次，在下一次接触之前不在 Mnemox 里；对话最后几轮需要用户在收尾时 @Mnemox 一次（例如 “@Mnemox 同步”）。这是平台限制，不通过浏览器脚本或其他绕过手段处理；ChatGPT 官方数据导出可以作为一次性补录来源（后续可选，不在本方案范围内）。

## 13. PoC 验证门禁

正式修改主聊天链路前，先做一个最小 MCP PoC。

只实现：

```text
search_context
get_learning_state
sync_conversation
```

用 ChatGPT **普通聊天模式**连续真实测试不少于一个完整学习会话，重点记录以下事实：

| 验证项 | 通过条件 |
| --- | --- |
| MCP 连接 | 普通聊天模式能稳定连接并调用 |
| Session 稳定性 | 同一 ChatGPT 会话的多次 tool call 可通过 `openai/session` 关联 |
| 写入可用性 | 当前账号/套餐实际允许目标写动作 |
| 确认体验 | 不出现“每一轮都必须手工批准”导致无法自动同步 |
| 接触时补齐 | 隔了几条未 @ 的消息后再 @，模型会在回答前补发 `anchor` 之后的已完成轮次 |
| 补洞 | 中间多条未 @ 的消息会在下一次 @ 时补齐；收尾 “@Mnemox 同步” 补上最后几轮 |
| 去重 | 同一窗口连续提交多次，最终数据库没有重复 turn |
| 原生渲染 | 同步后的 Conversation 可直接在现有聊天页正常打开 |
| 失败恢复 | 模拟超时/重试后数据仍然只保存一次 |
| 成本 | 同步本身不触发 LLM；`mcp` 记忆来源下 Mnemox 侧 0 次模型调用；`internal`（默认）按用户配置的 AI 做有界的后台二次记忆，未配置时走启发式（见 9.3） |
| checkpoint 遵从 | `mcp` 来源下，ChatGPT 在 `checkpoint_due` 或用户说“总结/保存这次学习”时确实发出合格的 `checkpoint`，引文逐字、不过度记忆 |

任何涉及平台能力的假设都必须以这次真实 PoC 为准，而不是只根据文档或模型推断。

## 14. 实施阶段

### MCP-0：平台 PoC

- 最小远程 MCP。
- ChatGPT 普通聊天接入。
- `openai/session` 验证。
- 写权限与确认行为验证。
- 最近 turn 窗口、重试、漏调用实验。

**退出条件**：确认普通聊天模式下该体验具备现实可用性。

### MCP-1：只读上下文

- `search_context`
- `get_learning_state`
- 用户认证和 scope
- RetrievalRouter 复用
- 可观察的降级状态

**退出条件**：ChatGPT 能稳定读取当前用户的学习上下文，且不跨用户。

### MCP-2：会话桥接

- `external_chat_sessions`
- `external_chat_turns`
- `sync_conversation` + 每个工具结果的 `conversation_sync`
- 容错有序并集：窗口对齐、补洞、补前缀、幂等
- 每次工具调用一行审计日志（不含内容）
- 原生 `ChatConversation / ChatMessage`
- 前端来源标记

**退出条件**：重复提交、断点重试、漏 1～2 轮、页面加载全部通过；真机上隔了未 @ 的消息后再 @，模型确实补发。

**状态（2026-10-02）**：服务端、测试与审计日志已完成；待真机 @ / 非 @ 实验确认模型会按 `conversation_sync` 补发。

### MCP-3：结构化记忆交接（分阶段 M1～M4）

- M1（后端）：每用户 `memory_source`（`internal` 默认 / `mcp` 可选）；`sync_conversation` 的可选 `checkpoint`（memory candidates、误解、复习提示、证据引文校验）；staged lifecycle；现有锁定、忽略、纠正、删除语义复用；`internal` 来源在同步之后后台用 Mnemox 配置的 AI 做有界二次记忆
- M1 之后（各自需要单独的设计确认）：前端 `memory_source` 开关与 `chatgpt_checkpoint` 来源标签；M2 带用户隔离的 OAuth（需要稳定域名）；M3 意图级写工具（创建任务、目标等，复用 Agent 写草稿与 scope）；M4 插件/技能打包

**退出条件**：候选不会绕过审核，且真实测试证明没有明显记忆污染或重复抽取。

**状态（2026-10-03）**：M1 后端与自动化测试已完成，未部署到正式环境（2026-10-04 已在本地提交 `be5c008`，未推送）。真机行为（ChatGPT 是否发 `checkpoint`、引文是否逐字、长对话是否被截断）尚未验证，需要在“收尾 @ 一次”实验之外再单独验证。

**状态（2026-10-04）**：M2 后端（OAuth + 用户隔离，见 11.1）与自动化测试已完成，2026-10-06 本地提交（未推送）、未部署；确认页（`/oauth/consent`，独立页面，需登录，登录后回到原请求）与“设置 → 已连接应用”（列出连接、改时长、断开）已完成；临时 PoC 的 Web 入口已开启 OAuth。真实 ChatGPT 能否完成连接（会不会用 `none` 换令牌、`_meta.securitySchemes` 是否被识别）待真机验证。

### MCP-4：可选 UI

- 相关概念卡片
- 轻量知识图谱 Widget
- “在 Mnemox 中打开”深链接

**退出条件**：UI 对学习任务有明确价值；无 UI 时所有核心工具仍可正常工作。

## 15. 测试与验收

### 15.1 确定性回归

至少覆盖：

1. 新 external session 创建一条 Conversation。
2. 同一 session 后续调用复用该 Conversation。
3. 同一窗口提交两次，不新增重复消息。
4. 服务端成功但客户端模拟超时后重试，不重复。
5. 已有 `A B C`、收到 `B C D E`，最终为 `A B C D E`。
6. 已有 `A`、收到 `A A`，第二个真实重复 A 能被追加。
7. 无可靠 overlap 时仍写入并标记 `continuity: unverified`，不整窗重复追加、不拒绝。
8. 多用户相同 external session 字符串不能串数据。
9. memory candidate 重放不重复生成同一未审核声明。
10. 用户已忽略/锁定/纠正记忆后，不被同步静默覆盖。
11. 同步后的 Conversation 通过现有 API 和前端正常加载。
12. 删除 external Conversation 时，映射与候选来源遵循现有删除语义。
13. 模型重打字（大小写、空白、标点、截断）后仍能对齐，已存文本不被覆盖。
14. 重复的短消息（如连续两次“继续”）按出现次序对齐，不串位。
15. 只在第 1、4、7 条消息接触的对话回放：从锚点起 / 只发新轮次 / 发全部历史 / 重打字锚点 / 过期锚点，最终得到同一份对话且不重建。
16. 同一对话并行同步只存一次；缺少 `openai/session`、校验失败与未预期异常都有一行不含内容的日志。
17. `checkpoint` 严格校验：未知字段、超长、类型错误在落库之前整体拒绝；工具 schema 里每一层嵌套对象都 `additionalProperties: false`。
18. `mcp` 来源：整条路径 0 次模型调用（`create_provider` 被记录、网络连接被禁用）；重发幂等，新的 checkpoint 增量生效；证据不在已存聊天里、来自错误角色、过短的候选被丢弃并说明原因；保留键被拒绝；保存失败时聊天仍已保存。
19. `internal` 来源：忽略 `checkpoint`；每次有变化的同步只排一遍后台记忆，原样重发不再排；删除的会话和 `mcp` 来源都不排；后台一遍确实只跑一次。
20. 设置接口：需要登录；新用户默认 `internal` 且可来回切换；非法请求体返回 422 且不改动；用户之间互不影响。
21. 迁移 36：升级保留已同步聊天且不给任何人写设置行（默认仍是 `internal`）；数据库层拒绝未知 `memory_source` 与非法的覆盖轮数；降级只撤销 36 增加的部分并可重新升级。
22. 误解记忆键跨进程稳定；已忽略的误解不再重新安排复习。

### 15.2 真实 ChatGPT 验收

必须人工记录：

- 10～20+ 轮学习对话中 MCP 实际被调用的频率；
- 多少轮自然未调用；
- 后续是否能补齐；
- 是否出现重复 turn；
- 写工具确认频率；
- assistant text 与 Mnemox 存储内容的一致性；
- memory candidates 的有效率、过度记忆率和漏记率；
- 使用体验是否真的比 Mnemox 原生 API 聊天更省操作。

## 16. 可观测性

至少记录：

- provider / external session mapping 创建次数；
- 每次工具调用一行日志：工具名、用户、会话短哈希（SHA-256 前 8 位）、耗时、轮数/字符数、状态（ok / invalid / error）；Schema 校验失败也记录，永不记录对话或查询内容；
- 每次 sync 的 received / matched / appended / confirmed / rebuilt 数量；
- `continuity: unverified` 次数；
- sync latency；
- payload size；
- auth / permission failure；
- memory candidates received / staged / rejected（审计日志里是 `cp_candidates` / `staged` / `dropped` 等计数，不含内容）；
- `mcp` 记忆来源下 Mnemox 侧模型调用次数，目标为 0；`internal` 来源单独统计后台二次记忆的次数与成本；
- 外部会话总量、活跃量和最近同步时间。

日志使用内部 ID 或脱敏 ID，不记录凭据。

## 17. 与现有代码的复用关系

当前代码已有可直接复用基础：

| 现有能力 | MCP 方案复用 |
| --- | --- |
| `RetrievalRouter` | `search_context` |
| `ChatConversation / ChatMessage` | 外部聊天原生存储 |
| `ChatMessage.turn_id` + 唯一约束 | 内部 turn 幂等保护 |
| `/conversations/:id` | 原生会话展示 |
| `upsert_conversation_summary` | 外部聊天确定性摘要 |
| Memory Declaration / staged review | memory candidates |
| LearnerModel / learning events | learning signals 的受控落点 |
| Concept / Claim / Graph | ChatGPT 查询和后续 Widget 数据源 |
| Bearer / user scope | MCP Auth Adapter 的现有认证基础 |

需要重构的一点：

> 不应让 MCP 直接调用当前 chat router 中的私有后处理函数。应把“保存完整 turn + 摘要 + 候选写入 + learning event”抽成可被 Mnemox 原生聊天和 MCP 共同调用的领域服务。

## 18. 成本原则

目标成本结构：

```text
ChatGPT subscription inference
        ↓
Mnemox MCP
        ↓
SQL / Retrieval / Graph
        ↓
必要时 embedding / projection
```

MCP 同步链路本身不得新增聊天 LLM 调用。

优先减少：

- 对同一 turn 的二次 memory extraction LLM；
- 可由 ChatGPT 当前推理顺带产生的结构化候选；
- 无必要的 reflection / classification 重复推理。

但 embedding、Knowledge Extraction 或其他用户主动启用的模型能力仍按各自预算管理，不因为接入 MCP 就假装为零成本。

默认的 `internal` 记忆来源会在每次有变化的同步之后，用用户自己配置的 AI 做有界的二次记忆（见 9.3），花的是用户的 AI 额度而不是 ChatGPT 订阅，且没有每日上限；想省掉这部分，切到 `mcp` 来源，由 ChatGPT 在 checkpoint 里完成提炼。未配置 AI 提供商时两种来源在 Mnemox 侧都不产生模型费用。

## 19. 最终产品边界

Mnemox 不与 ChatGPT 争夺“谁是最好用的聊天框”。

Mnemox 的长期价值是：

```text
Knowledge
+ Memory
+ Learner State
+ Learning Evidence
+ Retrieval
+ Graph
+ Review / Scheduling
+ Agent / Coach Logic
```

ChatGPT、Mnemox 原生 AI、Claude、Codex 等只是可以替换的智能入口。

本功能成功后的产品关系应是：

```text
                 ChatGPT
                    │
          ┌─────────┴─────────┐
          │                   │
     Read Context        Sync Learning
          │                   │
          └─────────┬─────────┘
                    ▼
                  Mnemox
                    │
       ┌────────────┼────────────┐
       ▼            ▼            ▼
    Memory       Knowledge     Learning
```

因此，本决策不是“给 Mnemox 加一个导入 ChatGPT 聊天记录的功能”，而是：

> **把 Mnemox 建成模型无关的 Personal Learning Context / Memory Runtime，并允许 ChatGPT 普通聊天成为其中一个低摩擦入口。**

## 20. 官方能力参考

实施时优先复核官方文档：

- ChatGPT Developer mode / MCP Apps：<https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt>
- OpenAI Plugin / MCP Reference：<https://developers.openai.com/plugins/reference>
- Build an MCP Server：<https://developers.openai.com/plugins/build/mcp-server>
- Authentication：<https://developers.openai.com/plugins/build/auth>
- Add UI to MCP Server：<https://developers.openai.com/plugins/build/chatgpt-ui>
- Plugin Architecture：<https://developers.openai.com/plugins/concepts/plugins>

平台行为可能变化；涉及“普通聊天是否持续调用 App、写入确认频率、套餐权限”的结论必须以实现时的实际账户 PoC 为最终依据。
