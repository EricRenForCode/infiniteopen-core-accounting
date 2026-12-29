import { auxiliaryEntity } from './auxiliary'
import { isDemo } from '@/demo/mode'
import type { Voucher } from './useVouchers'

// API amounts are decimal strings. Compare cents without floating-point rounding.
function cents(value: string) {
  if (!/^\d{1,16}(?:\.\d{1,2})?$/.test(value)) return null
  const [whole, fraction = ''] = String(value).split('.')
  return BigInt(whole + fraction.padEnd(2, '0'))
}

/** Only real server decisions require the version of the displayed voucher. */
export function reviewActionIssues(voucher: Voucher): string[] {
  const issues = reviewIssues(voucher)
  if (!isDemo && (voucher.status === 'submitted' || voucher.status === 'audited') && !voucher.review_version) {
    issues.push('凭证版本缺失，请重新加载后核对')
  }
  return issues
}

/** Missing review evidence, independently of permissions and workflow status. */
export function reviewIssues(voucher: Voucher): string[] {
  const issues: string[] = []
  if (!voucher.voucher_no?.trim() || !voucher.date || !voucher.period_id) issues.push('凭证编号或日期不完整')
  if (!voucher.creator_id || !voucher.creator_name?.trim()) issues.push('制单人资料缺失')
  if (voucher.auditor_id && !voucher.auditor_name?.trim()) issues.push('审核人资料缺失')
  if (!Number.isInteger(voucher.attachments) || voucher.attachments < 0) issues.push('附单据数缺失')
  if (!Array.isArray(voucher.entries) || voucher.entries.length < 2) return [...issues, '分录不完整']

  let difference = 0n
  let validAmounts = true
  for (const [index, entry] of voucher.entries.entries()) {
    const row = `第 ${entry.row_number ?? index + 1} 行`
    const account = entry.account
    if (!account?.code?.trim() || !account.name?.trim() || !entry.account_id || account.id !== entry.account_id) {
      issues.push(`${row}科目资料缺失或不一致`)
    }
    if (!entry.summary?.trim()) issues.push(`${row}摘要缺失`)
    const debit = cents(entry.debit_amount)
    const credit = cents(entry.credit_amount)
    if (debit === null || credit === null || (debit > 0n) === (credit > 0n)) {
      issues.push(`${row}借贷金额不完整`)
      validAmounts = false
    } else {
      difference += debit - credit
    }
    if (!Array.isArray(entry.auxiliaries) || entry.auxiliaries.some(aux => !auxiliaryEntity(aux)?.name?.trim())) {
      issues.push(`${row}辅助核算资料不完整`)
    } else if (Array.isArray(account?.aux_types)) {
      for (const kind of account.aux_types) {
        if (!entry.auxiliaries.some(aux => aux.aux_type === kind)) issues.push(`${row}缺少${kind}辅助核算`)
      }
    }
  }
  if (validAmounts && difference !== 0n) issues.push('借贷金额不平衡')
  return issues
}

// A manually entered voucher can have electronic originals linked later.
// Its paper attachment count is not an inventory of those links.
export function expectsDocuments(voucher: Voucher) {
  return voucher.source === 'document' || !!voucher.linked_document_ids?.length
}

export function hasReviewDocuments(voucher: Voucher, items?: { id: string }[]) {
  if (!items) return false
  if (expectsDocuments(voucher) && !items.length) return false
  const ids = new Set(items.map(doc => doc.id))
  return voucher.linked_document_ids?.every(id => ids.has(id)) ?? true
}
