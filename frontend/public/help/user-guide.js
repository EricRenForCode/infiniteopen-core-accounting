;(() => {
  const $ = (s) => document.querySelector(s),
    links = [...document.querySelectorAll('aside nav a')],
    q = $('#search'),
    nav = $('#navToggle')
  const elements = links.map((a) => $(a.hash)),
    searchText = elements.map((el) => el.textContent.toLowerCase().replace(/\s/g, ''))
  nav.onclick = () => {
    const show = document.body.classList.toggle('menu')
    nav.setAttribute('aria-expanded', String(show))
    if (show) q.focus()
  }
  function close() {
    document.body.classList.remove('menu')
    nav.setAttribute('aria-expanded', 'false')
  }
  $('#print').onclick = () => {
    document.body.classList.remove('onlyList')
    window.print()
  }
  addEventListener('afterprint', () => document.body.classList.remove('onlyList'))
  q.oninput = () => {
    const text = q.value.toLowerCase().replace(/\s/g, '')
    let count = 0
    links.forEach((a, i) => {
      const keep = searchText[i].includes(text)
      a.hidden = !keep
      if (keep) count++
    })
    document.querySelectorAll('aside .group').forEach((g) => (g.hidden = !g.querySelector('a:not([hidden])')))
    $('#matches').textContent = text ? (count ? '找到 ' + count + ' 节' : '没有匹配的章节，请换个词') : ''
  }
  q.onkeydown = (e) => {
    if (e.key === 'Enter') links.find((a) => !a.hidden)?.click()
  }
  $('#side').addEventListener('click', (e) => {
    if (e.target.closest('a')) close()
  })
  $('main').addEventListener('click', close)
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') close()
  })
  let active = -2
  const current = () => {
    let i = elements.findLastIndex((el) => el.getBoundingClientRect().top < 125)
    if (i === active) return
    active = i
    links.forEach((a, n) => {
      if (n === i) a.setAttribute('aria-current', 'location')
      else a.removeAttribute('aria-current')
    })
    if (i >= 0 && innerWidth > 980 && !q.value) {
      const item = links[i],
        box = item.getBoundingClientRect()
      if (box.bottom > innerHeight || box.top < 94) $('#side').scrollTop += box.top - innerHeight * 0.45
    }
  }
  addEventListener('scroll', current, { passive: true })
  current()
  const viewer = $('#visual')
  for (const button of document.querySelectorAll('button.zoom'))
    button.onclick = () => {
      const orig = button.firstElementChild,
        img = $('dialog img')
      img.src = orig.src
      img.alt = orig.alt
      viewer.showModal()
      viewer.querySelector('div').scrollLeft = 0
    }
  viewer.onclick = (e) => {
    if (e.target === viewer || e.target.id === 'done') viewer.close()
  }
  const checks = [...document.querySelectorAll('.todo input')]
  const tools = document.createElement('div')
  tools.className = 'tools'
  tools.innerHTML =
    '<span aria-live="polite"></span><button type="button" id="checkprint">只打印核对单</button><button type="button" id="clear">清除勾选</button>'
  checks[0].closest('ul').after(tools)
  $('#checkprint').onclick = () => {
    document.body.classList.add('onlyList')
    window.print()
  }
  const progress = () => {
    tools.firstElementChild.textContent =
      '已核对 ' + checks.filter((c) => c.checked).length + ' / ' + checks.length + '　勾选仅在本页有效'
  }
  checks.forEach((c) => (c.onchange = progress))
  tools.lastElementChild.onclick = () => {
    checks.forEach((c) => (c.checked = false))
    progress()
  }
  progress()
})()
