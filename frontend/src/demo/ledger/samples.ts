import type { OriginalDocument } from '@/features/documents/useOriginalDocuments'

const samples = [
  { title: '办公耗材采购', amount: '1260.00', date: '2026-06-18', vendor: '示例文具店' },
  { title: '办公网络服务费', amount: '580.00', date: '2026-06-21', vendor: '示例网络服务商' },
]

export function documentSamples(): OriginalDocument[] {
  return samples.map(({ title, date }, i) => ({
    id: 'sample-' + i, file_name: title + '.svg', content_type: 'image/svg+xml',
    file_size: sampleFile('sample-' + i)!.size, status: i ? 'uploaded' : 'recognized',
    document_type: 'invoice', uploader_id: 'demo-staff', uploader_name: '演示会计',
    created_at: date + 'T08:00:00Z', updated_at: date + 'T08:00:00Z',
    ...(!i && recognition('sample-' + i)),
  }))
}

export function recognition(id: string) {
  const i = samples.findIndex((_, n) => id === 'sample-' + n)
  const { title, amount, date, vendor } = samples[i]
  return {
    issue_date: date, amount, total_amount: amount, summary: title, counterparty_name: vendor,
    invoice_no: 'SAMPLE-00' + (i + 1), recognized_fields: suggestedFields(title, amount),
  }
}

function suggestedFields(summary: string, amount: string) {
  return {
    warnings: ['虚构票据，使用预设示例字段。'],
    suggested_entries: [
      { account_code: '6602', summary, debit_amount: amount, credit_amount: '0.00' },
      { account_code: '1002', summary, debit_amount: '0.00', credit_amount: amount },
    ],
  }
}

// The SVG is built solely from immutable sample values, never from editable fields.
export function sampleFile(id: string) {
  const sample = samples.find((_, i) => id === 'sample-' + i)
  if (!sample) return
  const { title, amount, date, vendor } = sample
  return new Blob([`<svg xmlns="http://www.w3.org/2000/svg" width="680" height="396" viewBox="0 0 680 396">
    <rect width="680" height="396" fill="white"/>
    <g fill="#263c4c" font-family="sans-serif" font-size="21">
      <text x="42" y="64" font-size="30">费用单据</text>
      <text x="638" y="64" text-anchor="end" fill="#b75334">演示样张 · 不具有效力</text>
      <path stroke="#afbdc7" d="M42 94h596M42 274h596"/>
      <text x="42" y="141">日期</text><text x="184" y="141">${date}</text>
      <text x="42" y="192">收款单位</text><text x="184" y="192">${vendor}</text>
      <text x="42" y="243">项目</text><text x="184" y="243">${title}</text>
      <text x="42" y="336">合计</text><text x="638" y="336" text-anchor="end" font-size="32">¥ ${amount}</text>
    </g></svg>`], { type: 'image/svg+xml' })
}
