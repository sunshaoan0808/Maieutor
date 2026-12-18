# 启问 Maieutor v2.14.1 发布说明

- 版本：`2.14.1`
- 安装包：`Maieutor-Setup-2.14.1.exe`（Windows）；Android 附 `maieutor-thin.apk`
- 发布时间：2026-12-16

## 更新内容

### MCP 频率限流
- 公网 MCP 端点新增按用户滑动窗口限流：`MCP_RATE_LIMIT_PER_MINUTE` 默认 `120` 次/分钟，超限返回 `429` + `Retry-After: 60`。
- 单测覆盖窗口内放行、超限拒绝与窗口滑出恢复；`docker-compose.yml` / `.env.example` 同步透传该配置。

### 回归修复
- 修复 MCP OAuth 工具集/scope 硬编码与 `release-manifest` 版本守卫测试。
- 修复后全量后端回归：`3395 passed / 186 skipped / 0 failed / 361 subtests passed`（EXIT=0）。

### Android 瘦壳
- 新 APK `versionName=2.14.1`、`versionCode=214142`，修复设备旧壳 `211040` 导致「已安装更高版本」无法覆盖安装的问题。
