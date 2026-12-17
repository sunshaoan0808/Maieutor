# 公网部署：Caddy + Docker Compose

本文记录启问的单机公网部署方式：宿主机 Caddy 处理 HTTPS，反代到只绑定回环的前端。PostgreSQL、后端和持久化卷不发布到公网。

## 前提

- 域名 A/AAAA 记录已经指向服务器，并已开放 80/443。
- Caddy 在宿主机运行，能访问 `127.0.0.1:18181`。
- 根目录 `.env` 只保存在服务器上，至少设置强随机的 `DB_PASSWORD`、`SECRET_KEY` 和 `AI_KEY_ENCRYPTION_SECRET`；不要提交该文件。

首次安装可执行 `python3 scripts/init_local_env.py` 生成随机密钥，不覆盖现有 `.env`。设置 `PUBLIC_BASE_URL=https://example.com`（换成自己的 HTTPS 域名，末尾不带斜杠）；默认仅允许该域名，多个来源可另设 `CORS_ORIGINS` JSON 数组。完成首位管理员注册后再向公众开放。

`ACCOUNT_SUPPORT_CONTACT` 可填写公开的 HTTPS 私信地址或支持邮箱。`SLEEP_MODEL_ENABLED` 默认关闭夜间记忆整理的模型调用，备课、课后结算及笔记诊断各有独立逻辑。启用 MCP 后，连接地址默认使用本站 `/api/mcp`，也可显式指定 `MCP_PUBLIC_URL`。仅私有本地模式允许选择 `ALLOW_PRIVATE_AI_ENDPOINTS=true`。

## Caddy 站点

在 Caddyfile 增加下面站点，并把域名替换成实际公网域名：

```caddyfile
example.com {
    encode zstd gzip
    request_body {
        # 200 MB 文件加上 multipart 边界的缓冲。
        max_size 205MB
    }
    reverse_proxy 127.0.0.1:18181 {
        transport http {
            read_timeout 360s
            write_timeout 360s
        }
    }
}
```

验证并热加载 Caddy 配置。若 Caddy 以容器运行，可在它的容器内执行相同的 `caddy validate` 和 `caddy reload` 命令。Caddy 会自动申请及续期 HTTPS 证书。

## 启动和更新

### 从干净的发布副本构建

先比对实际运行的前后端镜像版本，再从已提交的目标版本创建独立发布副本，构建时将 `MNEMOX_REVISION` 设为该提交的完整 SHA。沿用生产 Compose 项目名 `mnemox`，用 `--env-file` 引用服务器已有的环境文件；备份脚本使用 `COMPOSE_PROJECT_NAME` 和 `COMPOSE_ENV_FILES`。在副本中运行 `python3 scripts/verify_deployment.py --expected-revision <完整 SHA>` 核对部署。

若发布进程的 `umask` 为 `077`，新检出的文件可能只有属主可读。Vite 复制 `frontend/public/` 时会保留权限，导致 Nginx 返回 403；恢复演练中的只读挂载也可能使 UID 10001 无法读取 `backend/app/config.py`。在权限受限的父目录下，以 `umask 022` 创建只含 Git 跟踪文件的发布副本。若已有副本，仅在副本中对 `frontend/public`、`backend/app`、`backend/alembic`、`backend/alembic.ini`、`backend/run_migrations.py` 补齐 `a+rX`，然后重建并复验。切换前以 `nginx` 用户检查镜像中静态文件可读，切换后核对公网 `/theme-init.js`、`/favicon.svg` 和实际构建资源。不要对服务器 `.env`、工作目录或数据卷递归放宽权限。

自建公网服务使用 `docker-compose.selfhost.yml`，域名未设置时配置检查会失败。`docker-compose.public.yml` 为 maieutor.com 官网保留原有演示账号和默认域名。下面自建命令均从仓库根目录执行。

```bash
MNEMOX_REVISION="$(git rev-parse HEAD)" docker compose -f docker-compose.yml -f docker-compose.selfhost.yml up -d --build
```

更新代码后重复同一命令即可。数据保存在 Docker 命名卷中；更新前应对 PostgreSQL 卷做可恢复备份。

### 仅更新宣传页等前端内容

先核对线上容器的真实版本和源码，从同一基线提交需要的前端改动，在干净发布副本构建、验收。保留旧前端镜像、静态资源和容器信息。切换只使用 `up -d --no-deps --no-build frontend`，不重启后端、不执行迁移、不变更数据库。

前后端版本不同时，显式提供保留的后端提交：

```bash
python3 scripts/verify_deployment.py \
  --expected-revision <前端完整提交SHA> \
  --expected-backend-revision <保留的后端完整提交SHA>
```

后端仍按当前发布副本逐文件核对，因此这个选项不能掩盖混入的后端代码。前端私有清单、构建资源和 Nginx 配置照常验证。保留旧版带哈希的静态资源可避免已打开页面在切换时加载旧分块失败；新增的保留资源也必须写入镜像私有清单。回退只切回旧前端镜像，后端与数据保持原状。

## PostgreSQL 备份

每次发布前和定期运维时，使用仓库提供的只创建、不清理历史文件的脚本。备份目录必须是服务器上的绝对路径，且不应位于仓库中：

```bash
./scripts/backup_postgres.sh /srv/backups/mnemox
```

脚本会生成 PostgreSQL custom-format dump 和对应 SHA-256 校验文件，不打印任何密钥。恢复是破坏性操作，必须先在独立的非生产数据库验证 dump，再经明确发布决定执行；不要在日常更新命令中自动恢复或删除备份。

每次备份会生成三个权限受限的文件：`.dump`、`.dump.sha256` 和 `.dump.metadata.json`。元数据只包含 PostgreSQL/Alembic 版本、public 表数量和四类稳定数据的聚合计数，不包含连接串、密钥或业务正文。脚本在发布文件前会先用 `pg_restore --list` 校验 custom archive 结构；校验文件使用可移动的相对文件名，因此整组文件迁移目录后仍可复验。

仓库还提供只用于**恢复演练**的验证脚本；它会在同一个 PostgreSQL 容器中创建一个名称以 `mnemox_restore_verify_` 开头的临时库，恢复该 dump、检查用户表、表数量和 Alembic 版本，然后自动删除临时库。它不会读取、修改或替换正式 `study_assistant` 数据库：

```bash
./scripts/verify_postgres_backup.sh /srv/backups/mnemox/mnemox-postgres-20260827T000000Z.dump
```

加上 `--upgrade` 后，脚本会把当前工作区的应用模型、Alembic 链和生产迁移入口挂载到一次性后端容器，只针对临时恢复库执行升级与 `alembic check`，并比较升级前后的 `users/materials/notes/learning_events` 行数。临时库无论成功或失败都会清理，源库不会升级：

```bash
./scripts/verify_postgres_backup.sh --upgrade /srv/backups/mnemox/mnemox-postgres-20260827T000000Z.dump
```

发布前通常直接运行组合入口；它依次创建新备份并完成上述恢复与升级演练：

```bash
./scripts/rehearse_postgres_release.sh /srv/backups/mnemox
```

演练通过只能证明当前 dump 可恢复、当前迁移可在副本上完成，不能替代“把新版本切换为正式服务”的发布决定。正式升级仍应先冻结写入并停止旧后端，再构建新镜像、显式运行迁移入口，最后启动服务：

```bash
MNEMOX_REVISION="$(git rev-parse HEAD)" docker compose -f docker-compose.yml -f docker-compose.selfhost.yml build backend frontend
docker compose -f docker-compose.yml -f docker-compose.selfhost.yml stop backend
./scripts/rehearse_postgres_release.sh /srv/backups/mnemox
docker compose -f docker-compose.yml -f docker-compose.selfhost.yml run --rm --no-deps backend python run_migrations.py
docker compose -f docker-compose.yml -f docker-compose.selfhost.yml up -d
```

任何一步失败都不要让旧应用连接已部分升级的库；保留失败日志和备份，按发布决定从独立恢复库切换连接并同步回退应用版本。项目不依赖自动 Alembic downgrade。

## 验收

```bash
curl -fsS https://example.com/ >/dev/null
curl -sS -o /dev/null -w '%{http_code}\n' https://example.com/api/auth/me
docker compose -f docker-compose.yml -f docker-compose.selfhost.yml ps
docker exec mnemox-backend-1 alembic check
```

第二条在未登录时应返回 `401`，说明同域前端已能把 API 请求转发到后端；最后一条应显示没有未生成的迁移。随后使用真实账号完成注册、登录、番茄钟、复习和 Coach 回放验收。

## AI 能力

站点在没有 Provider Key 时仍能注册、记录学习行为和使用规则型 Coach 闭环；AI 聊天、生成和语义 RAG 需要在设置页配置自己的 Provider Key，或由运维通过服务器 `.env` 提供。不要把 Key 写入前端构建变量或 Caddyfile。

## 主动 Coach 的默认边界

服务器会启动低频的 AgentRuntime 扫描器，但它默认不会评估任何用户。用户必须先在设置中开启“定时评估”，才会检查“复习积压”这一个场景；生成的结果只会进入 Agent 面板，仍受每日上限、冷却、稍后提醒和“太打扰”反馈控制。它不会自动开始番茄钟、改动计划、创建任务或发送网页推送。
