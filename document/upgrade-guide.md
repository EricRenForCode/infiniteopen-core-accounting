# 已有账套升级与回滚

[生产部署](deployment-guide.md) · [备份与恢复](backup-restore.md)

本流程适用于生产 Compose 安装。请在原仓库根目录、同一终端分段操作。任一步失败就停下，保留日志和原始卷，确认原因后再继续。

## 1. 确认版本与项目

本次新增迁移 `016` 和 `017`，请先停写并完成全量备份。前后端和自行对接的客户端应一起升级，审核和记账请求须携带预览版本，详见[接口变更](../README.md#凭证送审与升级)。切换后所有人均需刷新页面并重新登录。

对旧账套先用备份和原表核对首期及随后各月的承接余额，尤其注意启账后又补建更早期间的账套。逐项核对父子科目类别、历史损益结转以及次年期初。升级不会重写历史余额或自动补制凭证。发现差异时先查清原因，再继续结账。涉及类别冲突的报表会显示需核查的科目编码。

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
git diff HEAD "$target" -- VERSION docker-compose.prod.yml .dockerignore backend/Dockerfile backend/Dockerfile.dockerignore deploy/nginx/Dockerfile scripts/install.sh backups/backup.sh backend/alembic/versions
git merge-base --is-ancestor HEAD "$target"
```

最后一条命令应成功。如果提交历史已分叉，先处理分叉，不在部署目录直接制造合并提交。

对于已启用辅助或数量核算的科目，查阅首期期初、辅助账、账龄及数量账提示。首期仍开放且从未记账时可以按原账补录。已有记账记录或已结账时保留原账，须单独核对迁移方案，不要用初始化脚本重建。

## 2. 停写并备份

通知使用者退出，暂停外部写入，等待后台任务完成。已经启用批量制单时，记录未完成批次、已确认但待生成的项目、成功回执和实际凭证号。若要终止批次，先用对应发起人账号核实未执行项再取消，已生成草稿会保留。保持 `db` 运行。只停止本项目的入口和写入服务。升级前先核对[完整备份所需工具](backup-restore.md)。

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

保持外部维护窗口，避免在核对完成前产生新业务数据。生产入口 [docker-entrypoint.sh](../backend/docker-entrypoint.sh) 从 API 容器执行 `alembic upgrade head`、只读授权和基础数据初始化。宿主机无需运行 uv。对于手动在宿主机启动的**开发环境**，更新代码后在 `backend/` 执行 `uv sync --extra dev`、`uv run alembic upgrade head` 和 `uv run python seed.py`，再同步重启前端、API 和带 `--beat` 的 Celery worker。

首次升级到批量制单版本时，保留三个开关的默认关闭状态。历史配置若已有阿里云 OCR 密钥，启用批量处理后本地无法识别的合规票据可能发送到云端。先核查授权，再按[启用步骤](deployment-guide.md#启用发票批量制单)逐项开放。同步更新 Nginx、worker 和 API，核对 worker 能只读访问 API 的上传卷。

| 迁移 | 数据变化与历史核对 |
| --- | --- |
| `008` | 保留草稿并支持送审、退回记录。核查未记账凭证。存在待审、退回或历史退回记录时禁止降到 `007` |
| [`009`](../backend/alembic/versions/009_fixed_asset_disposals.py) | 新增 `fixed_asset_disposals`，保存处置期间、日期、金额和操作人。旧卡片缺少可靠日期时不会推算补录。有处置记录后禁止降回 `008` |
| [`010`](../backend/alembic/versions/010_bank_reconciliation_matches.py) | 新增 `bank_reconciliation_matches`，保存银行流水与凭证分录的一对一匹配、解除及操作历史。保留已有流水和指定的凭证关联。有任何匹配历史（含已解除）后禁止直接降回 `009` |
| [`011`](../backend/alembic/versions/011_invoice_batches.py) | 创建批次、文件清单和任务表。有批次记录后禁止直接降回 `010` |
| [`012`](../backend/alembic/versions/012_invoice_rules.py) | 创建企业规则表，为已有原件回填规范化票号与存储键可提取的文件摘要并建索引。按历史原件规模预留迁移时间，检查原件数及历史查重结果 |
| [`013`](../backend/alembic/versions/013_invoice_confirmations.py) | 新增确认预览及逐票执行回执，保留每次确认的生成结果。核对草稿、原件、回执之间的关联 |
| [`014`](../backend/alembic/versions/014_opening_details.py) | 新建期初明细表。历史余额不自动分摊给客户，不推算数量。已有明细时禁止直接降级 |
| [`015`](../backend/alembic/versions/015_bank_statement_balances.py) | 保存导入时银行提供的逐笔余额。旧流水和未附余额的流水保留空值。已有原始余额时禁止降回 `014` |
| [`016`](../backend/alembic/versions/016_user_auth_version.py) | 加入用户授权版本，撤销旧刷新令牌。旧版内置角色的空权限表按原先有效的默认授权保存。升级后空权限表表示无权 |
| [`017`](../backend/alembic/versions/017_voucher_identities.py) | 按当前资料回填已送审的制单人、核算单位和币种，已审核及已记账凭证的审核人、科目名称和数量单位。有快照时禁止直接降级 |

升级后请先复核以下事项。

- 在测试副本上切换财务主管角色，核对所有旧会话均不能审核或刷新，重新登录后仅能按新权限操作。普通登录时长不变，默认访问令牌有效 2 小时，每次轮换的刷新令牌有效 24 小时。网页连续 10 分钟无操作会退出。
- 逐个核对银行末级科目，包含自定义编码、停用明细和无当期流水的账户。初始科目脚本只在新建父科目时插入默认下级。若旧账已把有业务的科目改为父级，先核对历史明细，按单位审批流程处理，升级不会自动拆分金额。
- 先对照银行原单核实旧流水。程序不会把旧日记账的推算值当作原始对账单余额。新导入若影响本月或后月已保存的银行原始余额，会拒绝整批写入。
- 对照[损益核对说明](income-closing-review.md)复查历史 12 月合并结转凭证与次年 1 月上期数。报表按新规则读取原凭证，已导出的文件需重新核对。
- 核实已审核凭证、原始票据和期初引用的档案名称、编码。前端与 API 同步更新，重新加载已打开的审核和记账预览。此前被覆盖的旧名称无法自动还原。
- 保留至少一个能登录的管理员。检查历史停用账号下的未记账凭证。确有遗留时，按单位授权恢复原制单账号的制单能力，处理完再停用。升级不会自动启用账号或转移制单人。

在升级副本上执行以下只读查询（要求迁移版本至少为 `014`）。若有结果，说明上级科目自身也有业务，请先逐项核对，确认明细承接方案后再切换。查询不修改凭证或余额。

```sql
SELECT a.code, a.name
FROM accounts a
WHERE EXISTS (SELECT 1 FROM accounts c WHERE c.parent_id = a.id)
  AND (
    EXISTS (SELECT 1 FROM voucher_entries e JOIN vouchers v ON v.id = e.voucher_id
            WHERE e.account_id = a.id AND v.deleted_at IS NULL)
    OR EXISTS (SELECT 1 FROM opening_details o WHERE o.account_id = a.id)
    OR EXISTS (SELECT 1 FROM bank_journals j WHERE j.account_id = a.id)
    OR EXISTS (SELECT 1 FROM cash_journals j WHERE j.account_id = a.id)
    OR EXISTS (SELECT 1 FROM account_balances b WHERE b.account_id = a.id AND
               (b.opening_debit <> 0 OR b.opening_credit <> 0 OR b.current_debit <> 0
                OR b.current_credit <> 0 OR b.closing_debit <> 0 OR b.closing_credit <> 0))
  )
ORDER BY a.code;
```

历史库存缺失数量、重复银行流水及重复入账票据需依据原始凭据核查。升级不会自动修改这些历史账目。

## 4. 验收与故障处理

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec -T backend alembic current
docker compose -f docker-compose.prod.yml exec -T backend alembic heads
docker compose -f docker-compose.prod.yml logs --tail 100 backend celery-worker
```

- 本次升级目标为 `017 (head)`。同步更新前后端。按[上线检查](deployment-guide.md#3-上线前检查)核对健康响应和登录，检查原用户权限、历史凭证、附件、固定资产和报表。核对银行日记账的已有流水、余额和凭证号。开放期间点击「开始对账」会保存匹配记录，升级演练应在隔离副本中进行。核对无误后再恢复业务写入。
- 仅需暂停批量写入时，停止接受新批次，先处理或取消在途任务，再将 `INVOICE_BATCH_WRITE_ENABLED=false` 写入根目录 `.env` 并按[部署说明](deployment-guide.md#启用发票批量制单)同步重建 API 和 worker。保留 `INVOICE_BATCH_ENABLED=true` 时仍可分析和预览。若需完全关闭批处理，另设 `INVOICE_BATCH_ENABLED=false`。禁用功能不会删除旧批次、原件或成功的草稿，也不会撤销之前已执行的操作。
- 不要用 `alembic downgrade` 代替停用功能。降级可能丢失企业规则、确认和执行记录。故障恢复后先核实在途状态，已生成项不得重复创建，未授权或过期的剩余项应重新核对并确认。
- 迁移异常时保留新旧版本、日志和原卷。不要直接降级、删除卷或只切回旧镜像。若需回滚，在独立项目恢复升级前的数据库、附件与环境配置，配套运行记录的旧提交。恢复旧版本时，在开放访问前重新生成 `JWT_SECRET`，确保旧访问令牌和备份中的刷新令牌不能复用。旧提交若缺少新脚本，可先从已审查的新版复制 `backups/backup.sh` 到恢复目录，按[空项目恢复](backup-restore.md#3-恢复到独立空项目)操作。
- 若已恢复业务并产生新数据，先留存当前现场并逐笔对账。回到升级前快照会遗漏之后的写入，不应直接覆盖现用库。
