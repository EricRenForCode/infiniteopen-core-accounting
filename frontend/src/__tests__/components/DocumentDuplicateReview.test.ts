import { afterEach, expect, it, vi } from 'vitest'
import api from '@/lib/api'
import { postWithDocumentReview } from '@/features/documents/postWithDocumentReview'

afterEach(() => { vi.restoreAllMocks() })
const body = { period_id: 'june', voucher_date: '2026-06-09', confirm_date_change: true }
const failure = {
  isAxiosError: true, response: { status: 409, data: { error: {
    code: 'DOCUMENT_DUPLICATE', detail: { matches: [
      { voucher_id: 'a', voucher_no: 'JZ-001', date: '2026-06-03', reason: '文件内容相同' },
      { voucher_id: 'b', voucher_no: 'JZ-002', date: '2026-06-04', reason: '发票号相同' },
    ] },
  } } },
}

it('shows all associated vouchers and only resubmits the exact reviewed set once', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  const post = vi.spyOn(api, 'post').mockRejectedValue(failure)
  await expect(postWithDocumentReview('/vouchers', body)).rejects.toBe(failure)
  expect(confirm).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/JZ-001（文件内容相同）.*JZ-002（发票号相同）/s))
  expect(post).toHaveBeenCalledTimes(2)
  expect(post).toHaveBeenLastCalledWith('/vouchers', { ...body, confirmed_duplicate_voucher_ids: ['a', 'b'] })
})

it('does not retry after cancellation or a different 409', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const post = vi.spyOn(api, 'post').mockRejectedValueOnce(failure).mockRejectedValueOnce({
    isAxiosError: true, response: { status: 409, data: { error: { code: 'PERIOD_CLOSED' } } },
  })
  await expect(postWithDocumentReview('/create-voucher-draft', body)).rejects.toBe(failure)
  await expect(postWithDocumentReview('/link-voucher', body)).rejects.toBeTruthy()
  expect(confirm).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledTimes(2)
})
