# 任务：瘦壳冷启动版本检查 + 版本号统一（/root/maieutor-thin）

仓库：`/root/maieutor-thin`（纯 Java + 手写离线构建，**没有 Gradle**）。只改这个仓库。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash`；禁止 `docker`；不读 `/root/Maieutor/.env`。
- 必须真跑 `bash tools/build-apk.sh` 并用 aapt2 从**成品 APK** 验证权限与版本，不能只改源码就当完成。

## 现状
- `tools/build-apk.sh` 第 43 行用 `sed` 往 manifest 注入 `android:versionCode="1" android:versionName="0.1.0"`，硬编码。
- `app/src/main/java/com/maieutor/thin/MainActivity.java`：WebView + 交接码 exchange（`maieutor-thin://signin`）、`NativeBridge` 单方法 `postMessage`。
- 服务端已上线 `GET https://maieutor.310808.xyz/api/app/version?platform=android`，返回 `{platform, version, version_code, min_supported_version_code, download_url, notes, published_at}`。

## 任务 1：版本号统一到 2.8.0 / 20800
- `build-apk.sh` 里改成从变量注入：`VERSION_NAME="${VERSION_NAME:-2.8.0}"`、`VERSION_CODE="${VERSION_CODE:-20800}"`，sed 时用这两个变量，允许命令行覆盖。
- 验收：`aapt2 dump badging` 输出里 `versionCode='20800' versionName='2.8.0'`。

## 任务 2：冷启动版本检查（不做静默安装）
- 新建 `app/src/main/java/com/maieutor/thin/UpdateChecker.java`：
  - `check(Context, String baseUrl, int currentVersionCode, Callback)`；
  - `HttpsURLConnection` GET `/api/app/version?platform=android`，连接/读取超时各 **4000ms**，`User-Agent: MaieutorThin/<versionName>`；
  - 解析 `version` / `version_code` / `download_url` / `notes`（用 `org.json.JSONObject`，Android 自带）；
  - 任何异常（网络、JSON、字段缺失）**静默失败**，不弹任何提示、不影响 WebView。
- 触发时机：`MainActivity` 在 WebView `onPageFinished` **之后**用单线程 `Executor` 异步检查，结果回 `runOnUiThread` 弹 `AlertDialog`：
  - 标题：`发现新版本 <version>`；正文：`notes`（空则 `建议升级到最新版本。`）；
  - 按钮：`稍后`（关闭）/ `下载`（`Intent.ACTION_VIEW` 打开 `download_url`，没有 `download_url` 就不显示下载按钮）；
  - **不申请** `REQUEST_INSTALL_PACKAGES`，不写任何安装逻辑。
- 同一 `version_code` 只提示一次：`SharedPreferences` 存 `dismissed_version_code`，等于远端版本时不再弹；远端版本更高才重新弹。
- 每次进程只检查一次（静态 `AtomicBoolean` 或 Activity 级标志），避免 WebView 重载后重复弹窗。

## 任务 3：验证
- `bash tools/build-apk.sh` → 退出码 0，且 `build/apk/maieutor-thin.apk` 更新。
- `/usr/lib/android-sdk/build-tools/29.0.3/aapt2 dump badging build/apk/maieutor-thin.apk | grep -E "^package|uses-permission"`
  - 断言 `versionCode='20800' versionName='2.8.0'`
  - 断言**没有** `REQUEST_INSTALL_PACKAGES`
  - 断言仍只有 INTERNET（+ 原有权限）
- `/usr/lib/android-sdk/build-tools/29.0.3/aapt2 dump xmltree --file AndroidManifest.xml build/apk/maieutor-thin.apk | grep -iE 'scheme|host'` 确认 `maieutor-thin/signin` 仍在。
- 公网接口自测：`curl -s 'https://maieutor.310808.xyz/api/app/version?platform=android'`（若返回 404 说明后端未上线，报告里如实写"接口未上线，壳侧按契约实现并已静态验收"，不要伪造成功）。

## 交付报告
- 改了哪些文件（含新增 Java 类）、构建退出码、上面三条 aapt2/curl 的原始输出关键行。
