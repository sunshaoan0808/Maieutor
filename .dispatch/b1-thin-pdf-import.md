# 任务：瘦壳 PDF 抽文本导入 + MediaSession 前台服务（批 B，只改 /root/maieutor-thin）

仓库 `/root/maieutor-thin`：纯 Java、手写离线构建（`tools/build-apk.sh`：javac + d8 + aapt2），**没有 Gradle**。

## 已经就绪，别再下载/别再碰 /tmp
- `libs/pdfbox-android.jar`（PDFBox-Android 2.0.27.0 的 classes.jar，1.7M）已放好。
- `app/src/main/assets/com/tom_roush/...`（PDFBox 资源）已放好，`aapt2 link -A` 已接。
- `tools/build-apk.sh` 已能自动把 `libs/*.jar` 加进 javac classpath 与 d8 `--classpath`，**无需再改构建脚本**（除非确实必要）。
- 用 `PDFBoxResourceLoader.init(getApplicationContext())` 初始化后再用 `PDFTextStripper`。
- 版本号已是 2.9.0 / 20900，**不要动**。
- 网络只在运行时访问 `BaseUrl`；**不要联网下载任何东西**，不要写 `/tmp`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash`；禁止 `docker`；禁止读 `/root/Maieutor/.env`。
- 不许自述成功：每步以真实命令输出为准，最后贴 `BUILD_EXIT`。

## 目标 1：端侧 PDF 抽文本导入（CB-P1-1 壳侧）
后端**已有**并验证过 `POST /api/materials/create`（需登录态 Cookie `mnemox_access_token`），请求体：
```json
{"title":"文件名.pdf","content":"第1页文本\n\n---\n\n第2页文本","file_type":"pdf","page_count":12}
```
做法：
1. 入口：主 Activity 里加一个菜单项或浮动按钮，`ACTION_OPEN_DOCUMENT`（`type=application/pdf`，`CATEGORY_OPENABLE`，`FLAG_GRANT_READ_URI_PERMISSION`）。
2. 抽文本：`ContentResolver.openInputStream(uri)` → `PDDocument.load` → `PDFTextStripper` 逐页取文本 → 用 `"\n\n---\n\n"` 拼接，`page_count` = 实际页数。用完 `document.close()`。
3. 提交：`HttpsURLConnection` 到 `BaseUrl + "/api/materials/create"`，`Cookie` 头从 `CookieManager.getInstance().getCookie(BaseUrl)` 取整串；超时 connect 15s / read 60s；大正文（>15MB）直接拒绝并提示。
4. 反馈：成功 Toast「已导入：<title>（<n> 页）」；401 提示「请先在 App 内登录」；抽到 0 字符（扫描件）提示「这是扫描件，抽不到文字」；其他错误提示状态码。
5. 后台线程执行，处理中禁用重复点击，不阻塞 WebView。

## 目标 2：MediaSession + 前台服务（CB-P1-3 壳侧）
Web 端朗读用 `speechSynthesis`，壳侧只让通知栏可控：
1. 新建 `PlaybackService`：`foregroundServiceType="mediaPlayback"`、`START_NOT_STICKY`，`MediaSession` metadata 用正在朗读的资料标题；通知含 play/pause + stop 两个 action。
2. Web → 原生：现有 `postMessage` 通道收到 `{type:"speech", state:"playing"|"paused"|"stopped", title?}` 时 start/stop 服务并更新通知。
3. 原生 → Web：通知动作注入 `window.dispatchEvent(new CustomEvent('maieutor:native', {detail:{type:'speech', action:'pause'|'resume'|'stop'}}))`。
4. 权限只加 `FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_MEDIA_PLAYBACK`、`POST_NOTIFICATIONS`；**不要** `REQUEST_INSTALL_PACKAGES`。服务在 Activity `onDestroy` 解绑，`stop` 时 `stopSelf()`。

## 验收（真实输出）
- `bash tools/build-apk.sh` → `BUILD_EXIT=0`；`aapt2 dump badging build/apk/maieutor-thin.apk | grep -E '^package|uses-permission'`。
- `ls -lh build/apk/maieutor-thin.apk`（预置 PDFBox 后约 1.6M，报实际值）。
- 列出改动文件 + 哪些只能真机验证（本机无 adb、无模拟器）。
