# 派单 S2（P1）：部署后 smoke 脚本 `scripts/deploy_smoke.sh`

仓库：`/root/Maieutor`。只做本单，不要 `git` / `docker compose` 部署动作 / `.env` 读取明文输出 / 版本号 / 文档（`docs/`、`issues.md`、`CHANGELOG.md` 禁改）。

## 背景

现在每次上线靠人工：`curl /health`、`docker ps` 看 healthy、`docker exec grep` 新 bundle 文案、现签 JWT 打接口。要把这套固定成一个可重复执行的宿主侧脚本，今后「部署完跑一条命令取证」。

生产入口 `https://maieutor.310808.xyz`（反代 → `127.0.0.1:3001` 前端容器 → backend `maieutor-backend-1`）。前端业务代码在懒加载 chunk（`/usr/share/nginx/html/assets/TodayPage-*.js` 等），入口是 `index-*.js`；**只 grep `index-*.js` 会误判**。

## 交付

新建 `scripts/deploy_smoke.sh`（bash，`chmod +x`，`set -u`，逐项检查、失败累计、最后给总结，任一失败 exit 1）。支持：
- 环境变量或参数覆盖：`BASE_URL`（默认 `https://maieutor.310808.xyz`）、`FRONTEND_CONTAINER`（默认 `maieutor-frontend-1`）、`BACKEND_CONTAINER`（默认 `maieutor-backend-1`）、`--skip-docker` 跳过 docker 检查（用于无 docker 机器/CI 只验公网）。
- 检查项（每项打印 `PASS/FAIL <name>: <证据>`，不要输出任何 token/密钥）：
  1. `GET $BASE_URL/health` → HTTP 200 且 body 含 `"status":"ok"`；
  2. `GET $BASE_URL/api/today/highlights`（不带凭证）→ HTTP 401（证明新路由已挂上，反代没把它吞成 502/404）；
  3. 首页 `GET $BASE_URL/` → 200；
  4. （非 skip-docker）`docker ps` 里 `$BACKEND_CONTAINER` 与 `$FRONTEND_CONTAINER` 都是 `healthy`；
  5. （非 skip-docker）前端容器 `/usr/share/nginx/html/assets` 下有 `TodayPage-*.js` 且其中含「今日回顾」；
  6. （非 skip-docker）前端容器 `/app/app/routers/today.py`（后端容器内）能 grep 到 `list_recent_highlights`。
- 脚本自身要能在 `bash -n` 通过；不要依赖 `jq`（未装则退化用 grep 匹配关键字）。

## 允许修改的文件

- `scripts/deploy_smoke.sh`（新建，唯一文件）

## 验证（必须真跑，贴输出）

```bash
cd /root/Maieutor && bash -n scripts/deploy_smoke.sh && ./scripts/deploy_smoke.sh
```

你的 opencode 环境可能没有 docker 权限时：`./scripts/deploy_smoke.sh` 若 docker 命令失败，报告里如实写明，改用 `./scripts/deploy_smoke.sh --skip-docker` 的结果 + 自己 `docker ps` 是否可用的输出。

## 报告格式

1. 文件与权限（`ls -l scripts/deploy_smoke.sh`）；
2. `bash -n` 结果；
3. 真跑输出全文（不超过 30 行）；
4. 未解决问题（没有写「无」）。不许自己 commit / push / 部署。
