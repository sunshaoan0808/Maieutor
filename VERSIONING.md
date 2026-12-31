# 版本号管理

## 结论先行

- **单一事实源**：`backend/app/__init__.py` 的 `__version__`。
- **改版本只跑一条命令**：`python3 scripts/version_bump.py bump <patch|minor|major|X.Y.Z>`。
- **禁止手改**：`backend/app/config.py`、`.env.example`、`frontend/package*.json`、
  `desktop/package*.json`、`release-manifest/latest.json` 的版本字段全部由脚本同步。
- **CI 守门**：`backend/tests/test_version_management.py` 断言 10 个位置一致、
  清单/发布说明与版本对齐；`scripts/release_preflight.py` 主线校验。

## 语义化版本口径

| 位置 | 何时递增 | 例子 |
|---|---|---|
| `patch` | 修 bug、补测试、文档、内部重构 | `2.2.0 → 2.2.1` |
| `minor` | 新功能、新模块（后端 API、前端页面、迁移） | `2.2.1 → 2.3.0` |
| `major` | 破坏性变更：数据模型大改、接口不兼容、存储层替换 | `2.3.0 → 3.0.0` |

**我们自己的版本线独立于上游**。上游 `wlohf/Maieutor` 的 `v2.3.0` 我们只摘了模块、
没硬合，所以不复用它的号段；我们按自己的发布节奏递增。上游版本记在
`docs/competitive-baseline/` 里做参考，不作为我们的版本号。

## 日常流程

```bash
# 1) 看现状（任何位置不一致会返回非 0）
python3 scripts/version_bump.py show

# 2) 递增 + 写清单 + 写发布说明 + 写 CHANGELOG（会先打印改动位置）
python3 scripts/version_bump.py bump minor --notes "- 新增 AI 静默自动归类\n- 阅读四件套"

# 3) 脚本自动跑 release_preflight 校验；也可单独跑
python3 scripts/version_bump.py check
```

`bump` 会同步这些位置：

1. `backend/app/__init__.py::__version__`
2. `backend/app/config.py::APP_VERSION`
3. `.env.example::APP_VERSION`
4. `frontend/package.json` + `frontend/package-lock.json`（根与 `packages[""]`）
5. `desktop/package.json` + `desktop/package-lock.json`（存在时）
6. `release-manifest/latest.json`（`latest_version` / `release_page` / `downloads` / `published_at`，仓库默认 `sunshaoan0808/Maieutor`）
7. `release-notes-v<版本>.md`（不存在则按模板生成）
8. `CHANGELOG.md`（顶部插入条目）

## 发版闭环

1. `bump` → 2. `git commit` → 3. `git tag vX.Y.Z` → 4. `git push`（含 tag）
5. GitHub Releases 上传安装包（`Maieutor-Setup-X.Y.Z.exe`），与 `downloads.windows` 对齐
6. 生产容器更新：`APP_VERSION` 默认随镜像内 `config.py` 一起走，改完版本要重建/重启后端容器
7. 客户端更新检查读自家清单：`https://raw.githubusercontent.com/sunshaoan0808/Maieutor/main/release-manifest/latest.json`

## 常见坑

- 只改 `config.py` 不改 `__init__.py` → `test_version_management` 红。
- 手动改 `package-lock.json` 漏掉 `packages[""].version` → `release_preflight` 报
  `frontend_lock_root` 不一致。
- 清单里 `release_page` / `downloads` 还指 `wlohf/Maieutor` → 客户端会把上游
  版本当成自己的新版本，天天弹「已发布」。
- 发布说明必须同时出现 `vX.Y.Z` 与 `Maieutor-Setup-X.Y.Z.exe`，否则 `--release` 校验失败。
