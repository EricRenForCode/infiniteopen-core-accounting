import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import type { Plugin } from 'vite'

export function versionLabel(contents: string) {
  const version = contents.replace(/\r?\n$/, '')
  const parts = version.split('.')
  if (parts.length !== 3 || parts.some(part => !/^(0|[1-9]\d*)$/.test(part))) {
    throw new Error('VERSION must contain major.minor.patch without leading zeros')
  }
  return 'v' + (parts[2] === '0' ? parts.slice(0, 2).join('.') : version)
}

export function releaseVersion() {
  const label = versionLabel(readFileSync(resolve(__dirname, '../VERSION'), 'utf8'))
  const token = '__CORE_VERSION_LABEL__'
  return {
    name: 'core-accounting-version',
    config: () => ({ define: { [token]: JSON.stringify(label) } }),
    transformIndexHtml: (html: string) => html.replace(token, label),
  } satisfies Plugin
}
