# 启问 · Maieutor 品牌更名与兼容性

自 2026-10-11 起对外品牌统一为 **启问 / Maieutor**（原名 Mnemox），口号「不替你学，教你会学」。

## 已更新

- React 登录页、导航、通知、设置、OAuth 授权与 ChatGPT MCP 对外描述。
- FastAPI 版本与 OpenAPI 展示名称、学习教练提示词和示例数据。
- README、产品说明、示例配置、Electron 桌面应用显示名称、安装包文件名与更新仓库 URL。
- 源代码协议继续为 AGPL-3.0-only。

## 保留旧标识（不可盲目替换）

这些名称可能已写入用户文件、SQLite/PostgreSQL、浏览器缓存、桌面本地目录或第三方 OAuth 授权，因此改名不应改变它们的含义：

- 环境变量：`MNEMOX_DATA_DIR`、`MNEMOX_REVISION` 等；原有部署配置继续可读。
- 数据库表 `mnemox_lightweight_migrations`、Chroma `mnemox_knowledge`、Graphiti/Neo4j 索引、对象和复用 ID。
- 前端 localStorage/IndexedDB、草稿前缀 `mnemox_*`、内部 CSS class/组件样式 ID。
- API 请求头 `X-Mnemox-User-Id`、内部 operation token header；OAuth scopes `mnemox.read`/`mnemox.sync` 和绑定 Cookie。
- Docker Compose 的既有项目名、服务/卷 `mnemox_*`；**线上原项目部署必须继续使用 `-p mnemox`** 直到进行明确迁移。
- Windows 桌面应用 `app.mnemox.desktop`、已存在用户的数据目录以及随包的 `mnemox-backend.exe`；新版本显示名称改为 Maieutor，代码会优先复用存在的旧用户数据路径。
- 原域名 `mnemox.wlohf.com` 和历史 GitHub URL，实际迁移/重定向需要单独部署，改仓库文本不会自动生效。

历史 `docs/updates/`、`docs/superpowers/`、`docs/evaluation/` 保存当时的决策与证据，不追溯重写；其中的旧名称指向同一个项目。

**本次只修改 `wlohf/Maieutor` 仓库源码，不启动 Docker，不操作线上数据库、域名或 OAuth 连接。**
