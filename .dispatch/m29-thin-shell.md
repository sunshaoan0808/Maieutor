# 任务：M29 瘦壳（Android WebView）登录交接 + 原生桥

仓库：`/root/maieutor-thin`（纯 Java + 手写离线构建，**没有 Gradle**）。你只改这个仓库。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash`；禁止 `docker`；禁止读 `/root/Maieutor/.env*`、任何密钥文件。
- 只改「允许的文件」。不新增第三方依赖、不引入 androidx（本机离线构建拿不到 aar）。
- 注释中文；代码风格跟随现有 `MainActivity.java`（2 空格缩进、`mXxx` 不用、字段直接命名）。
- 前端/后端由另外的 agent 并行实现，按下面契约写，别改别的仓库。

## 允许改的文件
- `app/src/main/AndroidManifest.xml`
- `app/src/main/java/com/maieutor/thin/MainActivity.java`
- `app/src/main/java/com/maieutor/thin/NativeBridge.java`（新增）
- `tools/build-apk.sh`（仅在必须时补 `sources.txt` 收集，例如把新 java 文件纳入编译）

## 构建/自检命令（必须真跑）
```bash
cd /root/maieutor-thin && bash tools/build-apk.sh https://maieutor.310808.xyz
```
成功标志：脚本跑完并生成 `build/apk/*.apk`（贴出 APK 路径与 `ls -lh` 结果）。

## 后端契约（已定）
- `POST /api/auth/desktop/code`：带登录 cookie，body `{"device_id": "..."}` → `{"code": "...", "expires_in": 60, "deep_link": "maieutor-thin://signin?code=..."}`
- `POST /api/auth/desktop/exchange`：公开，body `{"code": "...", "device_id": "..."}` → JSON 里含 `access_token`（与 `/auth/login` 的 `TokenResponse` 同形状），同时响应带 `Set-Cookie: mnemox_access_token=...`
- 失败一律 401。

## 要做的 3 件事

### 1. 深链入口
- `AndroidManifest.xml` 给 `.MainActivity` 追加第二个 `<intent-filter>`：
  `<action android:name="android.intent.action.VIEW"/>`、`<category DEFAULT/>`、`<category BROWSABLE/>`、`<data android:scheme="maieutor-thin" android:host="signin"/>`。
- `MainActivity`：`onNewIntent(Intent)` 里取 `intent.getData()`，`scheme=maieutor-thin && host=signin` 时取 `code` 参数 → `setIntent(intent)` 后调用 `handleSigninCode(code)`；`onCreate` 里也要处理初次启动带的 intent（冷启动场景）。

### 2. `handleSigninCode(code)`
- 新开后台线程（`new Thread(...)` + 自建 `Handler(Looper.getMainLooper())` 回主线程），用 `HttpsURLConnection` POST `${host}/api/auth/desktop/exchange`，body JSON `{"code":..., "device_id": androidId()}`，`Content-Type: application/json`，超时 8s/8s。
- 成功（HTTP 200）：从 JSON 里取 `access_token` → `CookieManager.getInstance().setCookie(host, "mnemox_access_token=" + token + "; Path=/; Secure; SameSite=Lax")` → `flush()` → `web.reload()` → `Toast` 提示「已登录，正在返回」。
- 失败：`Toast`「登录码已失效，请重新登录」→ `web.loadUrl(baseUrl + "/login")`。
- `device_id`：`Settings.Secure.getString(getContentResolver(), Settings.Secure.ANDROID_ID)`，取不到用 `"unknown-device"`。
- 明文 HTTP 禁止（manifest 已 `usesCleartextTraffic=false`），只走 https。

### 3. 网页侧拦截 + 原生桥
- `WebViewClient.shouldOverrideUrlLoading`：若 URL 是 `${host}/auth/desktop?...&code=`，取出 `code` 直接走 `handleSigninCode(code)`（不进页面），返回 `true`；其余逻辑保持现状（外链走系统浏览器等）。
- 新增 `NativeBridge.java`：
  - `class NativeBridge { NativeBridge(WebView web, String allowedOrigin) }`，注册方式 `web.addJavascriptInterface(bridge, "MaieutorNative")`。
  - **唯一** `@JavascriptInterface public void postMessage(String json)` 方法（不得多暴露任何方法）。
  - origin 白名单：方法内用 `web.getUrl()` 取当前页面 URL，`Uri.parse(url).getScheme()+"://"+host` 必须等于构造时传入的 `allowedOrigin`（`https://<host>`），不等则 `Log.w` 并直接丢弃。
  - 消息体解析：`org.json.JSONObject`，要求 `type` 为字符串且长度 ≤ 64，否则丢弃；解析成功打 `Log.i("MTBridge", ...)`。
  - **说明**：本机离线构建没有 androidx `WebViewCompat`，因此用 JS interface + 运行时 origin 校验代替 `WebMessageListener`，在类注释里写清这个偏差与原因。
- `MainActivity.onCreate` 在 `web` 初始化后注册桥：`new NativeBridge(web, "https://" + Uri.parse(baseUrl).getHost())`；`onDestroy` 里 `removeJavascriptInterface("MaieutorNative")`。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. `bash tools/build-apk.sh` 的真实输出尾部（含 APK 路径与大小）
3. 未完成 / 有疑虑的地方（没有就写「无」）
