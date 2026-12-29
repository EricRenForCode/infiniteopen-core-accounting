import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Printer } from 'lucide-react'
import { isDemo } from '@/demo/mode'
import api from '@/lib/api'
import { VoucherStatusLabels } from '@/lib/constants'
import { fen, yuan } from '@/lib/money'
import { useUserStore } from '@/stores/userStore'
import { auxiliaryName } from './auxiliary'
import { type Voucher, voucherError } from './useVouchers'
import './voucherPrint.css'

interface PrintVoucher extends Voucher {
  company_name: string | null
  currency: string
  total_debit: string
  total_credit: string
  reversed_voucher_no: string | null
}

function PrintPreview({ record, close }: { record: PrintVoucher; close: () => void }) {
  useEffect(() => {
    function keydown(e: KeyboardEvent) {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  }, [close])

  return createPortal(
    <div className="voucher-print-layer" role="dialog" aria-modal="true" aria-label="凭证打印预览">
      <div className="voucher-print-paper">
        <div className="voucher-print-tools flex justify-end gap-2 text-sm">
          <button type="button" onClick={close} className="rounded-md border px-3 py-2">关闭预览</button>
          <button type="button" autoFocus onClick={() => window.print()} className="rounded-md bg-accent px-3 py-2 text-white">
            打印或另存为 PDF
          </button>
        </div>
        <table>
          <colgroup><col /><col /><col style={{ width: '22%' }} /><col style={{ width: '22%' }} /></colgroup>
          <thead>
            <tr><th colSpan={4} className="voucher-print-header">
              <h2>记账凭证</h2>
              <div className="flex flex-wrap justify-between gap-x-3">
                <span>核算单位&emsp;{record.company_name || '____________'}</span>
                <span>{record.date}</span>
                <span>{record.voucher_no}</span>
              </div>
              <div className="flex flex-wrap justify-between gap-x-3">
                <strong>状态&emsp;{VoucherStatusLabels[record.status] ?? record.status}</strong>
                {record.reversed_voucher_no && <span>冲销原凭证&emsp;{record.reversed_voucher_no}</span>}
                <span>附单据 {record.attachments} 张</span>
                <span>币种&emsp;{record.currency}</span>
              </div>
            </th></tr>
            <tr><th>摘要</th><th>会计科目及辅助核算</th><th>借方金额</th><th>贷方金额</th></tr>
          </thead>
          <tbody>
            {record.entries.map(entry => (
              <tr key={entry.id}>
                <td>{entry.summary}</td>
                <td>
                  {entry.account?.code} {entry.account?.name ?? '科目资料缺失'}
                  {entry.auxiliaries.map(aux => <div key={aux.id}>{aux.aux_type}&emsp;{auxiliaryName(aux)}</div>)}
                  {entry.quantity != null && <div>数量&emsp;{entry.quantity}</div>}
                  {entry.price != null && <div>单价&emsp;{entry.price}</div>}
                </td>
                <td className="amount">{fen(entry.debit_amount) ? yuan(fen(entry.debit_amount)) : ''}</td>
                <td className="amount">{fen(entry.credit_amount) ? yuan(fen(entry.credit_amount)) : ''}</td>
              </tr>
            ))}
            <tr>
              <th colSpan={2}>合计</th>
              <th className="amount">{yuan(fen(record.total_debit))}</th>
              <th className="amount">{yuan(fen(record.total_credit))}</th>
            </tr>
          </tbody>
        </table>
        <div className="mt-4 flex flex-wrap justify-between gap-3 break-inside-avoid">
          <span>制单&emsp;{record.creator_name || '________'}</span>
          <span>审核&emsp;{record.auditor_name || '________'}</span>
          <span>记账&emsp;________</span>
          <span>会计主管&emsp;________</span>
        </div>
      </div>
    </div>,
    document.body,
  )
}

export function VoucherPrintButton({ voucher }: { voucher: Voucher }) {
  const allowed = useUserStore(s => s.can('report:export'))
  const [preview, setPreview] = useState<PrintVoucher | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  if (isDemo || !allowed) return null

  async function loadPreview() {
    setError('')
    setLoading(true)
    try {
      const { data } = await api.get<PrintVoucher>('/vouchers/' + voucher.id + '/print')
      if (data.id !== voucher.id || !data.review_version || data.review_version !== voucher.review_version) {
        setError('凭证已变更，请刷新后重新核对')
      } else {
        setPreview(data)
      }
    } catch (err) {
      setError(voucherError(err, '凭证打印预览加载失败，请重试'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <button type="button" disabled={loading} onClick={loadPreview}
        className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm disabled:opacity-50">
        <Printer size={16} />{loading ? '加载中…' : '打印凭证'}
      </button>
      {error && <span role="alert" className="text-sm text-red-700">{error}</span>}
      {preview?.id === voucher.id && preview.review_version === voucher.review_version &&
        <PrintPreview record={preview} close={() => setPreview(null)} />}
    </>
  )
}
