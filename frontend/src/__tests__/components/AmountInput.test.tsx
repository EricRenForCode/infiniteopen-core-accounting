import { useState } from 'react'
import { expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AmountInput, type AmountMode } from '@/components/AmountInput'
import { BalanceBar } from '@/components/BalanceBar'
import { fen, yuan } from '@/lib/money'

function Field({ mode }: { mode: AmountMode }) {
  const [value, setValue] = useState('')
  return <AmountInput mode={mode} value={value} onChange={setValue} />
}

it('keeps the value in yuan during typing, paste and mode switches', async () => {
  const user = userEvent.setup()
  const { rerender } = render(<Field mode="yuan" />)
  const field = screen.getByRole('textbox')
  await user.type(field, '1000')
  await user.tab()
  expect(field).toHaveValue('1,000.00')
  await user.clear(field)
  await user.paste('1,000.50')
  await user.tab()
  expect(field).toHaveValue('1,000.50')
  rerender(<Field mode="fen" />)
  expect(field).toHaveValue('1,000.50')
  await user.clear(field)
  await user.type(field, '1000')
  expect(field).toHaveValue('10.00')
  await user.keyboard('{Backspace}')
  expect(field).toHaveValue('1.00')
  await user.tab()
  rerender(<Field mode="yuan" />)
  expect(field).toHaveValue('1.00')
})

it('accepts fractions and refuses malformed pastes instead of changing the magnitude', async () => {
  const user = userEvent.setup()
  render(<Field mode="yuan" />)
  const field = screen.getByRole('textbox')
  await user.type(field, '.05')
  await user.tab()
  expect(field).toHaveValue('0.05')
  for (const bad of ['1,00', '-200', '2.123', '1e7']) {
    await user.clear(field)
    await user.paste(bad)
    expect(field).toHaveValue('')
    expect(screen.getByRole('alert')).toHaveTextContent('输入未采用')
  }
})

it('preserves all 18 database digits and exposes a one-fen difference', () => {
  const value = fen('9999999999999999.99')
  expect(yuan(value)).toBe('9,999,999,999,999,999.99')
  render(<BalanceBar totalDebit={value} totalCredit={value - 1n} />)
  expect(screen.getByText('0.01')).toBeVisible()
  expect(screen.queryByText(/借贷平衡/)).toBeNull()
})

it('distinguishes a zero form, a balanced voucher and the source total', () => {
  const { rerender } = render(<BalanceBar totalDebit={0n} totalCredit={0n} />)
  expect(screen.getByText(/待录入金额/)).toBeVisible()
  rerender(<BalanceBar totalDebit={1000n} totalCredit={1000n} documentTotal="1000.00" />)
  expect(screen.getByText(/借贷平衡/)).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('1,000.00 元 · 与分录合计不一致')
})
