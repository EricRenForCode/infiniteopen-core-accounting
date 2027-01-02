# Core Accounting

**开源免费的企业财务软件，支持 AI 财务问答与自主部署。**

Core Accounting 面向中小企业，连接票据、记账凭证、账表查询与财务报表。用户可以自行部署，也可以由无限开源科技协助完成企业交付。

[查看源码](https://github.com/EricRenForCode/infiniteopen-core-accounting) · [后端文档](backend/README.md) · [前端文档](frontend/README.md) · [MIT 许可证](LICENSE)

**[财务人员使用指南](document/user-guide.md)**

点顶栏「帮助 → 查看网页版」，在新标签页搜索操作步骤、放大截图或单独打印月末核对单。体验版仅支持在线阅读。使用正式账号登录后，还可点「帮助 → 下载 PDF」保存完整指南。也可直接查阅[银行对账](document/user-guide.md#10-登记收付并做银行对账)、[AI 问账](document/user-guide.md#13-用中文问账并验证结果)和[月末核对单](document/user-guide.md#17-月末核对单与常见问题)。

## 生产环境：一条命令

已经装好 Docker 与 Docker Compose v2 时，克隆后执行：

```bash
git clone https://github.com/EricRenForCode/infiniteopen-core-accounting.git
cd infiniteopen-core-accounting
./scripts/install.sh
```

新装时脚本生成根目录 `.env`，启动 Nginx、API、PostgreSQL、Redis 和 Celery，打印访问地址与初始管理员密码。默认发布 HTTP `80` 和 API `8000`。对外开放前请先按[生产部署指南](document/deployment-guide.md)限制直连端口并配置 HTTPS。

**已有账套请先看[升级与回滚](document/upgrade-guide.md)和[备份与恢复](document/backup-restore.md)。** 本机开发使用[独立的开发项目](#本地开发启动)，不要复用生产项目名。

## 产品演示

约 **42 秒中文解说**，快速了解仪表盘、凭证管理、原始票据、财务报表和 AI 财务问答界面。

[![Core Accounting 产品界面动图预览：仪表盘、凭证、票据、报表与 AI 财务问答](docs/media/product-demo.gif)](https://github.com/EricRenForCode/infiniteopen-core-accounting/releases/download/product-demo-2026-10-13/core-accounting-promo-narrated.mp4)

[获取完整演示视频（MP4，1080p，含中文解说）](https://github.com/EricRenForCode/infiniteopen-core-accounting/releases/download/product-demo-2026-10-13/core-accounting-promo-narrated.mp4) · [视频附件页](https://github.com/EricRenForCode/infiniteopen-core-accounting/releases/tag/product-demo-2026-10-13)

上方为加速、无声的动图预览。视频基于真实产品界面，使用虚构演示数据；AI 问答片段采用预设示例响应。

## 产品与服务

- **软件免费**：采用 MIT 许可证，允许使用、修改与商业使用，需保留版权及许可声明。没有 Core Accounting 软件订阅费。
- **AI 财务问答**：用自然语言查询财务数据库，支持查询结果、SQL 展示和对话上下文；也提供凭证分录建议、报表解读与期末检查相关功能。
- **自行部署**：在自己的环境运行应用，管理数据、版本和备份。
- **企业交付**：按约定的设备评估、部署配置、模型接入、培训和验收范围，一次性收取交付费用。交付后软件使用继续免费。

服务器运行、所选外部模型或识别服务，以及另行委托的迁移、维护和定制项目，按实际选择或合同约定承担费用。

企业交付咨询：**contact@infiniteopen.cn**。公司官网：[无限开源科技](https://infiniteopen.cn)。

## 功能概览

| 模块 | 内容 |
| --- | --- |
| 凭证与原始票据 | 凭证录入、送审、退回修改、审核、记账、冲销与导入导出，支持原始票据上传、识别校对和生成草稿 |
| [发票批量制单](document/invoice-batches.md) | 每批最多 50 张，后台识别、查重和匹配科目，集中核对异常，确认后逐票生成草稿。默认关闭 |
| 账表查询 | 科目余额、总账、明细账、序时账与试算平衡 |
| 财务报表 | 资产负债表、利润表、现金流量表与报表模板 |
| 期间与核算 | 期初余额、期末结转、结账、辅助核算和固定资产 |
| 出纳与对账 | 现金与银行日记账、工行及通用收支表导入（CSV、XLSX）、自动匹配、手动匹配与解除、操作记录 |
| AI 助手 | 自然语言查询、凭证分录建议、报表解读与期末检查 |
| 系统管理 | 用户与角色、会计科目、期间、参数及审计日志 |

本项目由 AI Agent 辅助开发。仓库包含实现与测试，但不代表已经针对所有企业场景完成生产验收。采用前请用测试账套验证自己的科目、核算与报表流程；AI 建议需由使用者核对。

### 发票批量制单

从「原始凭证」或「AI 工作台」进入。选择开放期间，上传 JPG、PNG 或单页 PDF，每个文件放一张发票。在「需核对」处理异常，核实汇总和分录后确认生成草稿。后续提交、审核和记账沿用原流程。体验版只能使用内置模拟票据。

先按[部署指南](document/deployment-guide.md#启用发票批量制单)检查外部服务和上传卷。三个开关默认均为 `false`。只打开 `INVOICE_BATCH_ENABLED` 可以上传、分析和预览，原件及任务会保存。验证后再打开 `INVOICE_BATCH_WRITE_ENABLED` 允许批量创建草稿。`INVOICE_BATCH_LLM_ENABLED` 单独控制外部模型的科目建议。操作细节见[企业规则、复核与重试](document/invoice-batches.md)。

### 从凭证查历史往来

正式账套中，打开「凭证列表」中的凭证，点击分录的科目看三栏明细账，点击部门看该部门的辅助账，点击单位看该单位跨部门、跨科目的往来。账簿和往来账龄分别按查账和报表权限显示，无需档案管理权限。

从凭证进入辅助账，默认查截至凭证所属月的近 12 个月。可选单月、全部历史或自定义起止月份，也可按科目核对。明细只列已记账分录，区间前的发生额计入期初，账龄按截止月末的未清金额计算。点凭证号可核对原单，返回时保留查询条件，查账不会切换工作期间。

### 凭证送审与升级

**审核和记账需要同步升级客户端。** 从凭证详情或列表保存用户实际核对过的 `review_version`，调用 `POST /api/v1/vouchers/{id}/audit` 或 `POST /api/v1/vouchers/{id}/post` 时携带请求头 `If-Match: "<review_version>"`，保留双引号。每张凭证、每个状态分别核对，记账使用已审核版本。缺少版本返回 428，预览与现有版本不符返回 412。遇到这两种情况，重新显示凭证供用户复核，禁止自动换取新版本重试。

制单人可调用 `GET /api/v1/auxiliaries/{aux_type}/options` 分页读取启用档案的 ID、编码和名称，每页最多 100 条。读取完整档案仍需相应管理权限。

期初保存会替换整张表。将 `GET /api/v1/periods/{id}/opening-balances` 返回的 `opening_version` 原样放入 PUT 请求体。已有期初明细时缺少版本返回 428，版本不符返回 412。请保留本地修改记录，重新读取并人工核对，切勿自动重试。清空已有科目的全部明细还需显式传入 `confirm_clear_details: true`。从未分拆的旧账仍兼容原有请求。

原制单人可在详情删除未记账的草稿和退回稿。新建全额冲销草稿需要同时具备 `voucher:reverse` 和 `voucher:create`。冲销限原开放期间，日期不得早于原单。正式页面对删除和冲销也发送用户核对过的 `If-Match`。

制单人可从首页的「草稿凭证」或「已退回」打开原单，修改后提交审核。另一名有审核权限的用户从「待审核」进入，核对后通过或填写驳回意见。原单保留每次退回的原因、审核人和时间。草稿、待审核、已退回及已审核但尚未记账的凭证都会阻止结账。

生产 Docker 由 API 容器自动迁移。本机开发在 `backend/` 执行 `uv run alembic upgrade head`。迁移 `010` 新增银行对账匹配和解除历史，有记录后禁止直接降回 `009`。迁移 `011`–`013` 新增发票批次、企业规则、票据查重索引和确认回执。迁移 `014` 保存按辅助档案、原始业务日期和数量分拆的期初明细。已有明细时禁止直接降级。迁移 `015` 保存新导入流水随附的银行对账单余额，补导与其冲突时整批拒绝。历史流水仍需核对银行原件。

迁移 `016` 使全部旧会话失效。升级后每次请求按数据库中的当前权限授权。角色变更、重设密码或停用会使该用户所有设备上的旧令牌立即失效。客户端收到 `401 SESSION_REVOKED` 后应清除登录信息和缓存，提示重新登录，禁止自动重放业务操作。修改自己账户后收到 `X-Session-Revoked: true` 时也要重新登录。

迁移 `017` 保存凭证签名、核算单位、币种、审核时的科目名称及数量单位。旧凭证按升级时可查的值回填。升级前请阅读[升级说明](document/upgrade-guide.md)。

使用 API 的客户端在创建或修改凭证时可传 `submit_for_review: true` 一并送审，省略时保存为草稿。已有草稿或退回稿由制单人调用 `POST /api/v1/vouchers/{id}/submit` 进入 `submitted`。审核人仅可对待审核凭证调用 `/audit` 或 `/reject`，驳回需提交 `{"reason":"请补齐票据"}`。通过 `original_document_id` 关联原票时同时传入核对过的 `issue_date`，无票据日期请传 `null`。改期需在用户确认后传 `confirm_date_change: true`。存在待审、退回或历史退回记录时，迁移会阻止降级到 `007`，以保留审核数据。

## 本地部署与数据边界

**应用自行部署，不等于 AI 已经完全在本地运行。**

当前代码默认通过 `ChatDeepSeek` 接入 DeepSeek API，票据识别提供可选的阿里云 OCR 配置。发票批量制单先用 `pypdf` 和内嵌二维码在本地核对支持的电子发票版式。图片和无法本地读取的合规票据可能整份发送到已配置的阿里云 OCR。单票识别也使用这组密钥。启用批量模型建议后，项目文本和候选科目可能发送到 DeepSeek。使用其他 AI 功能时，问题或报表也可能发送到所选服务。启用前应取得相应授权。识别与查重不能代替发票验真。财务问答通过独立只读数据库连接执行查询，并设置只读事务及超时。

完整本地方案需要同时落实：本地财务应用与数据库、本地模型服务、模型客户端接入调整，以及本地票据处理。当前仓库未提供已经验证的完整离线模型安装包或通用本地模型端点配置；这部分需根据环境适配并验收。无限开源科技可协助评估交付方案。

## 本地开发启动

以下路线在本机启动前端和后端，只用 Docker 提供数据库和 Redis。生产环境请用 [生产部署](#生产部署)，不要把开发 Compose 当成线上安装。

### 应用版本

发布时只改仓库根目录的 [VERSION](VERSION)，写入三段数字（主版本.次版本.补丁版本），不加 `v`。前端标题、页眉和页脚自动加 `v`，省略为零的补丁号。健康检查、OpenAPI 和 Python 包保留完整版本。旧配置中的 `APP_VERSION` 不再生效。`/api/v1` 是接口路径，独立于应用版本。

修改后重启开发服务并重新构建发布产物。前端、API 和后台任务的 Docker 构建上下文都是仓库根目录，单独打包源码时也要保留根目录的 `VERSION`。

### 1. 准备工具并获取代码

需要 Git、Docker 与 Docker Compose、Python 3.11+、[uv](https://docs.astral.sh/uv/)、Node.js 22.13+（或满足项目依赖要求的更新版本）与 pnpm 10。前端使用 pnpm 锁文件。

```bash
git clone https://github.com/EricRenForCode/infiniteopen-core-accounting.git
cd infiniteopen-core-accounting
test -f backend/.env || cp backend/.env.example backend/.env
docker compose -p core-accounting-dev up -d --wait db redis
```

开发 Compose 默认项目名为 `core-accounting-dev`。命令显式指定 `-p`，避免继承生产的 `COMPOSE_PROJECT_NAME`。若此前用目录名运行过开发库，先用 `docker compose ls -a` 和 `docker volume ls` 核实数据卷，确认独立后再沿用旧项目名。切换项目名会选择另一组卷。

开发 PostgreSQL 和 Redis 仅监听本机 `5433` 和 `6380`。在 `backend/.env` 中核对连接并替换密码占位符。

```dotenv
DATABASE_URL=postgresql+asyncpg://accounting:accounting@127.0.0.1:5433/core_accounting
AI_READONLY_DATABASE_URL=postgresql+asyncpg://accounting_ro:YOUR_READONLY_PASSWORD@127.0.0.1:5433/core_accounting
REDIS_URL=redis://127.0.0.1:6380/0
CORS_ORIGINS=["http://localhost:5173"]
ENVIRONMENT=development
```

同时替换 `JWT_SECRET`，可用 `openssl rand -hex 32` 生成。以上 `accounting` 数据库密码只对应仓库的本地开发环境，不用于正式部署。按需填写 DeepSeek 和 OCR 配置；未配置有效服务时，不应期待对应 AI / 云端识别功能可用。

### 2. 初始化后端和数据库

```bash
cd backend
uv sync --extra dev
uv run alembic upgrade head
uv run python seed.py
```

`seed.py` 初始化角色、管理员与基础会计科目。新建的测试管理员为 `admin / admin123`；正式使用前必须修改默认密码。脚本不会重置已有管理员的密码。

启用财务问答前，还需创建 `.env` 对应的只读数据库账户。在仓库根目录运行：

```bash
docker compose -p core-accounting-dev exec db psql -U accounting -d core_accounting
```

在数据库控制台中执行以下示例，将密码占位符替换为你选择的实际密码，并与 `.env` 保持一致：

```sql
CREATE ROLE accounting_ro LOGIN PASSWORD 'YOUR_READONLY_PASSWORD';
GRANT CONNECT ON DATABASE core_accounting TO accounting_ro;
GRANT USAGE ON SCHEMA public TO accounting_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO accounting_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE accounting IN SCHEMA public
  GRANT SELECT ON TABLES TO accounting_ro;
```

这段 SQL 用于首次创建账户；已有该角色时，核对其密码与权限即可。完成后退出数据库控制台。在 `backend/` 启动 API：

```bash
uv run uvicorn app.main:app --reload --port 8000
```

API 文档：[http://localhost:8000/docs](http://localhost:8000/docs)。健康检查：[http://localhost:8000/api/v1/health](http://localhost:8000/api/v1/health)。使用发票批量制单时，确保 `backend/.env` 中的开关、数据库、Redis 和上传目录适用于 API 与后台任务。在 `backend/` 的另一个终端运行带有调度器的 worker。

```bash
schedule_dir=$(mktemp -d)
uv run celery -A app.tasks:celery_app worker --beat --schedule="$schedule_dir/ca-beat" --loglevel=info --concurrency=2
```

### 3. 启动前端

在新的终端进入仓库的 `frontend/`：

```bash
pnpm install --frozen-lockfile
pnpm dev
```

访问 [http://localhost:5173](http://localhost:5173)。Vite 将 `/api` 转发至 `http://127.0.0.1:8000`。浏览器打开 [/api/v1/health](http://localhost:5173/api/v1/health)，确认 `db` 和 `redis` 都是 `ok`。若本机生产栈占用 `8000`，请为开发后端改用 `--port 8002`，前端相应执行 `DEV_API_TARGET=http://127.0.0.1:8002 pnpm dev`。开发模式会尝试测试账户登录，只应连接开发库。

等后台任务完成后，停止本机的前端、API 和 worker，再在仓库根目录运行 `docker compose -p core-accounting-dev stop`。开发流程只启动 `db` 和 `redis` 两个容器，前后端按上述步骤在宿主机运行。

## 浏览器在线体验

体验模式默认关闭。仅需前端即可试用虚构账套，在仓库根目录运行以下命令。

```bash
cd frontend
pnpm install --frozen-lockfile
VITE_DEMO_MODE=true pnpm dev
```

打开 [本地体验入口](http://localhost:5173/login)，点击「立即体验」。演示账号与密码圆点只用于展示，无需注册。试着在仪表盘打开 6 月的办公用品采购草稿，以演示会计提交审核。随后在右上角切换到演示财务主管，审核通过并记账，再查看总账和利润表。切换角色前请先保存当前表单。

演示操作使用当前标签页的 `sessionStorage`，刷新仍可继续。点击「恢复初始数据」可重新开始。退出体验或闲置 30 分钟后清空。请勿录入真实资料。票据仅提供内置样例，AI 使用本地示例，报表导出和敏感管理功能不开放。财务计算用于演示，真实账务请在正式环境中核对。

演示模式下业务请求在浏览器中处理，未支持的功能直接拒绝。只有进入「正式账号登录」才使用真实 API，该入口需要后端。体验站的构建开关和验证流程见[部署说明](document/deployment-guide.md#可选的在线体验入口)。

## 生产部署

| 操作 | 关键步骤 |
| --- | --- |
| [全新安装与上线验收](document/deployment-guide.md) | 运行 `./scripts/install.sh`，核对端口、密码、健康状态和制单审核流程 |
| [已有账套升级与回滚](document/upgrade-guide.md) | 记录版本和项目名，停写、备份、升级，再核对迁移和数据 |
| [完整备份与灾难恢复](document/backup-restore.md) | 停写后运行 `./backups/backup.sh --full`，在独立空项目恢复数据库、附件和配置 |

`./backups/backup.sh` 不带参数时仍只备份数据库。`docker compose down -v` 会删除对应项目的数据卷。请将完整快照加密保存在其他设备，并定期演练恢复。

## 开发检查

在 `backend/` 执行 `uv run pytest -q`，默认使用内存 SQLite。并发锁、迁移和数据库约束需要真实 PostgreSQL。首次在仓库根目录为测试创建独立数据库，再运行全套测试。

```bash
docker compose -p core-accounting-dev exec -T db createdb -U accounting ca_test_finance
cd backend
CA_TEST_POSTGRES_URL=postgresql+asyncpg://accounting:accounting@127.0.0.1:5433/ca_test_finance \
  uv run pytest -q
```

CI 分别使用 SQLite 与 PostgreSQL 跑全套后端测试，行锁等专项在 PostgreSQL 上执行。测试库名必须以 `ca_test_` 开头，测试用户需有建 schema 权限。不要连接实际账套。前端在 `frontend/` 执行 `pnpm test` 和 `pnpm build`。

## 仓库结构

```text
backend/                 FastAPI、财务业务、AI、迁移与测试
frontend/                React 财务应用
document/                设计、工程说明与功能规划
backups/                 数据库及完整快照备份与恢复脚本
scripts/install.sh       生产环境一条命令安装
deploy/nginx/Dockerfile  生产前端构建与 Nginx 镜像
.github/workflows/       CI 配置
.env.example             生产环境变量模板（不含真实密钥）
docker-compose.yml       本地开发基础服务
docker-compose.prod.yml  生产部署
nginx.conf               生产反向代理与前端静态文件
LICENSE                  MIT 许可证
```

## 参与和反馈

欢迎通过 [Issues](https://github.com/EricRenForCode/infiniteopen-core-accounting/issues) 反馈问题或提交 Pull Request。报告问题时请提供复现步骤、版本、预期与实际行为；使用脱敏示例，不上传实际企业账目、密钥或个人信息。

## 许可证

Core Accounting 源码采用 [MIT 许可证](LICENSE)。项目依赖与第三方素材保留各自的许可证，MIT 授权不替代它们的授权条款。
