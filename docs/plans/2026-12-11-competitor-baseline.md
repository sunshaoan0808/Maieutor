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
| 相邻高亮自动合并、向量时钟多端合并、EPUB CFI | 收益低于维护成本（Torto 对标已定） |

---

## 4. 与既有计划的关系（防重复排期）

- **P-1 课程优先 IA 重构**（`docs/plans/2026-12-10-ai-butler-borrowables.md` §P-1、`2026-12-11-course-first-ia-blueprint.md`）仍是主线，本文件不抢占。
- **P0 资料解析队列化** 继续按 borrowables 计划执行；CB-P1-1 只改「文本从哪来」，不改队列。
- 本文件新增的是**端侧壳层轨道**（CB-P0-*）与**数据出口轨道**（CB-P1-2/P1-3），二者都不阻塞 Web 主线。
- 已完成的阅读锚点（`0db57d8`）不再进排期，只在对标表里保留为「已吸收」。

## 5. 已吸收清单（避免重复立项）

| 来源 | 机制 | 落地 |
| --- | --- | --- |
| Torto | 多信号锚点（quote/prefix/suffix/hash/device） | `models/reading_state.py` + 迁移 92/93 |
| Torto | 指纹不符 → 片段重定位 + 前后文打分自愈 | `services/reading_state_service.py`、`frontend/src/features/materials/readingAnchor.ts` |
| Torto | 高亮覆盖去重 | `services/highlight_service.py` |
| zotero-AI-Butler | 解析队列化 / 逐章精读 / 写权限分级 | 已在 borrowables 计划排期（未实现） |

## 6. 维护规则

1. 每拿到新竞品实测（APK/仓库），先在本文件「§1/§0」追加证据，再改 §3 排期；**不允许只在聊天里得结论**。
2. 每条 CB-* 完成后在此标注 `已上线 <commit>` 并写明验收命令，未跑验证不得标完成。
3. 本文件与 `docs/roadmap.md` §0.4 必须同步；冲突以本文件为准，roadmap 只留摘要。
