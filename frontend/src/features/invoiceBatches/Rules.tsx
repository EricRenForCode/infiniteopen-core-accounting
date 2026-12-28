import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'
import { readRetry, type Catalog } from './catalog'
import { errorText, labels, path, type BatchItem } from './batch'
import { Panel, TemplateField, button, input, link, primary } from './Fields'

type Source = 'total_amount' | 'amount' | 'tax_amount'
interface Rule {
  id: string
  seller_tax_id: string
  keyword: string
  template_id: string
  amount_sources: Source[]
}

function clean(text?: string) {
  return text?.normalize('NFKC').replace(/\s/g, '').toLowerCase()
}

export function Rules({ catalog, items, close }: { catalog: Catalog; items: BatchItem[]; close: () => void }) {
  const actor = useUserStore((s) => s.user?.id)
  const manage = useUserStore((s) => s.can('account:manage'))
  const rules = useQuery({
    ...readRetry,
    queryKey: ['invoice-rules', actor],
    queryFn: async () => (await api.get<Rule[]>(path + '/rules')).data,
  })
  const [seller, setSeller] = useState('')
  const [keyword, setKeyword] = useState('')
  const [id, setId] = useState('')
  const [sources, setSources] = useState<Source[]>([])
  const [notice, setNotice] = useState('')
  const template = catalog.templates.find((t) => t.id === id)
  const matched = items.filter(
    (i) =>
      clean(i.fields.seller_tax_id) === clean(seller) &&
      clean(keyword) &&
      clean(i.fields.summary)?.includes(clean(keyword)!),
  )
  const mutation = useMutation({
    mutationFn: async (rule?: Rule) => {
      setNotice('')
      if (rule) await api.delete(path + '/rules/' + rule.id)
      else
        await api.post(path + '/rules', {
          seller_tax_id: seller.trim(),
          keyword: keyword.trim(),
          template_id: id,
          amount_sources: sources,
        })
      setNotice((rule ? '已停用' : '已添加') + '企业规则。已分析票据需重新核对后才会更新。')
      if (!rule) {
        setSeller('')
        setKeyword('')
        setId('')
        setSources([])
      }
      await rules.refetch()
    },
  })

  return (
    <Panel
      title="企业制单规则"
      onClose={close}
      busy={mutation.isPending}
      error={mutation.error ? errorText(mutation.error) : ''}
    >
      <p className="text-muted-foreground">按销售方税号和项目关键词匹配。多条规则同时适用时由会计核对。</p>
      {notice && (
        <p role="status" className="text-blue-700">
          {notice}
        </p>
      )}
      {manage && (
        <div className="space-y-3 rounded-lg border bg-slate-50 p-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label>
              销售方税号
              <input className={input} maxLength={20} value={seller} onChange={(e) => setSeller(e.target.value)} />
            </label>
            <label>
              项目关键词
              <input
                className={input}
                maxLength={100}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </label>
            <TemplateField
              templates={catalog.templates.filter((t) => [2, 3].includes(t.entries.length))}
              value={id}
              onChange={(tid) => {
                setId(tid)
                setSources(catalog.templates.find((t) => t.id === tid)?.entries.map(() => 'total_amount') ?? [])
              }}
            />
            <Link className={link + ' self-end pb-2'} to="/vouchers/templates/new">
              新建凭证模板
            </Link>
          </div>
          {template?.entries.map((line, i) => {
            const account = catalog.accounts.find((a) => a.id === line.account_id)
            return (
              <label key={i} className="grid grid-cols-2 items-center gap-3">
                {line.dc_side === 'debit' ? '借' : '贷'} {account?.code} {account?.name || '科目不可用'}
                <select
                  className={input}
                  value={sources[i]}
                  disabled={line.dc_side === 'credit'}
                  onChange={(e) => setSources(sources.map((s, k) => (i === k ? (e.target.value as Source) : s)))}
                >
                  <option value="total_amount">价税合计</option>
                  <option value="amount">不含税金额</option>
                  <option value="tax_amount">税额</option>
                </select>
              </label>
            )
          })}
          {items.length > 0 && (
            <details>
              <summary>本批可能匹配 {matched.length} 张</summary>
              {matched.map((i) => (
                <p key={i.id}>
                  {i.file_name} · {i.fields.summary}
                </p>
              ))}
            </details>
          )}
          <button
            className={primary}
            disabled={!seller.trim() || !keyword.trim() || !template}
            onClick={() => mutation.mutate(undefined)}
          >
            保存为企业规则
          </button>
        </div>
      )}
      <h4 className="font-semibold">已启用的规则</h4>
      {rules.isError ? (
        <p role="alert">{errorText(rules.error)}</p>
      ) : (
        rules.data?.length === 0 && <p>暂无企业规则</p>
      )}
      {rules.data?.map((r) => (
        <div key={r.id} className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
          <div>
            <strong>{r.keyword}</strong> {r.seller_tax_id}
            <p className="mt-1 text-muted-foreground">
              {catalog.templates.find((t) => t.id === r.template_id)?.name ?? '模板不可用'} ·{' '}
              {r.amount_sources.map((s) => labels[s]).join(' / ')}
            </p>
          </div>
          {manage && (
            <button
              className={button}
              onClick={() => {
                if (window.confirm('确认停用此企业规则？')) mutation.mutate(r)
              }}
            >
              停用规则
            </button>
          )}
        </div>
      ))}
    </Panel>
  )
}
