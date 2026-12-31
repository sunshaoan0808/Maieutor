# 竞品对标基线（2026-12-11 刷新）

**用途：** 本文件是「竞品能力 → 我方差距 → 计划条目」的唯一基线。后续排期、派单、验收口径都以本文件的 P0/P1/P2 编号为准；不再另开对标文档。

**口径（必须遵守）：**
- 只采信可复现证据：APK 实测（`aapt`/`apksigner`/`strings`/反编译产物）、公开仓库源码、自家仓库代码。
- 官网文案、应用商店描述、模型自述一律不作为能力证据；只能作为「宣称」，与实测分列。
- 只吸收机制与产品设计，**不复制第三方专有代码**；AGPL 项目（Torto、zotero-AI-Butler）连代码片段都不搬。

---

## 0. 对标对象与证据强度

| 对象 | 版本/形态 | 证据强度 | 本次用途 |
| --- | --- | --- | --- |
| Socratopia | Android `6.4.0`（`5000022`），7.0MB/7196K | **高**：APK 静态实测（manifest/resources/dex strings/签名） | 端侧壳层与产品机制 |
| Torto | 公开仓库（AGPL-3.0-only） | **高**：源码阅读 | 阅读锚点/高亮重定位 |
| zotero-AI-Butler | `v5.1.1`（AGPL-3.0） | **高**：源码阅读 | 解析队列化、逐章精读、写权限分级 |

---

## 1. Socratopia 壳层（实测硬事实）

APK 结论：**Kotlin 原生壳 + 远程 Web 应用**（`app.socratopia.app`），界面 100% 来自网页；无 `lib/` 目录，不是 Flutter/RN/Unity。

- 包名 `app.socratopia.android`；`minSdk 26`、`targetSdk 36`；单 `classes.dex`（2,182,976 字节）。
- 签名 v2+v3 单签名者；`allowBackup=false`；`usesCleartextTraffic=false`。
- 自身业务类仅 6 个：`MainActivity`、`AndroidUpdateActivity`、`AndroidUpdateReceiver`、`AndroidUpdateWorker`、`LessonReplayService`、`LessonReplayPolicy`。
- 资源高度混淆（`res/zV.9.png`），`res/layout` 为 0 → UI 不在原生侧。
- `assets/` 主体是 PDFBox 的 142 个字体/afm + baseline profile stub。

六项壳能力（照抄对象是**机制**，不是实现）：

1. **登录交接**：WebView 拦截 `^https://app\.socratopia\.app/auth/desktop\?[A-Za-z0-9=&_.%-]{1,1024}$`，把网页登录结果换成一次性凭据回传原生；deep link `socratopia-signin://return`；`getSessionToken`。
2. **JS↔native 消息契约**：`WebMessageListener` + `addOriginMatchedHeader`（只认自家 origin）上行 `postMessage`；下行 `CustomEvent`（如 `socratopia:lesson-replay-command`、`socratopia:native-crash`）。`addJavascriptInterface` 仅留给文件 vault。
3. **本地 PDF 解析**：PDFBox-Android 在设备上抽文本，原文不出设备、只上传文本。
4. **Vault 备份**：`pdf-vault-backup-staging-v1` + BouncyCastle 加密；错误码 `VAULT_BACKUP_CORRUPT` / `VAULT_BACKUP_TOO_LARGE` / `VAULT_BACKUP_ACCOUNT_MISMATCH`。换机靠自家导出，不靠系统备份。
5. **前台朗读**：`LessonReplayService`（`foregroundServiceType=MEDIA_PLAYBACK`）+ 通知栏 play/pause/prev/next。
6. **壳自更新**：`REQUEST_INSTALL_PACKAGES` + `UPDATE_PACKAGES_WITHOUT_USER_ACTION` + Worker/Activity + `update_integrity` 安装前校验。

> 注意：`UPDATE_PACKAGES_WITHOUT_USER_ACTION` 属系统级权限，普通侧载 APK 拿不到。实测结论是「预留口子 + 生态渠道才生效」，我们的 Android 侧**不按静默更新做方案**。

产品层机制（同一份基线，供产品参考，不进工程排期）：S+A+M 三段定位、苏格拉底单问推进、动漫伴侣+世界观、machine reading、compute credits 计费、figurine 收集、每日/周报邮件。

---

## 2. 我方现状（自家仓库实测，2026-12-11）

| 面 | 现状证据 | 结论 |
| --- | --- | --- |
| Android 壳 | `/root/maieutor-thin`：`app/src/main/java/com/maieutor/thin/MainActivity.java` 单文件 325 行；manifest 仅 `INTERNET` + `ACCESS_NETWORK_STATE`、只有一个 `MAIN/LAUNCHER` activity；包名 `com.maieutor.thin`、`0.1.0`、minSdk 24 / target 34 | 纯 WebView 壳（文件选择、外链、返回键、断网重试、下载兜底），**无 scheme、无 JS 桥、无本地解析、无后台服务、无更新** |
| 登录态 | thin 完全依赖 WebView Cookie（`CookieManager`，无 token 交接） | 清缓存/换设备/冷启动异常即掉登录，无原生兜底 |
| 桌面壳 | `/root/Maieutor/desktop`：Electron + `electron-updater`（`build.publish` → GitHub），`desktopAuth.js` 用 `safeStorage` 加密保存账号密码，`extraResources` 内置后端 sidecar `mnemox-backend` | 桌面自带后端、自带更新；**与 Socratopia 的 remote-only 架构不同，不要照搬** |
| 资料解析 | `backend/app/services/material_service.py` `create_material()` → `extract_text_isolated` 服务端同步抽文本（300s 上限） | 整包上传 + 服务端解析；无端侧抽取 |
| 导出 | `backend/app/routers/account.py`（`POST/GET /export`、`/export/{id}/download` 异步任务）+ `routers/anki.py` 卡片导出 | 有账户级导出框架，**缺「资料+笔记+批注+高亮」单包** |
| 朗读 | `grep -rn 'speechSynthesis' frontend/src` → 0 命中；后端无 TTS | 无朗读能力 |
| 阅读锚点 | 已上线（`0db57d8`）：`quote/quote_prefix/quote_suffix/content_hash/device_id` + 自愈 | 对标 Torto 的机制已落地，见 §5 |

---

## 3. 差距 → 计划基线

编号规则：`CB-P0-x` / `CB-P1-x` / `CB-P2-x`（Competitor Baseline）。**验收必须是可复现命令或真机截图，不接受「已实现」自述。**

### CB-P0-1 端侧登录交接（Android）

- **目标**：网页登录成功 → 一次性码 → deep link 回壳 → 壳把会话落到自身存储（`EncryptedSharedPreferences` 或 Cookie 注入），清 WebView 缓存不掉登录。
- **后端落点**：新增 `POST /api/auth/desktop/code`（登录态下签发，60s TTL、单次消费、绑 user_id+device_id，落库可撤销）与 `POST /api/auth/desktop/exchange`（码换 access token）；复用 `app/auth.py:63-95` 的 `create_access_token`，不得新造 JWT 逻辑。
- **Web 落点**：登录成功后跳 `https://<host>/auth/desktop?code=...`（静态落点页，仅做「回到 App」按钮 + 复制码），与 Socratopia 同形态。
- **壳落点**：`AndroidManifest.xml` 加 `<intent-filter>`（scheme `maieutor-thin`、host `signin`）；`MainActivity.onNewIntent` 处理 `maieutor-thin://signin?code=`；`WebViewClient.shouldOverrideUrlLoading` 拦 `/auth/desktop?code=`；换到的 token 用 `CookieManager.setCookie(host, "mnemox_access_token=...; Secure; HttpOnly 不可设→ Secure; SameSite=Lax")` 写入并 `flush()`。
- **验收**：`curl -X POST /api/auth/desktop/code` → 200 带 `code`；同码第二次 exchange → 401；60s 后 → 401；真机：网页登录 → 自动回壳 → `kill` 进程重开 → 仍是登录态；`adb shell pm clear` 后 → 需重新登录（预期行为）。
- **风险**：thin 用 `mnemox_access_token` Cookie 名，与生产一致（见 §2），改名前必须先确认 web 端 `credentials` 读取逻辑。

### CB-P0-2 JS↔native 消息契约收敛

- **目标**：在引入任何 JS 桥之前先定契约，避免后续散落 `addJavascriptInterface`。
- **形态**：下行 `window.dispatchEvent(new CustomEvent('maieutor:native', {detail}))`；上行 `window.MaieutorNative.postMessage(JSON)`，原生侧 `WebMessageListener` + origin 白名单（只认配置的生产域名）。消息体带 `type/ver/reqId`，未知 `type` 直接丢弃并打日志。
- **落点**：`/root/maieutor-thin` 新增 `NativeBridge.java`（当前 `MainActivity` 不接收任何桥调用，属新增而非改造）；`frontend/src/lib/nativeBridge.ts`（仅当 `window.MaieutorNative` 存在时启用，Web 端行为不变）。
- **验收**：真机 `chrome://inspect` 里 `MaieutorNative` 存在且仅有 `postMessage` 一个方法；非法 origin 注入被拒；Web 端（无壳）构建产物不含桥依赖报错。

### CB-P1-1 端侧文本抽取（PDF 先行）

- **目标**：PDF 在设备上抽文本、只上传文本；省流量、隐私卖点、为离线阅读铺路。
- **落点**：thin 引入 PDFBox-Android（注意 `assets` 字体体积，Socratopia 142 个 afm 是信号）；抽完走 `POST /api/materials/text-import`（新增，body：`title/text/page_marks`），复用现有解析入库链路但跳过 `extract_text_isolated`。
- **验收**：39MB PDF 真机抽取 → 上传体积 < 2MB；服务端 `materials.content_status='extracted'` 且字数与网页端一致（±1%）；抽取失败要有可见错误（对标 `VAULT_BACKUP_*` 风格错误码）。
- **不做**：DOCX/PPTX/EPUB 端侧解析（收益低、库体积大）。

### CB-P1-2 学习数据单包导出（Vault 等价物）

- **目标**：一键导出「资料元数据 + 笔记 + 批注 + 高亮 + 阅读进度」为 zip（Markdown + JSON），可选口令加密。
- **落点**：复用 `account.py` 的异步导出任务框架（`POST /export` → 202 → `GET /export/{id}/download`），新增 `kind=study_vault`；打包用现有 `zipfile`，加密用 `pyzipper` 或 **明确不做加密**（不引入 BouncyCastle 等价依赖）。
- **验收**：导出包内 `manifest.json` 含 schema 版本 + 计数；条目数与 API 列表一致；错误场景（超 500MB / 任务失败）返回明确错误码，不返回空包。
- **对标取舍**：Socratopia 用加密 vault 是因为 `allowBackup=false` 且数据全在设备；我方数据在服务端，加密优先级降为 P2。

### CB-P1-3 朗读 + 前台服务

- **目标**：阅读页可朗读，锁屏可控，页面切后台不中断。
- **落点**：前端 `speechSynthesis`（零依赖，先做 Web 端，桌面/手机浏览器即用）；Android 壳后续加 `MediaSession` + 前台服务（`foregroundServiceType=MEDIA_PLAYBACK`）承接网页播放，通知栏只做 play/pause/stop。
- **验收**：Web 端真机（安卓 Chrome）可朗读并高亮当前句；切后台 30s 不中断；锁屏有媒体控制（壳侧）。
- **顺序**：先 Web 端（1 天），壳侧等 CB-P0-2 契约落地后再做。

### CB-P2-1 壳内更新提示（不做静默安装）

- **目标**：启动检查版本 → 提示 → 浏览器下载 APK。**不申请** `REQUEST_INSTALL_PACKAGES` 静默安装。
- **落点**：thin 启动 `GET /api/app/version?platform=android`（后端新增，返回 `versionCode/downloadUrl/notes`）；壳比对 `BuildConfig.VERSION_CODE`。
- **验收**：后端改版本号 → 真机冷启动弹提示 → 点按跳系统浏览器下载；`versionCode` 相同不提示。

### 明确不做（冻结，写进基线以免反复讨论）

| 项 | 理由 |
| --- | --- |
| 静默自更新（`UPDATE_PACKAGES_WITHOUT_USER_ACTION`） | 系统级权限，侧载拿不到；有合规风险 |
| 离线全量阅读（原文留设备 + 本地库） | 与 remote-WebView 架构冲突，等于重写客户端 |
| compute credits 计量 / figurine 抽卡 / 动漫伴侣世界观 | 运营与内容资产护城河，抄界面无收益 |
| 相邻高亮自动合并、向量时钟多端合并、EPUB CFI | 收益低于维护成本（Torto 对标已定）。**2026-12-13 注**：EPUB CFI 按 `2026-12-13-reader-experience-refresh.md` 裁决 1 有条件解冻——仅用于 EPUB 单书内部定位与高亮锚点；多端进度合并、相邻高亮自动合并继续冻结 |

---

## 4. 与既有计划的关系（防重复排期）

- **P-1 课程优先 IA 重构**（`docs/plans/2026-12-10-ai-butler-borrowables.md` §P-1、`2026-12-11-course-first-ia-blueprint.md`）仍是主线，本文件不抢占。
- **P0 资料解析队列化** 继续按 borrowables 计划执行；CB-P1-1 只改「文本从哪来」，不改队列。
- 本文件新增的是**端侧壳层轨道**（CB-P0-*）与**数据出口轨道**（CB-P1-2/P1-3），二者都不阻塞 Web 主线。
- 已完成的阅读锚点（`0db57d8`）不再进排期，只在对标表里保留为「已吸收」。
- **2026-12-13 刷新的阅读体验排期**（A 线配图清洗收尾 + B 线 EPUB 阅读）独立成文 `2026-12-13-reader-experience-refresh.md`，它是这两条线的唯一排期源；本文件只在 §5 追加"已吸收"行，不复制任务清单。

## 5. 已吸收清单（避免重复立项）

| 来源 | 机制 | 落地 |
| --- | --- | --- |
| Torto | 多信号锚点（quote/prefix/suffix/hash/device） | `models/reading_state.py` + 迁移 92/93 |
| Torto | 指纹不符 → 片段重定位 + 前后文打分自愈 | `services/reading_state_service.py`、`frontend/src/features/materials/readingAnchor.ts` |
| Torto | 高亮覆盖去重 | `services/highlight_service.py` |
| zotero-AI-Butler | 解析队列化 / 逐章精读 / 写权限分级 | 已在 borrowables 计划排期（未实现） |
| leeef-reader | foliate-js（MIT）：EPUB 分页、PDF 自动裁边、金句卡、TTS | 仅吸收机制与 MIT 依赖，排期见 `2026-12-13-reader-experience-refresh.md`（未实现）；leeef 本体 AGPL 代码一律不搬 |

## 6. 维护规则

1. 每拿到新竞品实测（APK/仓库），先在本文件「§1/§0」追加证据，再改 §3 排期；**不允许只在聊天里得结论**。
2. 每条 CB-* 完成后在此标注 `已上线 <commit>` 并写明验收命令，未跑验证不得标完成。
3. 本文件与 `docs/roadmap.md` §0.4 必须同步；冲突以本文件为准，roadmap 只留摘要。

---

# 第二轮对标（2026-12-13）：问答可信度 / 资料结构 / 多源检索

## 7.0 对象与证据强度

| 对象 | 仓库与版本 | 许可 | 证据来源 | 规模 |
| --- | --- | --- | --- | --- |
| paper-qa | `future-house/paper-qa` @`c692d0d`（2026-10-25） | Apache-2.0 | 源码通读 `src/paperqa` | 11,745 行 Python |
| docling | `docling-project/docling` v2.158.0 @`8020a63` | MIT | 源码结构 + 分阶段实现 | 361 个 .py / 134,904 行 |
| open-notebook | `lfnovo/open-notebook` v1.16.0 @`214788a` | MIT | 源码 + 官方概念文档 | 45,596 行 Python |

三者许可均允许吸收实现思路；仍按老规矩执行：**只吸收机制，不整包引入、不复制代码片段**。

## 7.1 三条可借机制（带源码位置）

**A. paper-qa：证据先够，再允许作答**

- `src/paperqa/settings.py:95-165`：`evidence_k=10`、`evidence_relevance_score_cutoff=1`（0-10 分制）、`answer_max_sources=5`、`get_evidence_if_no_contexts=True`。
- `src/paperqa/agents/tools.py:218-311`：`gather_evidence` 工具，按子问题追加证据；`:323-390` `gen_answer` 的工具描述里写死「至少有 5 条来自多个来源的证据再调用」。
- `settings.py:1180-1200`：拼上下文时按分数 cutoff 过滤，低分证据**根本不进 prompt**。
- 价值：把「答不出」变成「先去补证据」，而不是让模型拿 5 条弱证据硬编。

**B. docling：版面是分层流水线，不是一步到位**

- `docling/models/stages/`：`layout` → `reading_order`（`readingorder_model.py` 1,250 行）→ `table_structure`（`table_structure_model.py` 505 行 / `_v2.py` 577 行）→ `page_assemble` → `heading_hierarchy`。
- 每层可单独替换；代价是 torch + `docling-ibm-models`（整包 361 文件、13.5 万行）。
- 价值：**借分层与「表格独立成阶段」的思路**，不借它的运行时（我方后端不装 torch）。

**C. open-notebook：一问多搜 + 产物挂在资料上**

- `docs/2-CORE-CONCEPTS/chat-vs-transformations.md`：Ask = 策略模型先拆多条搜索词 → 逐条检索 → 合成一条带引用答案；Transformations = 对单份 source 跑模板，结果存成 `SourceInsight` 挂在 source 下（`open_notebook/domain/notebook.py:359`），下次直接读，不重算。
- 价值：把「检索」和「一次性生成」从问答主链路里解耦，两个都能省 token。

## 7.2 我方现状（2026-12-13 实测，仓库当前 HEAD）

| 维度 | 实测证据 | 结论 |
| --- | --- | --- |
| 混合检索 | `services/material_retrieval_backend.py:859-863` 向量 + 关键词双路，融合取 top；`services/rag_rerank_service.py` 可插拔 rerank（`RAG_EMRANK_ENABLED=False` 默认关） | **已具备**，paper-qa 的 hybrid 不是缺口 |
| 检索参数 | `app/config.py:127-128`：`RAG_TOP_K=5`、`RAG_SIMILARITY_THRESHOLD=0.3`，runtime 可覆盖 | 可调，但一次定生死 |
| 查询改写/分解 | 全仓 grep `rewrite_query\|sub_query\|decompose\|multi_query\|expand_query` 命中 7 处**全是 SQLAlchemy `.subquery()`**，无任何检索改写逻辑；`services/material_service.py:676` 单次 `backend.search` | **真缺口**：一问一检索 |
| 引用校验 | **实测否掉了原判断**：`chat_messages` 全库仅 1 条 assistant 含 `[P.`；检索 `excerpt` 里带的是 `[第 N 页]` 文本标记（`retrieval_router.py` 的 `RetrievalHit` 无 page 字段），前端 `ui/controls.tsx` 的 `Cite` 组件**导出但零调用** | **真缺口**：没有引用契约（页码/校验/可点） |
| PDF 表格 | `utils/file_extract.py` 中 `table` 仅 1 处命中（docx 的 `from docx.table import Table`），PDF 侧零逻辑 | **真缺口**：表格进 chunk 变乱序文本 |
| 阅读顺序 | 按 pypdf 抽取顺序拼接，无列切分、无 bbox | **真缺口**：双栏必串栏 |
| 记忆调度 | `fsrs>=5.0.0` 已在 `requirements.txt:35`，调度器已接 | **已具备**，不再立项 |
| 证据门槛 | 有 0.3 相似度硬阈值，但无「证据是否够答」的判断 | 半具备 → 见 CB2-P0-1 |

## 7.3 排期条目

### CB2-P0-1 证据不足 → 自动补检索一轮（借鉴 paper-qa `gather_evidence` + open-notebook Ask）

- **机制**：先出 1 条主查询检索；若命中 chunk 数 < 3、或最高分 < 0.45、或问题含「对比/分别/为什么」等复合结构，则由**同一次调用**的轻量 prompt 拆出 2-3 条子查询，再检索一轮，按 `chunk_key` 去重合并，取 `top_k*2` 重排后进上下文。
- **落点**：`app/services/chat_stream_pump.py`（问答检索入口）+ `services/material_service.py:676` 附近抽 `retrieve_multi(question, scope)`；参数走 runtime settings，默认对「长答/课程答疑」开启，快速问答保持单次。
- **代价**：复合问题多 1 次小模型调用（约 200 token 输入 / 80 输出），非每题都触发。
- **验收**：固定 12 题跨章题集，对比改动前后「首答引用条数 / 命中页覆盖率 / P95 延迟」；给出数字才算完成，主观「感觉好点」不算。

### CB2-P0-2 建立引用契约：hits 带页码 → 只许引用给定页 → 前端可点

- **病根（实测）**：`RetrievalHit` 只有 `material_id / chunk_index / excerpt`，页码只以 `[第 N 页]` 文本混在 excerpt 里；prompt 没给引用格式；`Cite` 组件零调用；全库仅 1 条回答出现过 `[P.`。所以「引用」目前是模型自由发挥，无法核验也无法跳转。
- **机制**：检索命中时从 chunk 文本解析 `[第 N 页]`（多页 chunk 取跨度 `第 a-b 页`）写入 `metadata["page_from"/"page_to"]`；system prompt 规定引用格式 `[[P.n]]` 且「只能引用给定页码」；生成后按本次 contexts 页码集合校验，越界引用降级为纯文本并计数。
- **落点**：`services/retrieval_router.py`（解析页码）、`services/material_retrieval_backend.py`（chunk 若已有 page 字段优先用）、prompt 组装处、前端 `ui/controls.tsx` 的 `Cite` 接进消息渲染并跳 `/materials/<id>?page=n`。
- **验收**：抽 20 个真实问答，引用页码必须全部落在本次 contexts 内（100%）；点 pill 跳到对应页（headless 断言 reader 页码变化）；伪造 `[[P.999]]` 被降级。

### CB2-P0-3 检索结果去重（实测缺陷）

- **病根（实测）**：`search('再流焊 温度曲线', user_id=2)` 返回 3 条，其中 `material_id=9` 的第 1、3 条 **excerpt 完全相同**（一条走 Chroma `backend`、一条走关键词 `retrieval_backend`，`chunk_index` 不同但文本一致）→ 5 条上下文里 2 条是同一段，实际有效证据只剩 4 条，还会让模型重复表述。
- **机制**：合并阶段按 `sha1(去空白 excerpt)` 去重，保留分数更高/来源更完整的一条，并把 `metadata.duplicate_of` 记原 chunk 便于排查。
- **落点**：`services/retrieval_router.py` 双路融合处（`_search_materials` 返回前）。
- **验收**：上述 query 复跑从 3 条变 2 条且无重复文本；随机 10 条 query 前后对比，命中页集合不减（只删重复）。

### CB2-P1-1 PDF 规则表格 → GFM 表格（借鉴 docling `table_structure` 独立性）

- **机制**：解析阶段识别有框线表格（`pdfplumber`，MIT），按单元格还原成 GFM 表格并**保留表头**写进 chunk；无框线表格先不动（后续用 LLM 兜底，仅对「多列对齐检测命中」的页触发 1 次）。
- **落点**：`app/utils/file_extract.py` PDF 分支、`services/material_service.py` 分块前。
- **验收**：5 份含表资料（教材/工艺单/参数表），表格单元格还原率 + 20 个「查表类」问答抽查；表格 chunk 必须能被子问题正确命中。

### CB2-P1-2 双栏阅读顺序（借鉴 docling `reading_order` 阶段）

- **机制**：用 pypdfium2 文本块坐标做列切分，仅处理「列间隙 > 页宽 8%」的明显双栏页，按列优先重排后再拼文本。
- **落点**：`app/utils/file_extract.py` PDF 分支（复用已有 pypdfium2 依赖，不新增重依赖）。
- **验收**：3 份双栏论文/讲义，前 2,000 字无串栏；单栏文档输出与改动前逐字节一致（防回归）。

### CB2-P2-1 资料 insight 落库复用（借鉴 open-notebook `SourceInsight`）

- **机制**：deepread/海报等一次性产物落库（`material_id + kind + prompt_version + content`），阅读器二次打开命中缓存直接返回；用户手改后写 `edited_at`，不再被自动覆盖。
- **落点**：新增迁移 + `services/material_service.py`；前端 `features/materials` 详情区。
- **验收**：同资料二次打开日志显示缓存命中且无模型调用；手改内容在重新生成后仍保留。

## 7.4 明确不做

- **整包 docling**：torch + 13.5 万行，后端镜像 +2.5GB，手机端收益不成比例 → 只借分层与表格阶段。
- **paper-qa 完整 ReAct agent**：每题 3-5 轮 LLM，成本翻倍 → 只借「补检索一次」。
- **open-notebook 的双人对谈播客**：现阶段手机端朗读（PlaybackService）已够 → 不排期。

## 7.5 已具备（复核过，不再立项）

- 混合检索（向量 + 关键词融合）与可插拔 rerank —— 见 §7.2 第 1 行。
- FSRS 记忆调度。
- `[第 N 页]` 页码标记在 chunk 文本里（实测 `retrieval_router.py` 返回的 excerpt 含此标记），**但没有结构化 page 字段、没有引用格式约定、没有校验、`Cite` 组件零调用** → 见 CB2-P0-2，这是「缺链路」不是「缺校验」。
- 单包学习数据导出（`study_vault`，account.py）。
