// Money on the wire is a decimal string. Keep totals in integer fen so that
// a one-fen difference is never rounded away or lost to binary floats.
export function fen(value: string | null | undefined): bigint {
  if (!value || !/^-?\d+(?:\.\d{0,2})?$/.test(String(value))) return 0n
  const [whole, fraction = ''] = String(value).split('.')
  return BigInt((whole || '0') + fraction.padEnd(2, '0'))
}

export function yuan(amount: bigint, group = true): string {
  const digits = (amount < 0n ? -amount : amount).toString().padStart(3, '0')
  const whole = digits.slice(0, -2)
  const integer = group ? whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') : whole
  return (amount < 0n ? '-' : '') + integer + '.' + digits.slice(-2)
}
