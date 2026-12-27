# 生产部署与首次验收

[返回 README](../README.md) · [升级已有账套](upgrade-guide.md) · [备份与恢复](backup-restore.md)

本文适用于新服务器。若已有账套，先确认原目录、Compose 项目名和数据卷，再按升级指南操作。本文命令均在仓库根目录执行。

## 1. 确定安装位置与访问方式

准备 Git、Bash、可用的 Docker Engine 和支持 `docker compose up --wait` 的 Compose 插件。首次构建需下载镜像和依赖。宿主机无需安装 Python、Node 或 PostgreSQL。

```bash
docker info
docker compose version
docker compose ls -a
git clone https://github.com/EricRenForCode/infiniteopen-core-accounting.git
cd infiniteopen-core-accounting
```

生产使用 [docker-compose.prod.yml](../docker-compose.prod.yml)。默认项目名取自目录名，若用自定义名称，先 `export COMPOSE_PROJECT_NAME=company-books`，并在后续每个运维终端使用同一个值。记录实际项目名和 `git rev-parse HEAD`。生产环境不要使用开发项目名 `core-accounting-dev`。

| 服务 | 默认宿主机端口 | 用途 |
| --- | --- | --- |
| Nginx | `80` | HTTP 页面、同源 `/api`、`/docs` 和 `/openapi.json` |
| FastAPI | `8000` | 可直接访问 API，绕过 Nginx。网页不需要直连此端口 |
| PostgreSQL 15、Redis 7 | 无 | 仅在生产 Compose 网络使用 `db:5432` 和 `redis:6379` |
| Celery | 无 | 后台任务 |

**先限制访问再启动。** 默认映射未限定宿主机地址。只向可信网络开放所需的 Web 入口，避免公开 API 直连和文档入口。安装脚本不负责申请证书或配置 TLS。

## 2. 选择一种安装路径

### 受控内网

```bash
BACKEND_PORT=127.0.0.1:8000 ./scripts/install.sh
```

脚本尝试检测内网地址。可以显式指定 `PUBLIC_URL=http://10.0.0.8`，应替换为用户实际访问的地址和端口。若没有检测到内网地址，脚本会使用 `http://core-accounting.private` 作为配置值并打印本机访问地址。直接运行 `./scripts/install.sh` 则按上表发布两个端口。

### 同机 HTTPS 反向代理

若宿主机已有 TLS 代理，先把域名和证书配置在代理上，将请求转发到 `http://127.0.0.1:8080`，保留 Host 和原始协议。两个应用端口可仅绑定回环地址。

```bash
PUBLIC_URL=https://accounting.example.com \
NGINX_PORT=127.0.0.1:8080 BACKEND_PORT=127.0.0.1:8000 \
./scripts/install.sh
```

将示例域名换成实际域名。`PUBLIC_URL` 和 `CORS_ORIGINS` 要匹配浏览器的协议、主机及端口。生产校验拒绝 `localhost` 和 `127.0.0.1` 作为公开源。修改 `PUBLIC_URL` 后重跑脚本会同步更新单一的 CORS 来源。若只调整端口，也要核对公开源。其他主机或容器中的代理无法通过自身回环地址连接本机的服务。

### 先检查配置或手工安装

```bash
./scripts/install.sh --write-env-only
# 在本机安全编辑根目录 .env，核对端口、访问地址和密码
docker compose -f docker-compose.prod.yml config --quiet
./scripts/install.sh
```

`--write-env-only` 不启动容器。新建的 `.env` 权限为 `600`，其中含初始管理员密码。另可在全新目录用 [.env.example](../.env.example) 创建配置，分别用 `openssl rand -hex 32` 生成 `DB_PASSWORD`、`DB_RO_PASSWORD`、`JWT_SECRET` 和 `INITIAL_ADMIN_PASSWORD`，替换示例域名及 CORS 来源，设置 `chmod 600 .env`，再运行安装脚本。不要提交、粘贴或公开完整配置及首次安装日志。

手工启动的等效命令为 `docker compose -f docker-compose.prod.yml up -d --build --wait`。API 容器会等待数据库、执行 Alembic 迁移、授予独立只读账户查询权限，再初始化角色、管理员和基础科目。生产主库与只读账户密码应不同。既有管理员不会被重置。生产构建不会尝试用开发账号自动登录。旧版手工安装若仍使用测试密码，请先在可信网络内完成改密。

### 可选服务

在根目录 `.env` 配置 `DEEPSEEK_API_KEY`，或同时配置 `ALIYUN_OCR_ACCESS_KEY_ID` 和 `ALIYUN_OCR_ACCESS_KEY_SECRET`，再运行 `./scripts/install.sh`。未设置云端密钥时仍可启动基础财务应用。启用前确认允许发送给服务商的内容，参见[数据边界](../README.md#本地部署与数据边界)。不要把真实密钥写入共享命令历史。

### 可选的在线体验入口

普通部署保留 `DEMO_MODE=false`。在需要开放体验的站点，将根目录 `.env` 中的 `DEMO_MODE` 设为 `true`，使用 HTTPS，先核对原项目名和 Compose 覆盖文件。开关只用于前端构建，改变后需重新构建并替换本项目的 Nginx 容器。已有覆盖文件或指定项目名时，沿用原来的全部参数。仅使用默认生产文件的站点可运行以下命令。

```bash
docker compose -f docker-compose.prod.yml up -d --build --no-deps --wait nginx
```

可将 `DEMO_MODE` 改回 `false` 后按相同方式重建以关闭体验。直接构建前端时使用 `VITE_DEMO_MODE=true pnpm run build`。切勿给前端提供数据库凭据、JWT 密钥或服务商密钥。

- 体验入口为 `/login`，从 `/` 进入同一流程。每次点击「立即体验」都会创建虚构账套。浏览器存储受限时会提示失败。刷新、关闭后恢复标签页时会重新检查会话有效期。共享电脑交给下一位访客之前，请点击「退出体验」。
- 演示服务只在浏览器内运行。正式登录入口为 `/formal/login`，登录后页面保留 `/formal` 前缀。正式 API 仍位于 `/api`，继续执行现有身份认证和权限校验。演示开关不会限制直接访问 API、文档或正式登录页，需按站点需求在网关控制访问。
- 验收时打开两个独立标签页，分别点击「立即体验」。在第一个标签页提交、审核、记账后刷新，第二个标签页仍应显示初始草稿。打开浏览器网络面板，确认演示操作没有 `/api`、模型或 OCR 服务请求。重置、退出再进入后核对初始账套。正式登录请另行在隔离测试环境验证。

## 3. 上线前检查

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec -T backend alembic current
docker compose -f docker-compose.prod.yml exec -T backend alembic heads
```

1. 核对 `db`、`redis`、`backend`、`celery-worker`、`nginx` 均为健康状态。`current` 应与 `heads` 一致，本次版本为 `009`。
2. 用用户实际打开的地址访问 `/api/v1/health`，检查响应中的 `status`、`db`、`redis` 三项均为 `ok`。仅凭 HTTP 200 无法判断 Redis 是否正常。核对首页、登录和访问限制。
3. 用 `admin` 和本次生成的初始密码登录，在用户管理中修改密码并重新登录。新建不同的制单人和审核人，配置相应角色。首次安装不会自动创建业务期间或期初余额。
4. **在隔离测试账套中**建立期间、核对科目和期初借贷平衡。上传一张测试票据，制单人送审，另一人审核，再记账。确认试算平衡、总账和报表一致，下载附件核对原件。验证未记账凭证阻止结账，处理完后再验证结账和结转。
5. 按[恢复演练](backup-restore.md)在空项目还原一次，确认票据、账目、权限和只读连接可用。正式账套不录入演练数据。

## 4. 日常操作

```bash
docker compose -f docker-compose.prod.yml logs --tail 100 backend celery-worker nginx
docker compose -f docker-compose.prod.yml stop
docker compose -f docker-compose.prod.yml start
```

修改配置后用 `./scripts/install.sh` 重建，单纯 `start` 不会重新加载环境文件。升级前先读[升级指南](upgrade-guide.md)。不要执行 `down -v`，它会删除项目的数据卷。
