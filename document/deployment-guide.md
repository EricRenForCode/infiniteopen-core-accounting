# 生产部署与首次验收

[返回 README](../README.md) · [升级已有账套](upgrade-guide.md) · [备份与恢复](backup-restore.md)

本文适用于新服务器。若已有账套，先确认原目录、Compose 项目名和数据卷，再按升级指南操作。本文命令均在仓库根目录执行。

## 1. 确定安装位置与访问方式

准备 Git、Bash、启用 BuildKit 的 Docker Engine 和支持 `docker compose up --wait` 的 Compose 插件。首次构建需下载镜像和依赖。宿主机无需安装 Python、Node 或 PostgreSQL。

应用版本由仓库根目录的 [VERSION](../VERSION) 统一提供。自定义构建脚本也要以仓库根目录为上下文，例如 `docker build -f backend/Dockerfile .`。保留 `backend/Dockerfile.dockerignore` 以排除本地配置、附件和备份。升级版本时一起重建前端、API 与后台任务镜像。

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
| Celery | 无 | worker 和内嵌的 Beat 调度器，处理发票识别和已确认的制单任务 |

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

### 启用发票批量制单

**先核对数据外发范围。** 批量流程先用 `pypdf` 和内嵌二维码在本地读取支持的单页电子发票。若既有部署已配置阿里云 OCR，打开批次功能后，图片和无法本地提取的合规票据可能整份发往该服务。仅限本地处理时，确认 API 与 worker 的 `ALIYUN_OCR_ACCESS_KEY_ID`、`ALIYUN_OCR_ACCESS_KEY_SECRET` 均为空，保留批量模型建议关闭。清空密钥也会停用单票的云端 OCR。若使用外部 OCR 或模型，先取得相应授权，确认服务商、数据范围、费用及保留策略。

生产配置写在根目录 `.env`，本机开发写在 `backend/.env`。安装脚本生成的配置可能没有以下三行，缺省时三项都关闭。按需添加，每个键只保留一行。

```dotenv
INVOICE_BATCH_ENABLED=false
INVOICE_BATCH_WRITE_ENABLED=false
INVOICE_BATCH_LLM_ENABLED=false
```

| 开关 | 设为 `true` 后 |
| --- | --- |
| `INVOICE_BATCH_ENABLED` | 开放批次处理。会保存原件、识别数据、任务、人工校对与确认预览，可维护企业规则 |
| `INVOICE_BATCH_WRITE_ENABLED` | 在启用批次处理的基础上，允许用户明确确认后创建草稿。不会自动审核或记账 |
| `INVOICE_BATCH_LLM_ENABLED` | 允许批量科目建议调用已配置的 DeepSeek，可能发送项目文本、候选科目编号和名称。需有效的 `DEEPSEEK_API_KEY`，不控制单票 OCR 或其他 AI 功能 |

建议先在隔离账套只开启第一项。用管理员核实本位币、公司名称和企业税号。使用有 `voucher:create` 权限的正式账号打开「发票批量制单」。创建或停用企业规则还需 `account:manage`。按[使用步骤](invoice-batches.md)检查模板、辅助核算和异常，再启用写入。正式账号登录使用真实 API，浏览器体验版只处理内置模拟票据。

首次部署或升级按对应指南重建整套应用。若只修改本版本开关，在确认项目名和原有覆盖文件后，等待在途任务完成，重建本项目的 API 和 worker 容器。以下示例假定使用默认生产文件，数据库和 Redis 已健康。

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate --wait backend celery-worker
```

仅重启进程或运行 `docker compose start` 不会更新容器环境。Nginx 已为逐文件上传路径单独设置 21 MiB 请求体上限和突发额度，后端默认仍限制单个文件 20 MiB。若还有宿主机代理，同步检查该路径的大小限制、超时和限流，允许一次多选后的逐文件请求。不要统一放宽其他接口。

### 检查后台任务

生产 Compose 的 `celery-worker` 自带 `--beat`，每 5 秒安排检查待执行和超时任务。上传卷在 API 挂载为 `/app/uploads`，在 worker 只读挂载为 `/app/uploads:ro`。自定义部署需让两个进程使用相同数据库、Redis、开关及原件目录。若手工运行 worker，使用 [README 的开发命令](../README.md#2-初始化后端和数据库)，不要遗漏 Beat。

```bash
docker compose -f docker-compose.prod.yml exec -T celery-worker celery -A app.tasks:celery_app inspect registered
docker compose -f docker-compose.prod.yml exec -T celery-worker sh -c 'test -r /app/uploads && test ! -w /app/uploads'
docker compose -f docker-compose.prod.yml logs --tail 100 celery-worker
```

任务列表应有 `invoices.dispatch`、`invoices.execute`。注册成功只能说明 worker 识别这两个任务。再用独立账套上传经授权的测试票据，等文件收齐并进入后台处理后关闭页面，重新打开「我的批次」核实进度已推进。用有权限的账号检查 `GET /api/v1/invoice-batches/capabilities`，其中 `ocr_configured` 只表示 API 已配置云端密钥，不验证服务可达性、额度或本地版式覆盖。

若进度停滞，先查 API 与 worker 配置是否一致、是否有调度器、Redis 是否健康、原件卷是否正确。PostgreSQL 的 `batch_jobs` 保存任务状态，Redis 只负责投递。恢复服务后等待补投及超时租约到期，再对识别失败的票据点「重试失败项」。请勿清空数据库任务表、重放旧确认或直接修改凭证状态。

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

1. 核对 `db`、`redis`、`backend`、`celery-worker`、`nginx` 均为健康状态。`current` 应与 `heads` 一致，本次版本为 `017`。从旧版本升级后，所有用户均需重新登录。
2. 用用户实际打开的地址访问 `/api/v1/health`，检查响应中的 `status`、`db`、`redis` 三项均为 `ok`。仅凭 HTTP 200 无法判断 Redis 是否正常。核对首页、登录和访问限制。
3. 用 `admin` 和本次生成的初始密码登录，在用户管理中修改密码并重新登录。新建不同的制单人和审核人，配置相应角色。首次安装不会自动创建业务期间或期初余额。
4. **在隔离测试账套中**建立期间、核对科目和期初借贷平衡。上传一张测试票据，制单人送审，另一人审核，再记账。确认试算平衡、总账和报表一致，下载附件核对原件。验证未记账凭证阻止结账，处理完后再验证结账和结转。
5. 启用批量制单时，用有权限处理的文件演练一次 50 张上传、查重、人工核对、暂缓和部分确认。核对确认前没有新增凭证、确认后每个选中项仅有一张草稿、重复点击不重复制单。既要核对异常项，也要抽查可直接制单的票据。识别结果不能作为发票验真或正确率保证。
6. 按[恢复演练](backup-restore.md)在空项目还原一次，确认票据、账目、权限和只读连接可用。正式账套不录入演练数据。

## 4. 日常操作

```bash
docker compose -f docker-compose.prod.yml logs --tail 100 backend celery-worker nginx
docker compose -f docker-compose.prod.yml stop
docker compose -f docker-compose.prod.yml start
```

修改配置后用 `./scripts/install.sh` 重建，单纯 `start` 不会重新加载环境文件。升级前先读[升级指南](upgrade-guide.md)。不要执行 `down -v`，它会删除项目的数据卷。
