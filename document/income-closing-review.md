# 利润表损益结转核对

利润表按已记账分录识别损益清账，手工、Excel 导入和模板使用相同口径。金额由凭证、科目编码及类型、结转执行时记录的目标科目确定。更改摘要或修改模板配置不会改变历史判断。

- 一张凭证既有损益科目，又有本年利润科目，且无其他科目时，利润表扣除整张清账凭证的影响。本年利润按编码以 `4103` 开头的权益科目及其下级权益科目识别。已记账的冲销及后续冲销沿用原凭证的用途。
- 收入与费用相抵且净额为零时，系统结转不产生零金额的本年利润分录。若分录全为损益科目，依据同期间 `carry_forwards` 中金额为零、目标为本年利润的记录识别此类清账。
- 从库存商品转入营业成本等业务结转仍计入本期损益。其他无法区分的历史凭证保留原发生额。建议将正常业务与损益清账分开制单。收支相等时，使用损益结转模板，或将收入、费用分别转入本年利润，保留清账依据。

## 历史凭证复核

下面的只读 PostgreSQL 查询列出需要辨别用途的原始凭证。结果包含可能正常的损益重分类，不宜直接批量调整。逐张核对原始单据、科目和冲销链。若使用自定义的本年利润编码，还需检查对应科目映射。

```sql
WITH RECURSIVE profit_accounts AS (
    SELECT id FROM accounts WHERE type = 'equity' AND code LIKE '4103%'
    UNION
    SELECT a.id FROM accounts a JOIN profit_accounts p ON a.parent_id = p.id
), movements AS (
    SELECT v.id, v.period_id, v.voucher_no, v.date, v.source,
           a.type IN ('revenue', 'expense') AS pnl,
           a.type = 'equity' AND a.id IN (SELECT id FROM profit_accounts) AS profit,
           a.type = 'equity' AS equity
    FROM vouchers v
    JOIN voucher_entries e ON e.voucher_id = v.id
    JOIN accounts a ON a.id = e.account_id
    WHERE v.deleted_at IS NULL AND v.status IN ('posted', 'reversed')
      AND v.reversed_voucher_id IS NULL
)
SELECT m.date, m.voucher_no, m.source,
       CASE WHEN bool_and(m.pnl) THEN '纯损益互抵，需核对清账依据'
            WHEN bool_or(m.profit) THEN '本年利润与其他业务混合'
            ELSE '损益与其他权益科目对转' END AS review_reason
FROM movements m
GROUP BY m.id, m.period_id, m.date, m.voucher_no, m.source
HAVING bool_or(m.pnl)
   AND ((bool_and(m.pnl) AND NOT EXISTS (
            SELECT 1 FROM carry_forwards c JOIN accounts t ON t.id = c.to_account_id
            WHERE c.voucher_id = m.id AND c.period_id = m.period_id
              AND c.amount = 0 AND t.type = 'equity' AND t.id IN (SELECT id FROM profit_accounts)
        ))
        OR (bool_or(m.equity) AND NOT bool_and(m.pnl OR m.profit)))
ORDER BY m.date, m.voucher_no;
```
