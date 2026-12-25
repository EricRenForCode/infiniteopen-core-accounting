import { cn } from '@/lib/utils'
import { fen, yuan } from '@/lib/money'
import { forwardRef, useState, type InputHTMLAttributes } from 'react'

export type AmountMode = 'yuan' | 'fen'

interface AmountInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'> {
  value?: string
  onChange?: (value: string) => void
  mode?: AmountMode
  align?: 'right' | 'left'
  error?: string
}

export const AmountInput = forwardRef<HTMLInputElement, AmountInputProps>(
  ({ value = '', onChange, mode = 'yuan', align = 'right', error, className, onFocus, onBlur, ...props }, ref) => {
    const [focused, setFocused] = useState(false)
    const [warning, setWarning] = useState('')
    const shifted = mode === 'fen'
    const display = !value || (focused && !shifted) ? value : yuan(fen(value), !focused)

    function change(raw: string) {
      const input = raw.trim().replaceAll('，', ',')
      if (!input) {
        setWarning('')
        onChange?.('')
        return
      }
      // A shifted input already displays the decimal separator. Typing a
      // digit appends a fen, backspace removes one, never rescale on focus.
      if (shifted && /^\d+(\.\d*)?$/.test(input)) {
        const digits = input.replace('.', '').replace(/^0+(?=\d)/, '')
        if (digits.length <= 18) {
          setWarning('')
          onChange?.(yuan(BigInt(digits), false))
          return
        }
      } else if (!shifted && /^(?:\d+|\d{1,3}(?:,\d{3})+)?(?:\.\d{0,2})?$/.test(input)) {
        const plain = input.replaceAll(',', '').replace(/^0+(?=\d)/, '')
        if (plain.split('.')[0].length <= 16) {
          setWarning('')
          onChange?.(plain.startsWith('.') ? '0' + plain : plain)
          return
        }
      }
      setWarning(shifted ? '输入未采用，请输入不超过 18 位数字' : '输入未采用，请按元输入，最多 16 位整数、2 位小数')
    }

    return (
      <div className="relative">
        <input
          ref={ref}
          type="text"
          inputMode={shifted ? 'numeric' : 'decimal'}
          value={display}
          onFocus={(event) => {
            setFocused(true)
            onFocus?.(event)
          }}
          onBlur={(event) => {
            setFocused(false)
            if (value && !shifted && value !== yuan(fen(value), false)) {
              onChange?.(yuan(fen(value), false))
            }
            onBlur?.(event)
          }}
          onChange={(event) => change(event.target.value)}
          aria-invalid={!!(error || warning)}
          className={cn(
            'w-full rounded-md border bg-card px-3 py-2 font-mono text-sm',
            'focus:outline-none focus:ring-2 focus:ring-accent focus:border-transparent',
            align === 'right' && 'text-right',
            (error || warning) && 'border-destructive focus:ring-destructive',
            className,
          )}
          {...props}
        />
        {(error || warning) && <p role="alert" className="mt-1 text-xs text-red-700">{error || warning}</p>}
      </div>
    )
  },
)

AmountInput.displayName = 'AmountInput'
