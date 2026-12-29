# 备份与恢复

[生产部署](deployment-guide.md) · [升级与回滚](upgrade-guide.md)

命令在仓库根目录执行。先用 `docker compose ls -a` 确认目标项目。若原来用了 `-p`，在当前终端设置与其相同的 `COMPOSE_PROJECT_NAME`。脚本使用 [生产 Compose](../docker-compose.prod.yml) 和 [backups/backup.sh](../backups/backup.sh)，需要 Bash、gzip、tar 和 cmp，另需 sha256sum 或 shasum 其中之一。

| 模式 | 包含内容 | 默认位置 | 保留规则 |
| --- | --- | --- | --- |
| `--full` | PostgreSQL 逻辑备份、`/app/uploads` 全部文件、根目录 `.env`、SHA-256 校验清单 | `private-backups/core_accounting_…/` | 不自动清理，按组织策略保留 |
| `--db-only` 或不带参数 | 仅数据库，兼容旧版定时任务 | `backups/core_accounting_….sql.gz` | 成功后清理同目录中超过 30 天的同名格式 SQL 压缩包 |

`BACKUP_DIR` 可指定专用备份目录。不要指定共享文件夹、Git 跟踪目录或对外提供下载的路径。**快照包含明文密钥、账目和原始票据**，目录权限应为 `700`，文件 `600`。加密保留异机或离线副本，记录时间、项目名、部署提交、迁移版本和外部配置。校验清单用于发现损坏，不能证明来源可信。只恢复可信快照。

## 网页备份与恢复演练

正式版有 `admin:backup` 权限的用户可在「系统管理 → 数据备份」创建、刷新和下载。生产镜像内置 PostgreSQL 15 客户端，使用独立的 `webbackups` 卷，挂载至 `/app/private-backups`，由应用账户独占。非容器安装请配置独立的 `WEB_BACKUP_DIR`，权限为 `700`，并安装与数据库匹配的 `pg_dump`。请监控可用空间并按组织策略归档清理，网页不会自动过期或删除文件。

ZIP 含当前账套所在数据库模式的 `database.dump`、同一快照中登记的票据原件和 `SHA256SUMS`。缺失或校验失败会中止创建。建议在空闲时操作，超时先刷新列表。下载文件含敏感财务及账户数据，须另行加密保存。环境配置、密钥、未登记文件和任务队列不在包内。升级、整机迁移仍用下方 `--full` 流程。两种格式的恢复命令不同。

历史票据若没有入库摘要，系统只能核对文件类型、大小并计算当前摘要，仍需抽查原件内容。账套表缺失或跨多个数据库模式时，网页会拒绝备份，请联系运维检查实际部署。

下例适用于默认 `public` 模式。先在隔离的 PostgreSQL 15 实例配置好连接环境，核对主机与用户，准备可信的 ZIP 绝对路径 `ARCHIVE`。在空目录中执行，全程不要连接业务库。命令出错请停止。

```bash
set -e
umask 077
unzip "${ARCHIVE:?请先指定备份 ZIP 的绝对路径}"
sha256sum -c SHA256SUMS  # macOS 可用 shasum -a 256 -c SHA256SUMS
createdb ca_web_restore_check
pg_restore --schema=public --no-owner --no-acl --exit-on-error --single-transaction \
  --dbname=ca_web_restore_check database.dump
psql -X -v ON_ERROR_STOP=1 -d ca_web_restore_check -c 'SELECT version_num FROM alembic_version'
```

新库已有 `public` 模式，保留 `--schema=public` 以避免重复创建。自定义部署需先创建相同名称的空模式并替换该参数。以独立项目和同一提交启动，配置新库连接、权限及独立上传卷。先把解包的 `uploads/original_documents/` 原样放入新项目对应上传目录，并确保应用账户可读写，无票据时可跳过。按下方恢复检查核对用户、凭证、期初明细、各期余额及原件。网页不提供覆盖现用库的操作。

## 1. 完整备份

安排维护窗口，停止外部写入，等 Celery 任务处理完毕。快照不含 Redis 队列、容器、证书、宿主机环境变量或外部存储。若改过默认上传路径或挂载，先核实真实文件位置并单独备份。

批量制单的清单、任务状态、规则、确认记录及回执在 PostgreSQL 中，票面原件在上传卷中。完整备份前核对在途批次和已生成草稿，记录本次停写时点。不要只复制 Redis 或只恢复 SQL。

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml stop nginx celery-worker backend
./backups/backup.sh --full
```

保留 `db` 运行，保留停止状态的后端容器。脚本检查写入服务是否已停，使用一次性后端容器读取上传卷，跳过迁移与初始化。不要先执行 `down`。

以最后一行 `Full snapshot` 给出的目录为准。将下文 `snapshot` 替换为实际绝对路径。复制快照时应复制整个目录，`*` 通配符会遗漏隐藏的 `.env`。

```bash
snapshot=/absolute/path/to/core_accounting_YYYYMMDD-HHMMSS_ID
./backups/backup.sh --verify "$snapshot"
```

若是日常备份，校验通过后用 `docker compose -f docker-compose.prod.yml start` 恢复原服务并复查健康状态。若准备升级，保持停写，转到[升级指南](upgrade-guide.md#3-只升级到已核对的版本)。脚本不会自行重启服务。备份失败时不要使用 `.partial.*` 目录。

## 2. 准备恢复环境

先在隔离环境演练，保留当前运行栈和原始卷。为恢复单独准备一份与备份版本匹配的代码和一个**从未使用的项目名**。不要直接在正式目录替换配置。旧提交缺少新脚本时，可单独复制已审查的新版 `backups/backup.sh`，保持脚本相对路径不变。

在恢复目录中重新设置 `snapshot`。用 `docker compose ls -a` 和 `docker volume ls` 检查无同名容器或卷。示例项目名每次演练均需更换。

```bash
export COMPOSE_PROJECT_NAME=company-books-restore-01
snapshot=/absolute/path/to/core_accounting_YYYYMMDD-HHMMSS_ID
./backups/backup.sh --verify "$snapshot" &&
  test ! -e .env &&
  install -m 600 "$snapshot/.env" .env
```

已有 `.env` 时上述命令不会覆盖它。检查恢复目录并确认配置后再继续。保留原数据库名、用户名、密码和相关密钥，核对持久化的配置与外部覆盖变量。**不要执行 `source .env`**。同机演练时应换用空闲端口并限制在本机，例如将恢复目录中的 `NGINX_PORT`、`BACKEND_PORT` 分别改为 `127.0.0.1:18080`、`127.0.0.1:18000`。隔离外部集成，避免用真实服务处理演练数据。

**恢复前先关闭自动执行。** 在恢复目录的 `.env` 中将 `INVOICE_BATCH_ENABLED`、`INVOICE_BATCH_WRITE_ENABLED`、`INVOICE_BATCH_LLM_ENABLED` 均设为 `false`，核对没有环境覆盖。在演练项目中另行清空 `ALIYUN_OCR_ACCESS_KEY_ID` 和 `ALIYUN_OCR_ACCESS_KEY_SECRET`，停用真实模型凭据。不要修改原始快照。即使 Redis 是空的，启用批次处理后调度器也会根据数据库补投未完成任务。

## 3. 恢复到独立空项目

先准备后端镜像和空数据库。此时不要运行安装脚本，否则会先写入基础数据。以下命令逐条执行，每一步成功后再继续。

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml build backend
docker compose -f docker-compose.prod.yml up -d --wait db
./backups/backup.sh --restore "$snapshot"
```

确认目标是新项目再输入 `y`。恢复会再次校验三个文件，拒绝非空业务库或非空上传卷。脚本保留已准备的目标 `.env`。SQL 在单一事务中执行，遇到 SQL 错误即失败并回滚。数据库和文件系统不能一起回滚。若附件解压失败，保持目标离线，排除故障后换新的空项目重试。

看到 `Restored database and uploads` 后再启动应用。

```bash
./scripts/install.sh
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec -T backend alembic current
```

首次启动会执行目标版本所需的迁移，重新建立只读角色及查询授权。数据库备份不携带原对象所有权和授权，额外自建的角色、权限应另行核对。

- 用恢复后的实际用户密码登录。`INITIAL_ADMIN_PASSWORD` 只用于首次创建管理员。
- 核对 `/api/v1/health` 中的 `db` 和 `redis`，抽查期间、凭证编号及借贷金额、试算平衡、固定资产处置记录。
- 从原凭证打开并下载附件，与原始文件核对 SHA-256。检查制单、审核分权及只读账户权限。
- 有批量制单记录时，先在处理开关关闭的状态下按备份时点核对待执行任务、已成功的回执及实际草稿。确认外部处理授权及待执行范围后，再按[分阶段启用流程](deployment-guide.md#启用发票批量制单)恢复服务。开启分析会使未完成的识别任务继续运行。保持批量写入关闭时，未执行的生成项可能转回人工核对。
- 记录恢复耗时及检查结果。确认验收无误，并处理快照之后的新增业务，再决定是否切换正式入口。

## 4. 兼容旧 SQL 备份

```bash
./backups/backup.sh --db-only
```

旧版 `.sql.gz` 可能包含 `DROP` 语句。以下命令仅在已确认的隔离恢复库中执行，确保目标数据库运行且写入服务已停。

```bash
./backups/backup.sh --restore /absolute/path/to/core_accounting_YYYYMMDD-HHMMSS.sql.gz
```

**仅 SQL 恢复允许覆盖已有表**，没有完整快照的空库保护。它不能还原票据和配置，需找回同一时间点的上传卷与密钥。恢复后重启 API 以重建只读授权。脚本默认使用数据库容器中的 `POSTGRES_USER` 和 `POSTGRES_DB`，显式 `DB_USER`、`DB_NAME` 会覆盖它们。旧式 `DB_CONTAINER` 仅适用于单库命令，完整操作要求同一 Compose 项目的数据库和上传卷。
