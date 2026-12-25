import { describe, expect, it } from 'vitest'
import { auxiliaryInput, auxiliaryName } from './auxiliary'

describe('voucher auxiliaries', () => {
  for (const [kind, field] of [
    ['部门', 'department'], ['项目', 'project'],
    ['个人', 'individual'], ['单位', 'counterparty'],
  ] as const) {
    it(`writes and reads the ${kind} archive`, () => {
      expect(auxiliaryInput(kind, 'a')).toEqual({ aux_type: kind, [`${field}_id`]: 'a' })
      expect(auxiliaryName({
        id: 'r', aux_type: kind, [field]: { id: 'a', name: '档案' },
      })).toBe('档案')
    })
  }
})
