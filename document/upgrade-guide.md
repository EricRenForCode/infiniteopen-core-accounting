# 已有账套升级与回滚

[生产部署](deployment-guide.md) · [备份与恢复](backup-restore.md)

本流程适用于生产 Compose 安装。请在原仓库根目录、同一终端分段操作。任一步失败就停下，保留日志和原始卷，确认原因后再继续。

## 1. 确认版本与项目

```bash
git status --short --branch
git rev-parse HEAD
docker compose ls -a
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec -T backend alembic current
docker volume ls
```

记录旧提交、数据库版本、实际项目名、卷名和升级前的凭证数量、试算平衡及报表金额。若原部署用了 `-p`，先 `export COMPOSE_PROJECT_NAME=原项目名` 再核对容器。自定义项目名必须和当初一致。项目名或目录改变后，Compose 可能选择一组空卷。发现已有账套变空时立即停写并检查项目和挂载，不要重新初始化。

确认当前分支是 `master`，妥善保存本地改动，切勿用强制重置覆盖它们。保留根目录 `.env`，核对数据库名、用户、密码、访问端口和外部覆盖变量。先获取并审查待升级的版本，暂不改动工作区。

```bash
git fetch origin master
target=$(git rev-parse FETCH_HEAD)
git log --oneline HEAD.."$target"
git diff HEAD "$target" -- docker-compose.prod.yml scripts/install.sh backups/backup.sh backend/alembic/versions
git merge-base --is-ancestor HEAD "$target"
```

最后一条命令应成功。如果提交历史已分叉，先处理分叉，不在部署目录直接制造合并提交。

## 2. 停写并备份

通知使用者退出，暂停外部写入，等待后台任务完成。保持 `db` 运行。只停止本项目的入口和写入服务。升级前先核对[完整备份所需工具](backup-restore.md)。

```bash
docker compose -f docker-compose.prod.yml stop nginx celery-worker backend
```

已有新版脚本时运行 `./backups/backup.sh --full`。**从旧版首次升级**时，原脚本只会生成 SQL 文件，可在核对目标提交后取出新脚本，仍针对旧栈执行。以下命令在 `backups/` 生成临时文件，保留原脚本不动。

```bash
tool=$(mktemp ./backups/upgrade-XXXXXX)
git show "$target:backups/backup.sh" > "$tool" &&
  bash "$tool" --full
```

必须看到 `Full snapshot` 和最终目录。把 `snapshot` 设为实际目录的绝对路径，用 `bash "$tool" --verify "$snapshot"` 再次校验。若使用已有新版脚本，执行 `./backups/backup.sh --verify "$snapshot"`。将快照及旧版本信息安全转存并确认可恢复。核对后可移除本次创建的临时脚本。备份失败且尚未更新代码时，排除故障后可用 `docker compose -f docker-compose.prod.yml start` 恢复原服务。

## 3. 只升级到已核对的版本

```bash
git merge --ff-only "$target" && ./scripts/install.sh
```

保持外部维护窗口，避免在核对完成前产生新业务数据。生产入口 [docker-entrypoint.sh](../backend/docker-entrypoint.sh) 从 API 容器执行 `alembic upgrade head`、只读授权和基础数据初始化。宿主机无需运行 uv。对于手动在宿主机启动的**开发环境**，更新代码后在 `backend/` 执行 `uv sync --extra dev`、`uv run alembic upgrade head` 和 `uv run python seed.py`，再同步重启前后端。

| 迁移 | 数据变化与历史核对 |
| --- | --- |
| `008` | 保留草稿并支持送审、退回记录。核查未记账凭证。存在待审、退回或历史退回记录时禁止降到 `007` |
| [`009`](../backend/alembic/versions/009_fixed_asset_disposals.py) | 新增 `fixed_asset_disposals`，保存处置期间、日期、金额和操作人。旧卡片缺少可靠日期时不会推算补录。有处置记录后禁止降回 `008` |
| [`010`](../backend/alembic/versions/010_bank_reconciliation_matches.py) | 新增 `bank_reconciliation_matches`，保存银行流水与凭证分录的一对一匹配、解除及操作历史。保留已有流水和指定的凭证关联。有任何匹配历史（含已解除）后禁止直接降回 `009` |

历史库存缺失数量、重复银行流水及重复入账票据需依据原始凭据核查。升级不会自动修改这些历史账目。

## 4. 验收与故障处理

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec -T backend alembic current
docker compose -f docker-compose.prod.yml exec -T backend alembic heads
docker compose -f docker-compose.prod.yml logs --tail 100 backend celery-worker
```

- 本次升级目标为 `010 (head)`。同步更新前后端。按[上线检查](deployment-guide.md#3-上线前检查)核对健康响应和登录，检查原用户权限、历史凭证、附件、固定资产和报表。核对银行日记账的已有流水、余额和凭证号。开放期间点击「开始对账」会保存匹配记录，升级演练应在隔离副本中进行。核对无误后再恢复业务写入。
- 迁移异常时保留新旧版本、日志和原卷。不要直接降级、删除卷或只切回旧镜像。若需回滚，在独立项目恢复升级前的数据库、附件与环境配置，配套运行记录的旧提交。旧提交若缺少新脚本，可先从已审查的新版复制 `backups/backup.sh` 到恢复目录，按[空项目恢复](backup-restore.md#3-恢复到独立空项目)操作。
- 若已恢复业务并产生新数据，先留存当前现场并逐笔对账。回到升级前快照会遗漏之后的写入，不应直接覆盖现用库。
