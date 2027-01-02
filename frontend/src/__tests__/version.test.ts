import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { VERSION_LABEL } from '@/lib/constants'
import { releaseVersion, versionLabel } from '../../version'

it('uses the repository VERSION for both the page title and the application label', () => {
  const expected = versionLabel(readFileSync('../VERSION', 'utf8'))
  expect(VERSION_LABEL).toBe(expected)
  const html = releaseVersion().transformIndexHtml(readFileSync('index.html', 'utf8'))
  expect(new DOMParser().parseFromString(html, 'text/html').title).toBe(`CoreAccounting ${expected}`)
})

it('omits only zero patch numbers and accepts a single final newline', () => {
  expect(versionLabel('0.0.0')).toBe('v0.0')
  expect(versionLabel('10.2.0\n')).toBe('v10.2')
  expect(versionLabel('10.2.30\r\n')).toBe('v10.2.30')
})

it.each(['', '1.2', '1.2.3.4', '01.2.3', '1.02.3', '1.2.03', '1.-2.3', 'v1.2.3',
  '1.2.3-beta', '1.2.3 ', '1.2.3\n\n'])('rejects invalid VERSION content %j', value => {
  expect(() => versionLabel(value)).toThrow(/VERSION/)
})
