# 启问 Maieutor v2.14.0 发布说明

- 版本：`2.14.0`
- 安装包：`Maieutor-Setup-2.14.0.exe`
- 发布时间：2026-12-16T17:56:25+08:00

## 更新内容

### Obsidian
- 支持启问 → Obsidian Vault 维基导出，实测写入 `Maieutor/Maieutor-Wiki` 3 个文件。
- 新增只读定时同步根 `OBSIDIAN_SCHEDULE_ROOT=/app/data/obsidian-auto/Maieutor/Inbox`，按账号子目录自动导入；`vault_ref` 相对账号挂载目录解析（用 `.`），实测 `Inbox/4` 探针自动入库。
- 能力声明升级为 `vault_sync / file_import / vault_schedules` 全开。

### MCP 教材域工具
- 新增 5 个按 `user_id` 隔离的 MCP 工具：`list_materials`、`search_materials`、`get_material_excerpts`、`create_excerpt`、`get_reading_state`。
- 写操作 `create_excerpt` 要求 `mnemox.write` scope，其余读工具要求 `mnemox.read`；越权资料统一返回 `material not found`。
- 同步更新 OAuth scope 声明与工具集测试。

### 配图与桌面/移动端
- 配图清洗先全量备份后执行，放行 189 张（含既有 161 张）；经 400 张抽样确认剩余多数为暗底/真彩色保护图，不放开安全门限。
- 配图只读审计按新口径拆分 `cleanable_text` 与 `protected`：1826 张中可清洗 text 11、保护类 1268。
- 安卓壳 APK 版本同步至 2.14.0（versionCode 21400）。

## 校验
- 前端门禁：`tsc` / `eslint` / `npm run build` 全部通过。
- 后端全量：3391 passed，4 个失败均因测试期望与 manifest 链接；修复后定向 46 passed（20 subtests）。
