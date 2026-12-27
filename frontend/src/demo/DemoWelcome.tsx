import { useState } from 'react'
import { ArrowRight, BookOpen, LockKeyhole, UserRound } from 'lucide-react'
import { formalBase } from './mode'
import { createDemoState } from './ledger'
import { startDemo } from './session'

export function DemoWelcome() {
  const [error, setError] = useState('')

  function enter() {
    try {
      startDemo(createDemoState())
      window.location.replace('/dashboard')
    } catch (error) {
      setError(error instanceof Error ? error.message : '无法开启体验，请刷新重试。')
    }
  }

  return (
    <main className="grid min-h-dvh place-items-center bg-[#edf3f1] px-5 py-10 text-[#153d3b]"
      style={{ backgroundImage: 'linear-gradient(#224f4710 1px, transparent 1px), linear-gradient(90deg, #224f4710 1px, transparent 1px)', backgroundSize: '34px 34px' }}>
      <section aria-labelledby="demo-title"
        className="w-full max-w-[418px] overflow-hidden rounded-2xl border border-[#cbdcd8] bg-white shadow-[0_20px_60px_-22px_#16363135]">
        <div className="flex items-center gap-3 bg-[#113f3c] px-7 py-5 text-white sm:px-9">
          <BookOpen size={25} strokeWidth={1.6} className="text-[#9dddc1]" />
          <span className="text-lg font-semibold tracking-tight">Core Accounting</span>
        </div>
        <div className="px-7 py-8 sm:px-9">
          <h1 id="demo-title" className="text-2xl font-semibold tracking-tight">在线体验</h1>
          <p className="mt-2 text-sm text-slate-600">已准备好半年的示例账套，无需注册。</p>
          <dl className="my-6 divide-y divide-[#dce7e4] rounded-lg border border-[#dce7e4] bg-[#f6f9f8] px-4">
            <div className="flex items-center justify-between py-3.5">
              <dt className="flex items-center gap-2.5 text-slate-600"><UserRound size={16} />演示账号</dt>
              <dd className="font-mono font-medium">demo</dd>
            </div>
            <div className="flex items-center justify-between py-3.5">
              <dt className="flex items-center gap-2.5 text-slate-600"><LockKeyhole size={16} />演示密码</dt>
              <dd className="tracking-widest" aria-label="无需输入密码">••••••••</dd>
            </div>
          </dl>
          {error && <p role="alert" className="mb-3 text-sm text-red-700">{error}</p>}
          <button onClick={enter}
            className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg bg-[#126853] py-3 text-base font-medium text-white transition-colors hover:bg-[#0e5242] focus-visible:outline-2 focus-visible:outline-offset-2">
            立即体验 <ArrowRight size={18} />
          </button>
          <p className="mt-4 text-xs leading-5 text-slate-600">
            操作仅在当前标签页有效，刷新可继续。退出或闲置 30 分钟后清空。请勿输入真实财务信息。
          </p>
        </div>
        <div className="border-t border-[#dce7e4] px-7 py-4 text-center text-sm text-slate-500">
          已有账号？ <a href={formalBase + '/login'} className="font-medium text-[#126853] hover:underline">正式账号登录</a>
        </div>
      </section>
    </main>
  )
}
