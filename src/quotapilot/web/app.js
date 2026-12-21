const $ = selector => document.querySelector(selector)
const form = $('#form')
const dialog = $('#dialog')
const root = document.documentElement

const palette = $('#palette')
let lang = localStorage.lang === 'en' ? 'en' : 'zh'
root.dataset.theme = localStorage.theme === 'light' ? 'light' : 'dark'
let dashboard, real, demo = false, view = 'home', filter = 'all', radarFeed = 'all', search = '', selected = '', timer
let inFlight = 0, clockTimer, standbyOpen = false
let tokenRange = '7d', tokenSource = 'all'
const openVendors = new Set()
const motion = matchMedia('(prefers-reduced-motion: reduce)')
const t = (zh, en) => lang === 'zh' ? zh : en
const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const icons = {
  tokens:'M3 20h18 M5 16v-5h3v5z M11 16V4h3v12z M17 16V8h3v8z',
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  radar:'M20.5 9a9 9 0 1 1-5.5-5.5 M17 12a5 5 0 1 1-5-5 M12 12l9-9 M11 12a1 1 0 1 0 2 0a1 1 0 1 0-2 0',
  route:'M3 10 21 3l-7 18-3-8z M11 13 21 3',
  mail:'M3 5h18v14H3z M3 6l9 7 9-7',
  moon:'M20.7 14.5A9 9 0 0 1 9.5 3.3a9 9 0 1 0 11.2 11.2Z',
  sun:'M7 12a5 5 0 1 1 10 0 5 5 0 1 1-10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  globe:'M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0 M2 12h20M12 2q-9 10 0 20 9-10 0-20Z',
  refresh:'M21 4v6h-6M3 20v-6h6 M20.5 10a8.7 8.7 0 0 0-16-3 M3.5 14a8.7 8.7 0 0 0 16 3',
  plus:'M5 12h14M12 5v14', close:'M5 5l14 14M19 5 5 19',
  upload:'M4 16v4h16v-4M12 16V3M7 8l5-5 5 5',
  stack:'m12 3 10 5-10 5L2 8z M2 12l10 5 10-5M2 16l10 5 10-5',
  wallet:'M20 8V5H5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h16V8H5a2 2 0 0 1-2-2 M21 12h-6v4h6',
  shield:'M12 2 3 6v6q0 6 9 10 9-4 9-10V6z M8 12l3 3 5-6',
  search:'M3 10a7 7 0 1 0 14 0 7 7 0 1 0-14 0M15 15l6 6',
  settings:'M3 7h5m4 0h9M3 17h10m4 0h4M8 7a2 2 0 1 0 4 0 2 2 0 0 0-4 0M13 17a2 2 0 1 0 4 0 2 2 0 0 0-4 0',
  more:'M5 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M12 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2M19 11a1 1 0 1 0 0 2 1 1 0 1 0 0-2',
  clock:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 7v5l3 2',
  edit:'M4 16 17 3l4 4L8 20l-5 1z M14 6l4 4',
  rocket:'M8 15C10 9 15 3 22 2c0 7-7 13-13 15zM10 10H5l-3 4 6 1m6-1-1 6-4 2-1-5M6 18l-3 3M15 9a1.3 1.3 0 1 0 2.6 0A1.3 1.3 0 1 0 15 9',
  arrow:'M4 12h15m-6-6 6 6-6 6',
  copy:'M8 8h12v13H8zM4 16H3V3h12v1',
  external:'M13 4h7v7m0-7L9 15M9 5H4v15h15v-5',
  pulse:'M2 12h5l3-8 4 16 3-8h5',
  down:'m6 9 6 6 6-6',
  radio:'M3 12a9 9 0 0 1 18 0M7 12a5 5 0 0 1 10 0M12 12v8M9 20h6',
  target:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 1v5M12 18v5M1 12h5M18 12h5M10 12h4',
  return:'M20 5v11H4m5-5-5 5 5 5',
  bolt:'M14 2 4 14h7l-1 8 10-13h-7z'
}
const icon = name => name ? `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>` : ''
const btn = (action, text, symbol='', cls='', id='') =>
  `<button type="button" data-action="${action}" data-id="${esc(id)}" class="${cls}" title="${esc(text)}" aria-label="${esc(text)}">${icon(symbol)}${cls.includes('icon-only') ? '' : esc(text)}</button>`
const kinds = () => ({subscription:t('固定订阅','Subscriptions'), api_cash:t('API 现金','API cash'),
  expiring_grant:t('临期赠金','Grants'), local_guardrail:t('本地轮次','Local rounds')})
const status = key => ({
  healthy:t('健康','Healthy'),stale_unknown:t('待校准','Unknown'),surge_alert:t('紧急冲刺','Surge'),
  surplus:t('富余','Surplus'),tight:t('偏紧','Tight'),renewal_soon:t('即将续费','Renewal due')
})[key]
const pill = key => `<span class="pill ${key}">${status(key)}</span>`
const unit = u => u === 'rounds' ? t('轮','rounds') : esc(u)
const num = n => n == null ? '—' : Number(n).toLocaleString(lang,{maximumFractionDigits:12})
const stamp = (date, full=false) => !date ? t('暂无记录','No data') :
  new Date(date).toLocaleString(lang === 'zh'?'zh-CN':'en-GB',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',...(full ? {year:'numeric'} : {})})

const pad = n => String(n).padStart(2, '0')
const bjTime = ms => new Date(ms + 8 * 3600000).toISOString()
const secondsLeft = date => Math.max(0, Math.round((Date.parse(date) - Date.now()) / 1000))
function duration(seconds) {
  if (!seconds) return t('已到期','Due')
  const days = Math.floor(seconds / 86400)
  return (days ? days+'d ' : '') + [Math.floor(seconds/3600)%24, Math.floor(seconds/60)%60, seconds%60].map(pad).join(':')
}
const countdown = date => `<time data-date="${esc(date)}" title="${stamp(date,true)} CST">${duration(secondsLeft(date))}</time>`
function tick() {
  const clock = $('#clock')
  if (clock) {
    const now = bjTime(Date.now())
    if (clock.classList.contains('clock-sub')) {
      clock.textContent = `${now.slice(5,10).replace('-','/')} ${now.slice(11,19)} CST`
    } else {
      const date = now.slice(0,10).replaceAll('-','.')
      clock.innerHTML = `<small>${date} · </small><b>${now.slice(11,19)}</b><small> CST</small>`
    }
    clock.dateTime = now.slice(0,19)+'+08:00'
  }
  for (const node of document.querySelectorAll('[data-date]')) node.textContent = duration(secondsLeft(node.dataset.date))
}
const source = v => ({manual:t('手动校准','Manual'),assistant:t('助手汇报','Assistant'),
  manual_and_assistant:t('手动 / 助手','Manual / assistant')})[v] || esc(v)
const dot = '<i class="dot"></i>'
const crosshairs = '<i class="corners" aria-hidden="true"></i>'
const poolName = id => esc(dashboard.pools.find(p=>p.id===id)?.name || id)
const ledgers = () => [t('订阅额度','Subscriptions'),t('API 资金','API balances'),t('本地安全阀','Local limits')]
const accents = ['ice','ion','mint']
const clamp = n => Math.max(0,Math.min(100,n))
function polar(r, angle, center) {
  const a = angle * Math.PI / 180
  return [center + r * Math.sin(a), center - r * Math.cos(a)]
}
function ticks(center, radius, count, interval, angle=360, start=0) {
  return Array.from({length:count},(_,i)=>{
    const a = start + i * angle / count
    return `M${polar(radius,a,center)}L${polar(radius-(i%interval?3:7),a,center)}`
  }).join('')
}

function vendorFamily(text) {
  const s = String(text || '').toLowerCase()
  if (s.includes('codex') || s.includes('openai')) return 'codex'
  if (s.includes('antigravity') || s.includes('gemini') || s.includes('google')) return 'antigravity'
  if (s.includes('grok')) return 'grok'
  if (s.includes('claude') || s.includes('anthropic')) return 'claude'
  if (s.includes('deepseek')) return 'deepseek'
  return s
}

function upcomingRadarEvents() {
  const list = []
  const seen = new Set()
  for (const ev of (dashboard.radar?.events || [])) {
    if (!ev?.at || secondsLeft(ev.at) <= 0) continue
    const key = ev.id || `${ev.provider}:${ev.at}`
    if (seen.has(key)) continue
    seen.add(key)
    list.push({...ev, source: ev.source || 'aihot'})
  }
  for (const al of (dashboard.alerts || [])) {
    if (!al?.at || secondsLeft(al.at) <= 0 || al.source === 'window') continue
    const key = al.id || `${al.provider}:${al.at}`
    if (seen.has(key)) continue
    seen.add(key)
    list.push(al)
  }
  return list.sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
}

function radarEventsForPool(p) {
  if (!p || p.kind === 'local_guardrail') return []
  const fam = vendorFamily(p.id + ' ' + p.name)
  return upcomingRadarEvents().filter(ev => {
    if (ev.provider === p.id) return true
    if (p.kind !== 'subscription') return false
    const evFam = vendorFamily(ev.provider || ev.feed || ev.title)
    return evFam && evFam === fam
  })
}

// 三条轨道分别编码各账本的有效读数覆盖率，余额、轮次和订阅比例互不相加。
function core(books) {
  const rings = books.map((book,i)=>{
    const r = 121 - 12*i
    const ratio = book.count ? (book.count-book.unknown)/book.count : 0
    const start = [32,156,273][i], arc = ratio * 330
    const [x,y] = polar(r,start+arc,150)
    return `<g class="${accents[i]}">
      <circle cx="150" cy="150" r="${r}" opacity=".16" stroke-width="5"/>
      <circle cx="150" cy="150" r="${r}" pathLength="360" stroke-width="${i===0?5:3.5}"
        transform="rotate(${start-90} 150 150)" stroke-dasharray="${arc} 360" class="glow"/>
      ${ratio?`<circle cx="${x}" cy="${y}" r="3.7" fill="white" stroke-width="2" class="glow"/>`:''}
      <circle cx="150" cy="150" r="${r-5}" stroke-dasharray="1 4" opacity=".45"/>
    </g>`
  }).join('')
  const nextAlert = upcomingRadarEvents()[0]
  const alertLabel = nextAlert && nextAlert.source === 'manual'
    ? t('⚡ 距重置卡到期','⚡ RESET CARD DUE')
    : t('⚡ 距官方重置','⚡ NEXT OFFICIAL RESET')
  const centerBody = nextAlert
    ? `${pill(dashboard.status)}
      <span class="core-label">${alertLabel}</span>
      <div class="core-countdown">${countdown(nextAlert.at)}</div>
      <span class="core-event" title="${esc(nextAlert.title)}">${esc(nextAlert.feed || poolName(nextAlert.provider))}</span>
      <time id="clock" class="clock-sub"></time>`
    : `${pill(dashboard.status)}
      <span class="core-label">${t('北京时间 · CST','BEIJING TIME')}</span>
      <time id="clock"></time>`
  return `<section class="core panel" aria-label="${t('三本账有效读数占比','Current readings per ledger')}">
    ${crosshairs}<div class="reticle">
    <svg class="orbits" viewBox="0 0 300 300" aria-hidden="true" fill="none" stroke="currentColor">
      <circle cx="150" cy="150" r="144" opacity=".18" stroke-dasharray="62 7 8 7"/>
      <path d="${ticks(150,139,120,5)}" opacity=".62"/>
      <path d="M0 150h25m250 0h25M150 0v25m0 250v25" stroke-width="1.5"/>
      <circle cx="150" cy="150" r="85" opacity=".23"/>
      ${rings}
      <path class="orbital-spin" d="M31 79A138 138 0 0 1 103 20M269 221a138 138 0 0 1-72 59" stroke-width="2.5" opacity=".75"/>
    </svg>
    <div class="core-center">${centerBody}</div></div>
    <div class="rail">${ledgers().map((name,i)=>`<span class="${accents[i]}">${dot}${name}</span>`).join('')}</div>
  </section>`
}

function bookArt(i) {
  const discs = Array.from({length:4},(_,j)=>`<g transform="translate(0 ${-j*8})">
    <path d="M23 51v7a26 10 0 0 0 52 0v-7" fill="url(#metal1)"/>
    <ellipse cx="49" cy="51" rx="26" ry="10" fill="url(#metal1)"/></g>`).join('')
  const paths = [
    [19,9,-1].map(y=>`<g transform="translate(0 ${y})"><path d="M15 33 49 15 83 33v6L49 57 15 39Z" fill="url(#metal0)"/>
      <path d="M15 33 49 51 83 33M49 51v6M25 33l24-12 24 12-24 12Z"/></g>`).join(''),
    discs+'<path d="m39 24 10 4 10-4m-10 4v5m-8-4h16m-16 2h16" stroke-width="1.5"/>',
    '<path d="M49 10 76 21v18q-1 20-27 33Q23 59 22 39V21Z" fill="url(#metal2)"/><path d="M49 17 69 26v12q-1 16-20 26Q30 54 29 38V26Z"/><path d="m39 39 7 7 14-15" stroke-width="3"/>'
  ]
  return `<svg class="book-art" viewBox="0 0 98 86" fill="none" stroke="currentColor" aria-hidden="true">
    <defs><linearGradient id="metal${i}" x2="1" y2="1">
    <stop stop-color="currentColor" stop-opacity=".52"/><stop offset=".53" stop-color="currentColor" stop-opacity=".12"/>
    <stop offset="1" stop-color="currentColor" stop-opacity=".38"/></linearGradient></defs>
    <ellipse cx="49" cy="67" rx="44" ry="12" opacity=".4" stroke-dasharray="4 3"/>
    <path d="M7 19h10m-5-5v10M79 60h10m-5-5v10M10 57h7M85 25v6" opacity=".65"/>
    <g stroke-linejoin="round" class="glow">${paths[i]}</g></svg>`
}
function summaries(books) {
  const total = kind => Object.entries(books[1].by_kind[kind]).map(([u,n])=>`${esc(n)} ${unit(u)}`).join(' · ') || '—'
  return books.map((b,i)=>`<section class="panel book ${accents[i]}">
    <h2>${icon(['stack','wallet','shield'][i])}${ledgers()[i]}</h2>
    ${i===1?`<div class="funds"><span>${t('现金','Cash')}</span> ${total('api_cash')}</div>
      <div class="funds"><span>${t('赠金','Grants')}</span> ${total('expiring_grant')}</div>`:
      `<div class="metric"><strong>${pad(b.count)}</strong> ${i?t('个轮次池','limits'):t('个订阅池','pools')}</div>
      <small>${dot}${t('读数有效','Current')} ${b.count-b.unknown} / ${b.count}</small>`}
    ${bookArt(i)}
  </section>`).join('')
}


function chart() {
  const {pools, history} = dashboard
  const p = pools.find(p=>p.id===selected) || pools.find(p=>history[p.id]?.length) || pools[0]
  selected = p?.id || ''
  const rows = Array.isArray(history[selected]) ? history[selected] : []
  const pct = rows.at(-1)?.remaining_pct != null
  const key = pct ? 'remaining_pct' : 'remaining'
  const points = rows.filter(row=>row[key]!=null)
  const values = points.map(r=>Number(r[key]))
  const dates = points.map(r=>Date.parse(r.at))
  const span = dates.at(-1)-dates[0]
  const high = Math.max(...values,0), low = Math.min(...values,high)
  const margin = Math.max((high-low)*.17, pct?2:high*.02, .01)
  const suffix = pct?'%':' '+unit(p?.unit)
  const xy = values.map((v,i)=>[10+780*(span?(dates[i]-dates[0])/span:(i+1)/values.length),
    84-78*(v-low+margin)/(high-low+margin*2)])
  const line = xy.map(([x,y],i)=>`${i?'L':'M'}${x} ${y}`).join(' ')
  const labels = [...new Set([0,1,2,3,4,5].map(i=>Math.round(i*(points.length-1)/5)))].filter(i=>points[i])
  const graph = `<svg class="wave" viewBox="0 0 800 94" preserveAspectRatio="none" role="img" aria-label="${t('剩余趋势','Remaining trend')}">
    <defs><linearGradient id="area" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".35"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>
    <path d="M10 8H790M10 46H790M10 84H790" stroke="currentColor" opacity=".18" stroke-dasharray="3 5"/>
    ${points.length?`<path d="${line}V94H${xy[0][0]}Z" fill="url(#area)"/>
      <path d="${line}" stroke="currentColor" class="glow" stroke-width="2.2" fill="none" stroke-linejoin="round"/>
      ${xy.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="${i===xy.length-1?4:2.3}" stroke="currentColor"
        stroke-width="1.5" fill="var(--ink)" data-point="${i}" class="${i===xy.length-1?'glow':''}"/>`).join('')}`:
      '<path d="M10 46H340l14-5 11 6 8-5 10 10 9-20 9 28 10-16 9 2H790" stroke="currentColor" opacity=".45" fill="none"/>'}
  </svg>`
  $('#trend').innerHTML = `<div class="row chart-head"><h2>${icon('pulse')}${t('余量趋势','Remaining trend')}</h2>
    ${points.length?`<strong>${num(values.at(-1))}${suffix}</strong>`:''}
    <select id="trend-pool" aria-label="${t('选择曲线','Select series')}">${pools.map(pool=>
      `<option value="${esc(pool.id)}" ${selected===pool.id?'selected':''}>${esc(pool.name)}</option>`).join('')}</select></div>
    <div class="plot" ${points.length?'tabindex="0"':''}>${graph}<output hidden></output>
    ${points.length<2?`<span class="baseline">${t('采集两次后显示趋势','Two readings start a trend')}</span>`:''}</div>
    <div class="axis">${labels.map(i=>`<span style="left:${xy[i][0]/8}%">${bjTime(dates[i]).slice(span>=86400000?5:11,16).replace('T',' ')}</span>`).join('')}</div>`
  $('#trend-pool').onchange = e => {
    selected = e.target.value
    chart()
    $('#trend-pool').focus()
  }
  if (!points.length) return
  const plot = $('.plot')
  const nodes = [...plot.querySelectorAll('[data-point]')]
  const tip = plot.querySelector('output')
  let index = nodes.length-1
  function show(i) {
    index = Math.max(0,Math.min(nodes.length-1,i))
    nodes.forEach((node,j)=>node.classList.toggle('lit',index===j))
    const row = points[index]
    tip.innerHTML = `${stamp(row.at)} · <b>${esc(row[key])}${suffix}</b>`
    tip.hidden = false
    const half = Math.ceil(tip.offsetWidth/2)
    tip.style.left = `clamp(${half}px,${xy[index][0]/8}%,calc(100% - ${half}px))`
  }
  plot.onpointermove = plot.onpointerdown = e => {
    const rect = plot.getBoundingClientRect()
    const x = (e.clientX-rect.left)*800/rect.width
    const distance = i => Math.abs(xy[i][0]-x)
    show(nodes.reduce((a,node,i)=>distance(i)<distance(a)?i:a,0))
  }
  plot.onfocus = ()=>show(index)
  plot.onblur = plot.onpointerleave = ()=>{tip.hidden=true; nodes[index].classList.remove('lit')}
  plot.onkeydown = e => {
    if (['ArrowLeft','ArrowRight'].includes(e.key)) {
      e.preventDefault()
      show(index+(e.key==='ArrowLeft'?-1:1))
    }
  }
}

function brandMark(text) {
  if (text.includes('antigravity') || text.includes('agy')) return { color: '#ffffff', src: '/icons/antigravity.svg' }
  if (text.includes('claude')) return { color: '#fff7f2', src: '/icons/claude.svg' }
  if (text.includes('deepseek')) return { color: '#eef3ff', src: '/icons/deepseek.svg' }
  if (text.includes('grok')) return { color: '#0d1017', src: '/icons/grok.svg' }
  if (text.includes('codex') || text.includes('openai') || text.includes('chatgpt') || text.includes('gpt')) {
    return { color: '#101622', src: '/icons/openai.svg' }
  }
  if (text.includes('gemini') && !text.includes('developer')) return { color: '#0f172a', src: '/icons/gemini.svg' }
  if (text.includes('google')) return { color: '#ffffff', src: '/icons/google.svg' }
  return null
}

function avatar(p) {
  const text = `${p.name} ${p.id} ${p.source||''}`.toLowerCase()
  const brand = brandMark(text)
  const body = brand
    ? `<span class="avatar" style="background:${brand.color}"><img src="${brand.src}" alt="" loading="lazy"></span>`
    : `<span class="avatar" style="background:#52617e">${esc(p.name[0])}</span>`
  if (p.kind === 'local_guardrail') {
    return `<span class="avatar-wrap">${body}<span class="guard-badge" title="${t('本地自动轮次安全阀','Local guardrail')}">${icon('shield')}</span></span>`
  }
  return body
}

function gauge(p,i) {
  const standby = p.status === 'stale_unknown'
  if (standby) return `<div class="standby"><span>${icon('radar')}</span><small>SIGNAL STANDBY</small></div>`
  if (p.remaining_pct == null) return `<div class="balance">
    <small>${t('可用余额','Balance')} · ${unit(p.unit)}</small><strong>${esc(p.remaining??'—')}</strong>
    <div class="energy" title="${t('未配置额度上限','No specified limit')}"></div></div>`
  const pct = clamp(p.remaining_pct)
  const elapsed = clamp(p.elapsed_pct)
  const [x,y] = polar(43, -140 + elapsed*2.8,64)
  const [endX,endY] = polar(53, -140 + pct*2.8,64)
  return `<div class="gauge" title="${t('已用','Used')} ${num(p.used_pct)}% · ${t('账期已过','Elapsed')} ${num(p.elapsed_pct)}%">
    <svg viewBox="0 0 128 128" aria-hidden="true" fill="none" stroke="currentColor">
      <defs><linearGradient id="fuel${i}" x2=".65" y2="1">
        <stop stop-color="currentColor" stop-opacity=".54"/><stop offset=".75" stop-color="currentColor"/><stop offset="1" stop-color="var(--ink)"/>
      </linearGradient></defs>
      <circle cx="64" cy="64" r="53" pathLength="360" transform="rotate(130 64 64)" stroke-width="7" stroke-dasharray="280 360" stroke-linecap="round" opacity=".15"/>
      ${pct?`<circle cx="64" cy="64" r="53" pathLength="360" transform="rotate(130 64 64)"
        stroke-width="7" stroke="url(#fuel${i})" stroke-dasharray="${pct*2.8} 360" stroke-linecap="round" class="glow"/>
        <circle cx="${endX}" cy="${endY}" r="2.7" fill="white" class="glow"/>`:''}
      <path d="${ticks(64,46,56,7,280,-140)}" stroke-width="1.5" opacity=".56"/>
      ${p.elapsed_pct!=null?`<circle cx="${x}" cy="${y}" r="3" fill="var(--ink)" class="glow"/>`:''}
    </svg>
    <strong>${num(Math.round(pct*10)/10)}<small>%</small></strong>
    <span>${p.unit==='%'?t('剩余','LEFT'):`${num(p.remaining)} / ${num(p.limit)} ${unit(p.unit)}`}</span>
  </div>`
}
function pace(p) {
  if (p.dispatch_blocked) return esc(p.advice?.[lang])
  if (p.status==='stale_unknown') return `${t('刷新来源或快速校准','Refresh or calibrate')} ${p.error && p.error!=='unobserved'?'· '+esc(p.error):''}`
  const used = p.used_pct, elapsed = p.elapsed_pct
  if (used == null || !elapsed || !p.deadline) return esc(p.advice?.[lang] || t('按需使用','Use as needed'))
  const ratio = used/elapsed
  if (ratio>1.04 && elapsed<100) {
    const hours = (1-1/ratio)*secondsLeft(p.deadline)/36/(100-elapsed)
    return t(`按当前速率预计提前 ${num(+hours.toFixed(1))}h 耗尽`,`At this pace, empty ${num(+hours.toFixed(1))}h early`)
  }
  if (ratio<.96) return t(`按当前速率期末将富余 ${Math.round(100*(1-ratio))}%`,`Projected ${Math.round(100*(1-ratio))}% left at reset`)
  return t('消耗节奏与账期同步','On pace with this cycle')
}
function card(p,i) {
  const price = p.off_peak, expired = p.expires_at && p.expires_at===p.deadline
  const rEvents = radarEventsForPool(p)
  const rBanner = rEvents.length ? `<button type="button" class="radar-alert-strip" data-action="radar" title="${esc(rEvents[0].title)}">
    ${icon('radio')}<span class="radar-alert-title">${t('即将重置','Reset soon')} · ${esc(rEvents[0].title)}</span>${countdown(rEvents[0].at)}</button>` : ''
  const reset = p.deadline ? `<small>${expired?t('距离到期','Expires in'):(rEvents.length?t('常规周期重置','Regular cycle'):t('距离重置','Resets in'))}</small>${countdown(p.deadline)}` :
    `<small>${p.status==='stale_unknown'?t('等待有效读数','Awaiting signal'):t('重置时间未知','Reset unknown')}</small>`
  const priceTag = price ? `<div class="discount ${price.active?'offpeak':''}">
    <b>${price.active?icon('bolt')+'50% OFF-PEAK':t('常规时段','Standard')}</b> ${countdown(price.next_at)}</div>`:''
  const creditTag = p.reset_credits ? `<div class="credit-pill">${icon('bolt')}${t('重置卡','Reset pass')} ×${esc(p.reset_credits)}</div>` : ''
  const guardNote = p.kind === 'local_guardrail' ? `<small class="guard-note">${t('夜间自动派单熔断上限 · 防超额护栏','Overnight auto-dispatch safety cap')}</small>` : ''
  return `<article class="card panel ${p.status}${rEvents.length?' has-radar':''}" data-pool="${esc(p.id)}">
    ${crosshairs}<div class="card-head">${avatar(p)}<div class="card-name">
      <h3 title="${esc(p.name)}">${esc(p.name)}</h3>
      <div class="caption">${kinds()[p.kind]}${p.window_hours?' · '+esc(p.window_hours)+'h':''}</div></div>
      ${pill(p.status)}${btn('edit',t('编辑工具','Edit tool'),'more','icon-only',p.id)}</div>
    ${rBanner}
    <div class="readout">${gauge(p,i)}
      <div class="facts">${priceTag}${creditTag}${reset}
        <p>${pace(p)}</p>
        ${tokenChip(p)}
        ${guardNote}
        ${p.renewal_at?`<small>${t('续费','Renewal')} · ${stamp(p.renewal_at)}</small>`:''}
        ${Number(p.held)>0?`<small>${t('在途','Held')} ${num(p.held)} ${unit(p.unit)}</small>`:''}
        ${p.remaining_pct!=null && p.unit!=='%' && p.unit!=='rounds'?`<b>${esc(p.remaining)} ${unit(p.unit)}</b>`:''}
      </div></div>
    <div class="card-foot"><span title="${stamp(p.updated_at,true)}">${dot}${source(p.source)} · ${stamp(p.updated_at)}</span>
      ${p.usage_only?t('只读查询','Read only'):btn('calibrate',t('校准','Calibrate'),'target','link',p.id)}</div>
  </article>`
}

function guardStrip(p) {
  const pct = p.remaining_pct != null ? clamp(p.remaining_pct) : 0
  return `<article class="guard-strip panel ${p.status}" data-pool="${esc(p.id)}">
    ${avatar(p)}
    <div class="guard-main">
      <div class="guard-top">
        <strong title="${esc(p.name)}">${esc(p.name)}</strong>
        <span class="guard-val">${num(p.remaining)} / ${num(p.limit)} ${unit(p.unit)}</span>
      </div>
      <div class="meter-track"><i class="meter-fill" style="width:${pct}%"></i></div>
      <div class="guard-meta">
        <span>${t('夜间自动派单熔断上限','Overnight safety cap')}</span>
        ${p.deadline ? `<span>${t('重置','Reset')} ${countdown(p.deadline)}</span>` : ''}
      </div>
    </div>
    <div class="guard-ops">${btn('calibrate',t('校准','Calibrate'),'target','link',p.id)}${btn('edit',t('编辑工具','Edit tool'),'more','icon-only',p.id)}</div>
  </article>`
}

function standbyRow(p) {
  const hint = p.usage_only ? (p.error==='agy_disabled' ? t('未开启只读查询','Read-only query disabled') :
    t('请检查 agy 登录状态并刷新','Check agy sign-in and refresh')) :
    (p.error && p.error!=='unobserved' ? esc(p.error) : t('暂无读数，点击右侧快速校准','No reading yet'))
  return `<article class="standby-row panel stale_unknown" data-pool="${esc(p.id)}">
    ${avatar(p)}
    <div class="standby-info">
      <strong title="${esc(p.name)}">${esc(p.name)}</strong>
      <small>${kinds()[p.kind]} · ${hint}</small>
    </div>
    <div class="standby-ops">${p.usage_only?'':btn('calibrate',t('立即校准','Calibrate'),'target','secondary',p.id)}${btn('edit',t('编辑工具','Edit tool'),'more','icon-only',p.id)}</div>
  </article>`
}

function glanceBar(data) {
  const items = data.filter(p => p.status !== 'stale_unknown' && p.kind !== 'local_guardrail')
  if (!items.length) return ''
  const ordered = [
    ...items.filter(p => p.kind === 'subscription'),
    ...items.filter(p => p.kind !== 'subscription'),
  ]
  const chips = ordered.map(p => {
    const hasRadar = radarEventsForPool(p).length > 0
    const isPct = p.remaining_pct != null
    const pct = isPct ? clamp(p.remaining_pct) : (Number(p.remaining) > 0 ? 100 : 8)
    const val = isPct
      ? `${num(Math.round(pct * 10) / 10)}%`
      : (p.unit === 'CNY' ? `¥${esc(p.remaining)}` : p.unit === 'USD' ? `$${esc(p.remaining)}` : `${esc(p.remaining)} ${unit(p.unit)}`)
    return `<button type="button" class="glance-item ${p.status}${hasRadar?' has-radar':''}" data-action="focus-pool" data-id="${esc(p.id)}" title="${esc(p.name)}">
      <div class="glance-top">
        <span class="glance-head">${avatar(p)}<span class="glance-name">${esc(p.name)}</span>${hasRadar?`<span class="glance-bolt" title="${t('官方即将重置','Upcoming official reset')}">${icon('bolt')}</span>`:''}</span>
        <strong class="glance-val">${val}</strong>
      </div>
      <div class="meter-track"><i class="meter-fill" style="width:${pct}%"></i></div>
    </button>`
  }).join('')
  return `<section class="glance-bar panel" aria-label="${t('主力 AI 剩余额度速览','Active AI quota at a glance')}">
    <div class="glance-title">${icon('pulse')}<span>${t('一眼速览 · 各家 AI 剩余额度','AT A GLANCE · ACTIVE AI QUOTA')}</span>
      <small>${t('点击任意平台直达卡片','Click any item to jump to card')}</small></div>
    <div class="glance-grid">${chips}</div>
  </section>`
}

function renderPools() {
  const data = dashboard.pools
  $('#filters').innerHTML = Object.entries({all:t('全部','All'),...kinds()}).map(([key,name]) =>
    `<button data-action="filter" data-id="${key}" class="${filter===key?'active':''}">${name}<span>${data.filter(p=>key==='all'||p.kind===key).length}</span></button>`).join('')
  const pools = data.filter(p=>(filter==='all'||p.kind===filter) && p.name.toLowerCase().includes(search.toLowerCase()))
  const container = $('#pools')
  if (!pools.length) {
    container.innerHTML = `<div class="empty">${t('没有符合条件的额度池','No matching pools')}</div>`
    return
  }
  const isUnobserved = p => p.status === 'stale_unknown' && (!p.updated_at || p.error === 'unobserved')
  const activeSubs = pools.filter(p => p.kind === 'subscription' && !isUnobserved(p))
    .sort((a, b) => vendorFamily(a.id).localeCompare(vendorFamily(b.id)) || (a.window_hours || 999) - (b.window_hours || 999))
  const activeFunds = pools.filter(p => (p.kind === 'api_cash' || p.kind === 'expiring_grant') && !isUnobserved(p))
  const activeGuards = pools.filter(p => p.kind === 'local_guardrail' && !isUnobserved(p))
  const standby = pools.filter(isUnobserved)

  const parts = []
  if (filter === 'all' && !search) {
    parts.push(glanceBar(data))
  }
  if (activeSubs.length) {
    parts.push(`<div class="lane">
      <div class="lane-head"><h2>${icon('stack')}${t('核心 AI 订阅额度','Core AI Subscriptions')}</h2><span class="lane-count">${activeSubs.length}</span></div>
      <div class="grid grid-2">${activeSubs.map((p, i) => card(p, i)).join('')}</div>
    </div>`)
  }
  if (activeFunds.length) {
    parts.push(`<div class="lane">
      <div class="lane-head"><h2>${icon('wallet')}${t('API 现金与赠额','API Balances & Grants')}</h2><span class="lane-count">${activeFunds.length}</span></div>
      <div class="grid grid-2">${activeFunds.map((p, i) => card(p, 100 + i)).join('')}</div>
    </div>`)
  }
  if (activeGuards.length) {
    parts.push(`<div class="lane">
      <div class="lane-head"><h2>${icon('shield')}${t('本地自动轮次安全阀','Local Auto-Dispatch Guardrails')}</h2><span class="lane-count">${activeGuards.length}</span></div>
      <div class="guard-grid">${activeGuards.map(guardStrip).join('')}</div>
    </div>`)
  }
  if (standby.length) {
    const forceOpen = standbyOpen || (filter !== 'all' && !activeSubs.length && !activeFunds.length && !activeGuards.length) || Boolean(search)
    const namesPreview = standby.map(p => esc(p.name)).join(' · ')
    parts.push(`<div class="lane standby-lane">
      <button type="button" class="standby-toggle panel" data-action="toggle-standby" aria-expanded="${forceOpen}">
        ${icon('radio')}<strong>${t('待校准项目','Unconfigured / Standby')} (${standby.length})</strong>
        <span class="standby-preview">${namesPreview}</span>
        <span class="standby-caret">${forceOpen ? t('收起','Collapse') : t('展开校准','Expand')} ${icon('down')}</span>
      </button>
      ${forceOpen ? `<div class="standby-list">${standby.map(standbyRow).join('')}</div>` : ''}
    </div>`)
  }
  container.innerHTML = parts.join('')
}

function home() {
  const {subscriptions,balances,guardrails} = dashboard.ledgers
  const books = [subscriptions,balances,guardrails]
  $('#view').innerHTML = `<div class="deck">${core(books)}
    ${summaries(books)}<section class="panel ice" id="trend"></section></div>
    <section class="tools">
      <div class="row heading"><h1>${t('额度池','Quota pools')}</h1><span class="eyebrow">TELEMETRY</span>
        <div class="actions">${btn('report',t('助手汇报','Import'),'upload','secondary')}
          ${btn('add',t('新增工具','Add tool'),'plus','secondary')}
          ${btn('refresh',t('刷新额度','Refresh'),'refresh','primary')}</div></div>
      <div class="row toolbar"><div id="filters"></div>
        <div id="search"><label>${icon('search')}<input type="search" id="query" placeholder="${t('搜索工具','Search pools')}" value="${esc(search)}"></label>
        ${btn('manage',t('管理','Manage'),'settings','secondary')}</div></div>
    </section><section class="lanes" id="pools"></section>`
  $('#query').oninput = e => {search=e.target.value; renderPools()}
  chart()
  renderPools()
}
function banners() {
  const d = dashboard
  const radarUp = upcomingRadarEvents()
  const alertList = radarUp.length ? radarUp : (d.alerts || [])
  const surgeBanner = alertList.length ? `<div class="surge">${icon('bolt')}<strong>SURGE OVERDRIVE</strong>
    <div class="surge-chips">${alertList.slice(0, 4).map(a => `<span class="surge-chip"><b>${esc(a.feed || poolName(a.provider))}</b> · ${esc(a.title)} ${countdown(a.at)}</span>`).join('')}</div>
    ${btn('radar',t('重置雷达','Reset radar')+' ('+alertList.length+')','arrow')}</div>` : ''
  return (demo?`<div class="sandbox">${icon('rocket')}<strong>DEMO SANDBOX</strong>
    <span>· ${t('演练数据，不影响真实账本','Simulated data. Your ledgers stay untouched.')}</span>
    ${btn('demo',t('退出演练','Exit demo'),'close')}</div>`:'')+
    surgeBanner +
    (!demo && view==='home' && d.pools.every(p=>p.status==='stale_unknown')?`<div class="welcome">
      ${icon('radio')}<span>${t('暂无有效读数。校准一个工具，或用演练数据探索驾驶舱。','Calibrate a pool or explore the cockpit with sample data.')}</span>
      ${btn('demo',t('一键体验','Try demo'),'rocket','secondary')}</div>`:'')
}
function render() {
  const d = dashboard
  root.lang = lang === 'zh' ? 'zh-CN':'en'
  root.dataset.status = d.status
  $('#nav').innerHTML = btn('home',t('监控台','Dashboard'),'grid',view==='home'?'active':'') +
    btn('radar',t('重置雷达','Reset radar'),'radar',view==='radar'?'active':'') +
    btn('recommend',t('调度推荐','Dispatch'),'route') + btn('digest',t('飞书晚报','Digest'),'mail') +
    btn('tokens',t('Token 消耗','Tokens'),'tokens',view==='tokens'?'active':'')
  $('#preferences').innerHTML =
    `<button data-action="command" class="hotkey" aria-label="${t('打开指令舱','Open commands')}">${icon('search')}<kbd>Ctrl K</kbd></button>` +
    btn('demo',demo?t('演练中','Demo on'):t('演练沙盒','Demo'),'rocket','demo-btn') +
    btn('theme',t('切换主题','Switch theme'),root.dataset.theme==='dark'?'sun':'moon','icon-only') +
    btn('lang',t('EN','中文'),'globe')
  $('#alerts').innerHTML = banners()
  if (view==='home') home()
  else if (view==='tokens') tokens()
  else radar()
  $('#footer').innerHTML = `<span>${dot}${demo?t('演练沙盒 · 仅浏览器内存','Demo · In memory only'):d.external?t('本机运行 · 外部采集已开启','Local · External sources enabled'):d.allow_agy_usage?t('本机运行 · 仅查询 Antigravity','Local · Antigravity only'):t('本机运行 · 离线模式','Local · Offline')}</span>
    <span>${view==='tokens'?t('按北京时间统计 · UTC+8','Beijing time · UTC+8'):t('外环为剩余额度，内环光点为账期进度','Outer arc shows remaining quota · Inner marker shows elapsed time')}</span>
    <span>${t('上次刷新','Refreshed')} · ${stamp(d.refreshed_at)}</span>`
  clearInterval(clockTimer)
  tick()
  clockTimer = setInterval(tick,1000)
}


const tokenColors = {codex:'#42def7',antigravity:'#b592ff',grok:'#41e6b1',dsh:'#ffab64'}
const compact = new Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1})
const tok = n => n == null ? '—' : compact.format(n)
const tokenValue = n => `<span title="${num(n)}">${tok(n)}</span>`
const tokenDot = id => `<i class="dot" style="color:${tokenColors[id]}"></i>`
const tokenOrigins = () => ({desktop:t('桌面客户端','Desktop'),cli:'CLI',unknown:t('未知','Unknown')})

function tokenChip(pool) {
  const today = dashboard.token_usage_today
  if (!today?.enabled || pool.kind!=='subscription') return ''
  const text = `${pool.id} ${pool.name} ${pool.source||''}`.toLowerCase()
  const family = vendorFamily(text)
  const id = family==='deepseek' || text.includes('dsh') ? 'dsh' :
    text.includes('agy') ? 'antigravity' : text.includes('chatgpt') ? 'codex' : family
  if (!Object.hasOwn(tokenColors,id)) return ''
  const value = today.by_vendor?.[id]
  if (value == null) return ''
  return `<button class="token-chip" data-action="tokens" data-id="${esc(id)}" title="${num(value)} tokens">
    ${icon('tokens')}${t('今日','Today')} ${tok(value)} tok</button>`
}

function tokenKpis({totals, vendors}) {
  const known = vendors.filter(v=>v.total!=null).length
  const metric = (title,value,sub,symbol,color)=>`<article class="panel token-kpi" style="--accent:var(--${color})">
    <div class="row">${title}${icon(symbol)}</div><strong>${known?value:'—'}</strong><small>${sub}</small></article>`
  const pct = totals.cache_hit_pct == null ? '—' : num(totals.cache_hit_pct)+'%'
  return `<div class="token-kpis">
    ${metric(t('Token 总量','Total tokens'),tokenValue(totals.total),
      t('缓存写入','Cache writes')+' · '+tokenValue(known?totals.cache_write:null),'stack','ice')}
    ${metric(t('输入','Input'),tokenValue(totals.input),t('缓存命中率','Cache hit rate')+' · '+pct,'target','ion')}
    ${metric(t('输出','Output'),tokenValue(totals.output),
      t('其中推理','Reasoning')+' · '+tokenValue(known?totals.reasoning:null),'route','mint')}
    ${metric(t('活跃来源','Active sources'),totals.active_vendors+' / 4',
      t(`${known} 个来源有数据`,`${known} source${known===1?'':'s'} reporting`),'radio','gold')}
  </div>`
}

function tokenChart({series, vendors, granularity, daily_only}) {
  const hourly = granularity==='hour'
  const peak = series.reduce((max,p)=>Math.max(max,p.total),0)
  const step = 10 ** Math.floor(Math.log10(peak || 1))
  const ceiling = Math.ceil(peak/step) * step
  const width = 100 / (series.length||1)
  const stride = Math.max(1, Math.ceil(series.length / (hourly?24:12)))
  const grid = [0,1,2,3,4].map(i=>`<line x2="100%" y1="${18+45*i}" y2="${18+45*i}"/>
    <text x="-10" y="${22+45*i}" text-anchor="end">${tok(ceiling*(4-i)/4)}</text>`).join('')
  const bars = series.map((p,i)=>{
    const label = hourly?p.bucket+':00':p.bucket
    const title = [label+' · '+num(p.total),...vendors.map(v=>v.label+' '+num(p.by_vendor[v.id]))].join('\n')
    let y = 198
    const segments = vendors.map(v=>{
      const n = p.by_vendor[v.id]
      if (!n) return ''
      const h = n / ceiling * 180
      y -= h
      return `<rect x="${(i+.18)*width}%" y="${y}" width="${.64*width}%" height="${h}" fill="${tokenColors[v.id]}">
        <title>${esc(label)} · ${esc(v.label)} · ${num(n)}</title></rect>`
    }).join('')
    const axis = hourly?p.bucket:p.bucket.slice(5)
    return `<g class="token-bar"><title>${esc(title)}</title>
      <rect class="token-hit" x="${i*width}%" y="12" width="${width}%" height="186"/>${segments}
      ${i%stride?'':`<text class="${i%(stride*3)?'token-minor':''}" x="${(i+.5)*width}%" y="221" text-anchor="middle">${esc(axis)}</text>`}
    </g>`
  }).join('')
  const heading = hourly?t('每小时消耗','Hourly usage'):t('每日消耗','Daily usage')
  const empty = daily_only?t('仅有按日归档的记录','Only daily records available'):
    t('当前筛选条件下暂无消耗记录','No usage for these filters')
  return `<section class="panel token-chart">
    <div class="row"><h2>${icon('tokens')}${heading}<small>UTC+8</small></h2>
      <div class="token-legend">${vendors.map(v=>`<span>${tokenDot(v.id)}${esc(v.label)} ${tokenValue(v.total)}</span>`).join('')}</div>
    </div>
    ${peak?`<div class="token-scroll"><div class="token-plot" style="min-width:${series.length*9}px">
      <svg width="100%" height="235" role="img" aria-label="${heading}">${grid}${bars}</svg>
    </div></div>`:`<div class="empty">${empty}</div>`}
    ${daily_only?`<small>${t('已计入总量但缺少小时记录','Included in totals without hourly timestamps')} · ${num(daily_only)} tok</small>`:''}
  </section>`
}

function tokenVendor(v) {
  const statuses = {ok:t('正常','OK'),disabled:t('未启用','Disabled'),missing:t('缺失','Missing'),error:t('采集失败','Error')}
  const cached = v.total!=null && v.status!=='ok'
  const errors = {timeout:t('命令超时','Command timed out'),not_found:t('未找到来源','Source not found'),
    invalid_response:t('部分记录无法解析','Could not parse records'),command_failed:t('命令执行失败','Command failed'),
    policy_denied:t('无访问权限','Access denied'),io_error:t('读取失败','Read failed')}
  const split = Object.entries(tokenOrigins()).map(([key,label])=>
    `<span>${label} <b>${tokenValue(v.by_source[key])}</b></span>`).join('')
  const cols = {input:t('输入','Input'),cached_input:t('命中缓存','Cached'),cache_write:t('缓存写入','Cache writes'),
    output:t('输出','Output'),reasoning:t('推理','Reasoning'),total:t('总计','Total')}
  const row = (label,values)=>`<tr><th scope="row">${esc(label)}</th>${Object.entries(cols).map(([k,name])=>
    `<td data-label="${name}">${tokenValue(values[k])}</td>`).join('')}</tr>`
  const table = `<div class="token-scroll"><table><thead><tr><th>${t('模型','Model')}</th>
    ${Object.values(cols).map(label=>`<th>${label}</th>`).join('')}</tr></thead>
    <tbody>${v.models.map(m=>row(m.model==='unknown'?t('未知模型','Unknown model'):m.model,m)).join('')}</tbody>
    <tfoot>${row(t('合计','Total'),v)}</tfoot></table></div>`
  return `<details class="panel token-vendor" data-vendor="${esc(v.id)}" ${openVendors.has(v.id)?'open':''}>
    <summary><div class="token-name">${tokenDot(v.id)}<b>${esc(v.label)}</b>
      <span class="pill ${v.status==='ok'?'mint':v.status==='error'?'tight':'stale_unknown'}">${statuses[v.status]}${cached?t(' · 缓存',' · Cached'):''}</span></div>
      <div class="token-split">${split}</div>
      <small>${t('更新','Updated')} · ${stamp(v.updated_at)}</small>
      <strong>${tokenValue(v.total)}</strong>${icon('down')}</summary>
    ${v.error?`<p class="hint">${errors[v.error]||statuses[v.status]}${cached?t('，仅显示可用记录',' · Showing available records only'):''}</p>`:''}
    ${v.models.length?table:`<p class="hint">${v.total==null?t('暂无可用数据','No data available'):t('该时段暂无模型消耗','No model usage in this window')}</p>`}
  </details>`
}

async function tokens() {
  const ranges = {today:t('今日','Today'),'7d':t('近 7 天','7d'),'30d':t('近 30 天','30d'),all:t('全部','All')}
  const origins = {all:t('全部','All'),desktop:t('桌面客户端','Desktop'),cli:'CLI'}
  const chips = (name,choices,active,label)=>`<div class="token-filter" role="group" aria-label="${label}">
    ${Object.entries(choices).map(([key,text])=>`<button data-action="token-${name}" data-id="${key}" aria-pressed="${key===active}">${text}</button>`).join('')}</div>`
  $('#view').innerHTML = `<div class="row token-tools"><h1>${t('Token 消耗','Tokens')}</h1>
    ${chips('range',ranges,tokenRange,t('时间范围','Time range'))}
    ${chips('source',origins,tokenSource,t('使用端','Origin'))}
    ${btn('refresh',t('刷新','Refresh'),'refresh','primary')}</div>
    <div id="token-report" aria-busy="true"><div class="empty">${t('正在读取本地缓存…','Reading local cache…')}</div></div>`
  const target = $('#token-report')
  try {
    const query = new URLSearchParams({range:tokenRange, source:tokenSource})
    const report = demo?demoTokens(tokenRange,tokenSource):await api('token-usage?'+query)
    if (!target.isConnected) return
    if (!report.enabled) {
      target.innerHTML = `<section class="panel token-notice">${icon('tokens')}
        <h2>${t('尚未启用 Token 消耗统计','Token analytics is disabled')}</h2>
        <p>${t('在本机配置中启用 token_usage 和对应来源，或先体验演练数据。','Enable token_usage and its sources in your local settings, or try the demo.')}</p>
        ${btn('demo',t('体验演练','Try demo'),'rocket','secondary')}</section>`
      return
    }
    target.innerHTML = `${tokenKpis(report)}${tokenChart(report)}
      <div class="row token-breakdown"><h2>${icon('stack')}${t('来源与模型','Sources and models')}</h2>
        <small>${t('上次采集','Last scan')} · ${stamp(report.updated_at,true)}</small></div>
      ${report.vendors.map(tokenVendor).join('')}
      <small>${t('输入含缓存命中，推理计入输出。未知来源仅在「全部」中显示。','Input includes cache hits. Output includes reasoning. Unknown origins appear only under All.')}</small>`
    for (const item of target.querySelectorAll('details')) {
      item.ontoggle = ()=>item.open?openVendors.add(item.dataset.vendor):openVendors.delete(item.dataset.vendor)
    }
  } catch {
    target.innerHTML = `<div class="panel token-notice" role="alert">${t('读取用量失败','Could not load usage')}
      ${btn('token-retry',t('重试','Retry'),'refresh','secondary')}</div>`
  } finally { target.setAttribute('aria-busy','false') }
}

function safeLink(url, text) {
  if (url) {
    try {
      const target = new URL(url)
      if (target.protocol==='https:' && !target.username && !target.password)
        return `<a href="${esc(target.href)}" target="_blank" rel="noopener noreferrer">${esc(text)}${icon('external')}</a>`
    } catch { /* 无效链接仅保留摘要 */ }
  }
  return esc(text)
}

function sonar(contacts) {
  const rings = [6,12,24].map(h=>`<circle cx="180" cy="180" r="${h*6.5}"/>
    <text x="186" y="${176-h*6.5}">${h}h</text>`).join('')
  const points = contacts.map((item,i)=>{
    const h = secondsLeft(item.at)/3600
    const [x,y] = polar(h*6.5,58+i*137.5,180)
    return `<g tabindex="0" role="button" class="contact ${h<=6?'surge_alert':item.source==='aihot'?'ice':'ion'}"
        data-contact="${i}" aria-label="${esc(item.title)} ${stamp(item.at)}" transform="translate(${x} ${y})">
      <circle r="15" fill="transparent" stroke="none"/><circle r="10" class="ping" fill="none"/>
      <circle r="4.2" fill="currentColor" class="glow"/><circle r="1.6" fill="white" stroke="none"/>
    </g>`
  }).join('')
  return `<div class="sonar"><svg viewBox="0 0 360 360" fill="none" stroke="currentColor">
    <defs><linearGradient id="sweep" x1="0" x2=".91" y1="0" y2=".1">
      <stop stop-color="currentColor" stop-opacity="0"/><stop offset="1" stop-color="currentColor" stop-opacity=".42"/>
    </linearGradient></defs>
    <g class="range">${rings}
      <path d="M0 180H360M180 0V360M70 70L290 290M70 290L290 70" stroke-dasharray="3 5"/>
      <path d="${ticks(180,169,120,5)}"/>
      <circle cx="180" cy="180" r="175" stroke-dasharray="100 8 2 8"/>
    </g>
    <g class="scan"><path d="M180 180 48 97A156 156 0 0 1 180 24Z" fill="url(#sweep)" stroke="none"/>
      <path d="M180 180V24" class="glow" stroke-width="2"/></g>
    <circle cx="180" cy="180" r="3" fill="currentColor"/>${points}
  </svg></div>`
}
function radar() {
  const {alerts,cards,radar:r} = dashboard
  const m = r.monitor, feeds = r.feeds || [], missing = `<p class="hint">${t('暂无记录','No records yet')}</p>`
  const fresh = !r.error && r.updated_at && Date.now()-Date.parse(r.updated_at)<=86400000
  const activeFeed = feeds.some(f=>f.label===radarFeed) ? radarFeed : 'all'
  const matchFeed = row => activeFeed==='all' || row.feed===activeFeed
  const future = [...cards,...r.events].filter(a=>secondsLeft(a.at)).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))
  const contacts = [...new Map([...alerts,...future].filter(a=>secondsLeft(a.at)>0 && secondsLeft(a.at)<=86400 &&
    (a.source!=='aihot'||fresh)).map(a=>[a.id,a])).values()]
  const plans = alerts.map((a,i)=>`<div class="entry">
    <div class="row"><b>${esc(a.title)}</b>${countdown(a.at)}</div>
    <small>${poolName(a.provider)} · ${stamp(a.at)} CST</small>
    ${a.plan.length?`<ol>${a.plan.map((task,j)=>`<li><span>P${esc(task.priority)}</span> ${esc(task.title)}
      ${btn('copy-task',t('复制派工口令','Copy task'),'copy','icon-only',i+'-'+j)}</li>`).join('')}</ol>`:
      `<p class="hint">${t('先核实余额、适用资格与重置时间。','Check balance, eligibility and deadline first.')}</p>`}
  </div>`).join('')
  const events = [...future,...cards.filter(a=>!secondsLeft(a.at))].map(a=>`<div class="entry row">
    <div><b>${esc(a.title)}</b><small>${poolName(a.provider)} · ${stamp(a.at,true)} · ${a.source==='aihot'?(a.feed?`AIHOT · ${esc(a.feed)}`:'AIHOT'):t('个人','Personal')}</small></div>
    ${a.source==='aihot'?countdown(a.at):btn('delete',t('删除','Remove'),'close','link',a.id)}</div>`).join('')
  const feedPills = feeds.length ? `<div class="feed-pills">
    <button type="button" class="feed-pill ${activeFeed==='all'?'active':''}" data-action="radar-feed" data-id="all">${t('全部','All')} <span>${feeds.length}</span></button>
    ${feeds.map(f=>{
      const ok = !f.error && f.updated_at
      const cls = f.error ? 'err' : ok ? 'ok' : 'idle'
      const tag = f.latest_on ? ` · ${f.latest_on.slice(5)}` : ''
      return `<button type="button" class="feed-pill ${cls} ${activeFeed===f.label?'active':''}" data-action="radar-feed" data-id="${esc(f.label)}" title="${esc(f.error||f.status)}">${dot}${esc(f.label)}${tag?`<span class="pill-date">${esc(tag)}</span>`:''}</button>`
    }).join('')}
  </div>` : ''
  const recent = r.recent.filter(matchFeed).slice(0, activeFeed==='all'?12:8).map(row=>`<div class="entry">
    <small>${row.feed?`<span class="feed-tag">${esc(row.feed)}</span> `:''}${esc(row.occurred_on||stamp(row.updated_at))} · ${esc(row.label || row.status)}</small>
    <b>${safeLink(row.url,row.title)}</b><p>${esc(row.scope)}</p></div>`).join('')
  const signals = r.signals.filter(matchFeed).slice(0, activeFeed==='all'?6:4).map(row=>`<div class="entry"><small>${row.feed?`<span class="feed-tag">${esc(row.feed)}</span> `:''}${esc(row.author)} · ${stamp(row.published_at)}</small>
    <p>${safeLink(row.url,row.text)}</p></div>`).join('')
  $('#view').innerHTML = `<div class="row heading"><h1>${t('重置雷达','Reset radar')}</h1>
    <span class="eyebrow">RESET RADAR</span><div class="actions">
    ${btn('add-card',t('登记重置卡','Add reset card'),'plus','secondary')}
    ${btn('refresh',t('刷新','Refresh'),'refresh','primary')}</div></div>
    <div class="radar-grid">
      <section class="panel scope ice">${crosshairs}
        <div class="row"><h2>${icon('radar')}${t('24 小时扫描','24-hour sweep')}</h2><small>${pad(contacts.length)} ${t('个信号','signals')}</small></div>
        ${sonar(contacts)}<div id="contact-info" aria-live="polite"></div>
      </section>
      <section class="panel plan surge_alert"><h2>${icon('bolt')}${t('紧急冲刺清单','Surge plan')}</h2>
        ${plans||`<p class="hint">${t('暂无紧急窗口','No urgent windows')}</p>`}</section>
      <section class="panel intel mint"><h2>${icon('pulse')}AIHOT · ${t('监控心跳','Monitor')}</h2>
        <div class="heartbeat ${!fresh||r.outage?'warning':''}">${dot}<b>${esc(r.error||(!fresh?t('信号待机','Standby'):m?.status||t('已更新','Updated')))}</b>
          <span>${t('核验','Verified')} ${stamp(m?.last_verified_at||r.updated_at)}</span></div>
        ${feedPills}
        <div class="row"><span>${t('待确认','Pending')} <b>${m?.pending_count??'—'}</b></span>
          <span>${t('保留窗口','Held windows')} <b>${m?.held_window_count??'—'}</b></span></div>
        ${r.outage?`<p class="warning">${t('服务异常','Outage')}${r.outage.feed?` (${esc(r.outage.feed)})`:''} · ${esc(r.outage.status)} ${stamp(r.outage.started_at)}</p>`:''}
        <h2>${icon('radio')}${t('近期重置','Recent resets')}</h2>${recent||missing}
        <h2>${icon('globe')}${t('官方动态','Official signals')}</h2>${signals||missing}</section>
      <section class="panel schedule ion"><h2>${icon('clock')}${t('个人重置卡与公开预告','Cards and announcements')}</h2>
        ${events||missing}</section>
    </div>`
  function highlight(i) {
    const a = contacts[i]
    $('#contact-info').innerHTML = a ?
      `<b>${esc(a.title)}</b><span>${stamp(a.at)} · ${countdown(a.at)}</span>` :
      t('未来 24 小时暂无信号','No signals within 24 hours')
    document.querySelectorAll('[data-contact]').forEach((node,j)=>node.classList.toggle('lit',j===i))
  }
  for (const node of document.querySelectorAll('[data-contact]'))
    node.onfocus = node.onpointerenter = node.onclick = ()=>highlight(Number(node.dataset.contact))
  highlight(0)
}

let demoStart
function demoTokens(range, source) {
  // 各时间窗口复用同一组小时样本，首页与筛选后的模型、来源、柱形图可相互核对。
  const examples = [
    ['codex','Codex','GPT Codex','GPT Mini',52000],
    ['antigravity','Antigravity','Gemini Pro','Gemini Flash',38000],
    ['grok','Grok','Grok Build','Grok Fast',19500],
    ['dsh','DSH','DeepSeek Chat','DeepSeek Reasoner',13000]
  ]
  const hourly = range==='today', days = {today:1,'7d':7,'30d':30,all:60}[range]
  const now = bjTime(demoStart), hour = Number(now.slice(11,13))
  const metrics = ()=>({total:0,input:0,cached_input:0,cache_write:0,output:0,reasoning:0})
  const record = ()=>({...metrics(), by_source:{desktop:0,cli:0,unknown:0}})
  const totals = metrics(), updated_at = new Date(demoStart).toISOString()
  const vendors = examples.map(([id,label,a,b])=>({id,label,status:'ok',updated_at,...record(),
    models:[a,b].map(model=>({model,...record()}))}))
  const series = Array.from({length:hourly?24:days},(_,i)=>({
    bucket:hourly?pad(i):bjTime(demoStart-(days-i-1)*86400000).slice(0,10),total:0,
    by_vendor:Object.fromEntries(vendors.map(v=>[v.id,0]))
  }))
  for (let d=0; d<days; d++) {
    for (let h=0; h<=(d?23:hour); h++) {
      const point = series[hourly?h:days-d-1]
      vendors.forEach((v,i)=>{
        const seed = (d*41+h*19+i*23)%101
        const origin = i===3?'unknown':seed<[59,83,36][i]?'desktop':'cli'
        if (source!=='all' && source!==origin) return
        const load = (h<7 ? .06 : h<10 ? .47 : h<19 ? 1 : .68) * (1+.35*Math.sin(d*2+i))
        const total = Math.round(examples[i][4]*load*(.32+seed/80))
        const input = Math.round(total*(.78+seed/850)), output = total-input
        const values = {total,input,output,cached_input:Math.round(input*(.48+i*.07)),
          cache_write:Math.round(input*.05),reasoning:Math.round(output*(.18+seed/360))}
        for (const target of [totals,v,v.models[seed%4===1?1:0]]) {
          for (const [key,n] of Object.entries(values)) target[key]+=n
          if (target.by_source) target.by_source[origin]+=total
        }
        point.total+=total
        point.by_vendor[v.id]+=total
      })
    }
  }
  for (const v of vendors) v.models = v.models.filter(m=>m.total)
  totals.active_vendors = vendors.filter(v=>v.total).length
  totals.cache_hit_pct = totals.input?Math.round(1000*totals.cached_input/totals.input)/10:null
  return {enabled:true,updated_at,granularity:hourly?'hour':'day',series,totals,vendors}
}

function scenario() {
  const at = hrs => new Date(demoStart+hrs*3600000).toISOString()
  const money = {active:true,next_at:at(6)}
  const pools = [
    {id:'codex',name:'Codex',status:'surge_alert',remaining_pct:68,window_hours:168,deadline:at(4),surge_window:true,reset_credits:1},
    {id:'grok',name:'Grok Build',status:'surplus',remaining_pct:78,window_hours:168,deadline:at(51),public_only:true},
    {id:'agy',name:'Antigravity',status:'healthy',remaining_pct:64,window_hours:5,deadline:at(3.2)},
    {id:'cash',name:'DeepSeek API',kind:'api_cash',unit:'CNY',remaining:'328.60',off_peak:money,public_only:true},
    {id:'grant',name:'DeepSeek · Grant',kind:'expiring_grant',unit:'CNY',remaining:'86.40',
      off_peak:money,public_only:true,deadline:at(52),expires_at:at(52)},
    {id:'agy-rounds',name:'Antigravity · Daily',kind:'local_guardrail',unit:'rounds',remaining:'2',limit:4},
    {id:'codex-rounds',name:'Codex · Daily',kind:'local_guardrail',unit:'rounds',remaining:'3',limit:6},
  ].map((row,i)=>{
    const p = {kind:'subscription',unit:'%',status:'healthy',updated_at:at(-.035),...row}
    if (p.limit) Object.assign(p,{remaining_pct:100*p.remaining/p.limit,window_hours:24,deadline:at(12)})
    if (p.remaining_pct!=null) {
      p.used_pct = 100-p.remaining_pct
      p.remaining ??= String(p.remaining_pct)
      p.elapsed_pct = 100*(1-(Date.parse(p.deadline)-demoStart)/3600000/p.window_hours)
    }
    p.source = ['Codex CLI','Grok CLI','Antigravity','DeepSeek','DeepSeek','Local','Local'][i]
    return p
  })
  const history = Object.fromEntries(pools.map(p=>{
    const end = Number(p.remaining)
    const trace = [31,30,30,26,25,25,21,21,20,18,18,12,10,10,9,9,7,4,4,3,1,0,0,0]
    return [p.id,trace.map((delta,i)=>{
      const remaining = p.limit ? Math.round(end+(p.limit-end)*delta/31) :
        p.unit==='%' ? Math.min(100,end+delta) : (end+delta*1.6).toFixed(2)
      return {at:at((i-23)*(p.window_hours===5 ? .12 : .5)),remaining,
        remaining_pct:p.limit?remaining*100/p.limit:p.unit==='%'?remaining:null}
    })]
  }))
  const plan = [
    {title:t('复审待合并的核心改动','Review pending core changes'),priority:95},
    {title:t('补齐异常路径回归测试','Cover failure paths'),priority:88},
    {title:t('整理公开接口文档','Update public API docs'),priority:72},
  ]
  const reset = {id:'reset',title:t('Codex 周额度重置','Codex weekly reset'),at:at(4),provider:'codex',source:'aihot'}
  const cards = [
    {id:'grant-card',provider:'grant',title:t('赠金使用提醒','Grant review'),at:at(11),source:'manual'},
    {id:'grok-card',provider:'grok',title:t('Grok 账期复盘','Grok review'),at:at(20),source:'manual'}
  ]
  const usage = demoTokens('today','all')
  return {status:'surge_alert',pools,providers:pools,sources:{},refreshed_at:at(-.035),cards,external:false,
    token_usage_today:{enabled:true,total:usage.totals.total,by_vendor:Object.fromEntries(usage.vendors.map(v=>[v.id,v.total]))},
    ledgers:{subscriptions:{count:3,unknown:0},guardrails:{count:2,unknown:0},
      balances:{count:2,unknown:0,by_kind:{api_cash:{CNY:'328.60'},expiring_grant:{CNY:'86.40'}}}},
    alerts:[{...reset,plan}],history,radar:{
      updated_at:at(-.05),monitor:{status:'Online',last_verified_at:at(-.05),pending_count:1,held_window_count:2},
      feeds:[
        {id:'codex',label:'Codex',provider:'codex',status:'healthy',latest_on:'2026-12-15',updated_at:at(-.05),error:null},
        {id:'antigravity',label:'Antigravity',provider:'antigravity',status:'healthy',latest_on:'2026-12-06',updated_at:at(-.05),error:null},
        {id:'claude',label:'Claude',provider:'claude',status:'healthy',latest_on:'2026-11-11',updated_at:at(-.05),error:null},
        {id:'grok-bot',label:'Grok Bot',provider:'grok',status:'healthy',latest_on:'2026-11-10',updated_at:at(-.05),error:null},
      ],
      events:[{...reset,feed:'Codex'},{id:'beta',provider:'codex',feed:'Codex',title:t('模型限额更新预告','Model limit update'),at:at(16),source:'aihot'}],
      recent:[
        {feed:'Codex',title:t('Codex 周额度已重置','Codex weekly quota reset'),scope:'Pro · Team'},
        {feed:'Antigravity',title:t('Antigravity 短时窗口已刷新','Antigravity window refreshed'),scope:'Google AI Pro'},
        {feed:'Claude',title:t('Claude 限额补偿已到账','Claude capacity credited'),scope:'Pro · Max'},
        {feed:'Grok Bot',title:t('Grok Bot 周额度重置','Grok Bot weekly reset'),scope:'X Premium'},
      ].map((row,i)=>({
          ...row,label:t('已确认','Confirmed'),
          occurred_on:bjTime(Date.parse(at(-24*(i*2+1)))).slice(0,10)})),
      signals:[{feed:'Codex',author:'Demo Ops',published_at:at(-1),
        text:t('四路 AIHOT 监控已同步，请在重置前核对可用额度。','All 4 AIHOT monitors synced. Check remaining quota before reset.')}]
    }}
}


const sandboxNotice = () => t('演练数据仅在内存中，请退出演练后再操作。','Exit the sandbox to change live data.')
async function api(path, body, method) {
  if (demo) throw new Error(sandboxNotice())
  inFlight++
  try {
    const options = body === undefined ? {method:method||'GET'} : {
      method:method||'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}
    const response = await fetch('/api/'+path, options)
    const data = await response.json()
    if (!response.ok) throw new Error(response.status===403 ? t('操作被拒绝，请核对本地策略。','Denied by local policy.') :
      t('操作失败，请检查字段、单位和时间。','Check fields, units and dates.')+' ('+data.error+')')
    return data
  } finally { inFlight-- }
}
function toast(message) {
  clearTimeout(timer)
  if (dialog.open && $('#dialog-status')) {
    const box = $('#dialog-status')
    box.textContent = message
    box.hidden = false
    timer = setTimeout(()=>box.hidden=true, 4500)
    return
  }
  const el = $('#toast')
  el.textContent = message
  el.hidden = false
  timer = setTimeout(()=>el.hidden=true, 4200)
}
function failure(error) {
  if (dialog.open) {
    $('.form-error').hidden = false
    $('.form-error').textContent = error.message
  } else toast(error.message)
}
async function reload() {
  real = dashboard = await api('dashboard')
  render()
}
const pair = (...args) => `<div class="pair">${args.join('')}</div>`
const field = (key,label,type='text',value='',attrs='') =>
  `<label>${label}<input name="${key}" type="${type}" value="${esc(value)}" ${attrs}></label>`
const check = (key,label,checked) =>
  `<label class="switch"><input name="${key}" type="checkbox" ${checked?'checked':''}>${label}</label>`
const select = (key,label,options,value) =>
  `<label>${label}<select name="${key}">${Object.entries(options).map(([id,name])=>`<option value="${esc(id)}" ${value===id?'selected':''}>${esc(name)}</option>`).join('')}</select></label>`
const targets = () => select('provider',t('目标额度池','Target pool'),Object.fromEntries(dashboard.pools.map(p=>[p.id,p.name])))
const localTime = date => date ? new Date(Date.parse(date)+8*3600000).toISOString().slice(0,16) : ''
const when = (key,label,value,required='') => field(key,label+' (UTC+8)','datetime-local',localTime(value),required)
function modal(title,content,submit,onSubmit) {
  form.innerHTML = `<div class="row"><h2 id="dialog-title">${title}</h2>${btn('close',t('关闭','Close'),'close','icon-only')}</div>
    ${content}<div id="dialog-status" class="dialog-status" role="status" hidden></div><div class="form-error" role="alert" hidden></div>
    ${submit ? `<div class="actions">${btn('close',t('取消','Cancel'))}<button class="primary" type="submit">${submit}</button></div>` : ''}`
  form.onsubmit = async event => {
    event.preventDefault()
    if (!onSubmit) return
    const button = form.querySelector('[type=submit]')
    button.disabled=true
    try { await onSubmit(Object.fromEntries(new FormData(form))) }
    catch (error) { failure(error) }
    finally { button.disabled=false }
  }
  if (!dialog.open) dialog.showModal()
  dialog.scrollTop=0
  form.querySelector('input:not([type=checkbox]),textarea')?.focus()
}
async function saved() {
  await reload()
  dialog.close()
  toast(t('已保存','Saved'))
}
function editor(id) {
  const p = dashboard.providers.find(row=>row.id===id) || {}
  const sources = {manual_and_assistant:t('手动 / 助手','Manual / assistant'),...dashboard.sources}
  const options = Object.fromEntries(Object.entries(sources).map(([k,v])=>[k,k==='manual_and_assistant'?v:k+' · '+v]))
  modal(id?t('编辑工具','Edit tool'):t('新增工具','Add tool'),
    field('name',t('工具名称','Tool name'),'text',p.name,'required maxlength="96"') +
    pair(select('kind',t('账本分类','Account'),kinds(),p.kind),field('unit',t('单位（如 %、CNY）','Unit, e.g. %, CNY'),'text',p.unit)) +
    pair(field('limit',t('总额度（可选）','Limit (optional)'),'number',p.limit,'min="0" step="any"'),
      field('window_hours',t('账期小时数','Window hours'),'number',p.window_hours,'min="0" step="any"')) +
    pair(when('expires_at',t('到期','Expiry'),p.expires_at),when('renewal_at',t('续费','Renewal'),p.renewal_at)) +
    select('source',t('数据来源','Source'),options,p.source) +
    pair(field('pool',t('来源池名','Source pool'),'text',p.pool),field('ttl_hours',t('有效小时数','Fresh for (h)'),'number',p.ttl_hours??24,'min="0.01" step="any"')) +
    check('public_only',t('仅允许公开任务','Public tasks only'),p.public_only) +
    check('non_rollover',t('订阅额度不滚存','Subscription expires each cycle'),p.non_rollover!==false) +
    check('enabled',t('启用监控','Enabled'),p.enabled!==false),
    t('保存工具','Save tool'),async values=>{
      for (const k of ['enabled','public_only','non_rollover']) values[k]=Boolean(values[k])
      for (const k of ['window_hours','ttl_hours','limit']) values[k]=values[k]?Number(values[k]):null
      for (const k of ['pool','unit','expires_at','renewal_at']) values[k]=values[k]||null
      if (values.kind==='local_guardrail' && !values.unit) values.unit='rounds'
      if (id) await api('providers/'+id,values,'PATCH')
      else await api('providers',values)
      await saved()
    })
}
function calibrate(id) {
  const p = dashboard.pools.find(x=>x.id===id)
  const money = p.kind !== 'subscription' && p.unit!=='%'
  const key = money ? 'remaining' : 'remaining_pct'
  const suffix = money ? unit(p.unit) : '%'
  const timeKey = p.kind==='expiring_grant'?'expires_at':'reset_at'
  modal(t('快速校准','Calibrate'),
    `<p>${esc(p.name)}</p>` +
    field(key,t('剩余','Remaining')+' ('+suffix+')','number',p[key]??'',`min="0" step="any" required ${money?'':'max="100"'}`) +
    `<input aria-label="${t('余量滑块','Remaining slider')}" type="range" min="0" max="${money?Math.max(Number(p.limit||100), Number(p.remaining||0)):100}" step="${money && p.unit!=='rounds' ? .01 : 1}" value="${esc(p[key]??(money?0:50))}">` +
    when(timeKey,timeKey==='expires_at'?t('到期时间','Expires'):t('重置时间','Reset'),p[timeKey]) +
    `<p class="hint">${t('将记录本次校准时间。下一次成功采集会更新读数。','This updates freshness until the next collection.')}</p>`,
    t('确认校准','Calibrate'),async values=>{
      if (!values[timeKey]) delete values[timeKey]
      await api('providers/'+id+'/calibrate',values)
      await saved()
    })
  const slider = form.querySelector('[type=range]'), value = form.elements[key]
  slider.oninput = slider.onclick = ()=>{value.value=slider.value}
  value.oninput = ()=>{slider.value=value.value}
}
function manage() {
  modal(t('管理工具','Manage tools'),dashboard.providers.map(p=>`<div class="entry row">
    <div>${esc(p.name)}<div class="hint">${p.enabled===false?t('已停用','Disabled'):kinds()[p.kind]}</div></div>
    ${btn('edit',t('编辑','Edit'),'edit','link',p.id)}</div>`).join('')+btn('add',t('新增工具','Add tool'),'plus','secondary'))
}

function previewRanking(values) {
  const recommendations = [], blocked = []
  const cost = Number(values.estimate || 0)
  const targetUnit = values.unit || (cost ? '%' : '')
  for (const p of dashboard.pools) {
    const reasons = []
    if (values.privacy==='private' && p.public_only) reasons.push('private_data')
    if (p.kind==='api_cash' && !values.cash_authorized) reasons.push('cash_unauthorized')
    if (p.kind==='local_guardrail') reasons.push('guardrail_only')
    if (p.status==='tight' || p.status==='stale_unknown') reasons.push(p.status)
    if (targetUnit && p.unit!==targetUnit) reasons.push('unit_mismatch')
    if (p.remaining==null || Number(p.remaining)<cost || Number(p.remaining)===0) reasons.push('insufficient_budget')
    if (reasons.length) blocked.push({id:p.id,reasons})
    else {
      const bonuses = {surge_window:p.surge_window?100:0,surplus:p.status==='surplus'?40:0,
        off_peak:p.off_peak?.active?15:0,non_cash:p.kind!=='api_cash'?20:0}
      recommendations.push({id:p.id,reasons:Object.keys(bonuses).filter(k=>bonuses[k]),
        score:Object.values(bonuses).reduce((a,b)=>a+b,0)})
    }
  }
  return {recommendations:recommendations.sort((a,b)=>b.score-a.score),blocked}
}
function recommend() {
  const unitOptions = {'':t('不限（全池对比）','Any unit'),'%':'% · '+t('订阅比例','Percent'),'CNY':'CNY · '+t('人民币','CNY'),'USD':'USD · '+t('美元','USD')}
  const presets = `<div class="presets">
    <button type="button" class="feed-pill" data-preset="general">${t('通用对比','General')}</button>
    <button type="button" class="feed-pill" data-preset="private">${t('隐私代码审查','Private code')}</button>
    <button type="button" class="feed-pill" data-preset="cash">${t('批量/允许现金','Batch + cash')}</button>
  </div>`
  async function runQuery(values) {
    const req = {
      task_type: values.task_type || 'general',
      privacy: values.privacy || 'public',
      estimate: Number(values.estimate || 0),
      unit: values.unit || null,
      cash_authorized: Boolean(values.cash_authorized),
    }
    const result = demo ? previewRanking(req) : await api('recommend',req)
    const reasons = {private_data:'仅公开数据',cash_unauthorized:'未授权现金',guardrail_only:'仅安全阀',unsupported_task:'任务类型不匹配',
      agy_pair_not_ready:'五小时或周额度不足、未核实',tight:'额度偏紧',stale_unknown:'未校准',unit_mismatch:'单位不同',insufficient_budget:'可用量不足',surge_window:'紧急窗口',
      surplus:'富余',off_peak:'闲时半价',non_cash:'不使用现金',specialized:'任务匹配'}
    function ranked(rows) {
      return rows.map(r=>`<div class="entry"><div class="row"><b>${poolName(r.id)}</b><strong>${r.score??''}</strong></div>
        ${r.score!=null?`<div class="score"><i style="width:${clamp(r.score/1.4)}%"></i></div>`:''}
        ${r.reasons.map(key=>`<span class="tag ${r.score==null?'blocked':''}">${esc(t(reasons[key]||key,key.replaceAll('_',' ')))}</span>`).join('')}</div>`).join('')||`<p class="hint">${t('暂无匹配项','None')}</p>`
    }
    $('#result').innerHTML=`<h3>PAIOS · ${t('优先顺序','Ranked')}</h3>${ranked(result.recommendations)}
      <h3>${t('已拦截','Blocked')}</h3>${ranked(result.blocked)}`
  }
  modal(t('调度推荐（PAIOS 问路）','Dispatch advisor (PAIOS)'),
    presets +
    pair(field('task_type',t('任务类型','Task type'),'text','general','required'),
      select('privacy',t('数据隐私','Privacy'),{public:t('公开','Public'),private:t('私密','Private')}))+
    pair(field('estimate',t('预估用量','Estimate'),'number',0,'min="0" step="any" required'),
      select('unit',t('用量单位','Unit'),unitOptions,''))+
    check('cash_authorized',t('允许推荐付费现金池','Include paid cash pools'),false)+
    `<div class="hint">${t('仅问路，不占额、不执行任务。','Read only. No reservations or execution.')}</div><div id="result"></div>`,
    t('重新查询','Recommend'),async values=>{
      values.cash_authorized = form.elements.cash_authorized.checked
      await runQuery(values)
    })
  form.querySelectorAll('[data-preset]').forEach(btn=>{
    btn.onclick = () => {
      const p = btn.dataset.preset
      if (p === 'general') { form.elements.task_type.value='general'; form.elements.privacy.value='public'; form.elements.estimate.value='0'; form.elements.unit.value=''; form.elements.cash_authorized.checked=false }
      if (p === 'private') { form.elements.task_type.value='coding'; form.elements.privacy.value='private'; form.elements.estimate.value='5'; form.elements.unit.value='%'; form.elements.cash_authorized.checked=false }
      if (p === 'cash') { form.elements.task_type.value='batch'; form.elements.privacy.value='public'; form.elements.estimate.value='0'; form.elements.unit.value=''; form.elements.cash_authorized.checked=true }
      runQuery({
        task_type: form.elements.task_type.value,
        privacy: form.elements.privacy.value,
        estimate: form.elements.estimate.value,
        unit: form.elements.unit.value,
        cash_authorized: form.elements.cash_authorized.checked,
      }).catch(failure)
    }
  })
  runQuery({task_type:'general',privacy:'public',estimate:0,unit:'',cash_authorized:false}).catch(failure)
}

async function digestText() {
  if (!demo) return (await api('digest',{lang}))[0].text
  return ['QuotaPilot · DEMO SANDBOX', t('演练晚报 · 模拟数据','Demo digest · Simulated data'),
    ...dashboard.pools.map(p=>`${p.name}  ${p.remaining} ${p.unit} · ${status(p.status)}`),
    ...dashboard.alerts.map(a=>`${a.title} · ${stamp(a.at,true)} CST`)].join('\n')
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text) }
  catch {
    const input = document.createElement('textarea')
    input.value = text
    const parent = dialog.open ? form : document.body
    parent.append(input)
    input.select()
    const ok = document.execCommand('copy')
    input.remove()
    if (!ok) throw Error(t('剪贴板不可用，请手动复制。','Clipboard unavailable. Copy manually.'))
  }
  if (dialog.open) {
    $('#copied').textContent = t('已复制','Copied')
  } else toast(t('已复制到剪贴板','Copied to clipboard'))
}
async function digest() {
  const text = await digestText()
  modal(t('飞书晚报预览','Lark digest preview'),`<pre class="digest-preview">${esc(text)}</pre>
    <p class="hint">${dashboard.external?t('正式发送使用本地配置的收件人，按日去重。','Uses your configured recipient once per day.'):t('仅预览，真实发送已关闭。','Preview only. Sending is disabled.')}</p>
    <div class="actions"><small id="copied" role="status"></small>${btn('copy-digest',t('复制晚报','Copy digest'),'copy','secondary')}
    ${dashboard.external&&!demo?btn('send',t('发送今日晚报','Send today’s digest'),'mail','primary'):''}</div>`)
}
function navigation(next) {
  $('#toast').hidden = true
  view = next
  search = ''
  filter = 'all'
  render()
  window.scrollTo(0,0)
}
function toggleDemo() {
  if (inFlight) return toast(t('正在读取本地数据，请稍后切换。','Please wait for local requests to finish.'))
  demo = !demo
  if (demo) demoStart = Date.now()
  dashboard = demo ? scenario() : real
  tokenRange = '7d'
  tokenSource = 'all'
  openVendors.clear()
  selected = ''
  $('#toast').hidden = true
  navigation('home')
}
const actions = {
  close:()=>dialog.close(), manage, digest, recommend, calibrate, edit:editor, add:()=>editor(), command,
  home:()=>navigation('home'), radar:()=>navigation('radar'), demo:toggleDemo,
  tokens:id=>{
    if (id) {
      tokenRange = 'today'
      tokenSource = 'all'
      openVendors.add(id)
    }
    navigation('tokens')
  },
  'token-range':id=>{tokenRange=id;return tokens()},
  'token-source':id=>{tokenSource=id;return tokens()},
  'token-retry':()=>tokens(),
  filter:id=>{filter=id;renderPools()},
  'toggle-standby':()=>{standbyOpen=!standbyOpen;renderPools()},
  'focus-pool':id=>{
    const el = document.querySelector(`[data-pool="${CSS.escape(id)}"]`)
    if (!el) return
    el.scrollIntoView({behavior:'smooth',block:'center'})
    el.classList.remove('pulse-focus')
    void el.offsetWidth
    el.classList.add('pulse-focus')
  },
  'radar-feed':id=>{radarFeed=id;radar()},
  theme:()=>{localStorage.theme=root.dataset.theme=root.dataset.theme==='dark'?'light':'dark';render()},
  lang:()=>{
    $('#toast').hidden=true
    localStorage.lang=lang=lang==='zh'?'en':'zh'
    if (demo) dashboard=scenario()
    render()
  },
  report:()=>modal(t('助手汇报','Import report'),targets()+
    `<label>${t('汇报文本或 JSON','Report text or JSON')}<textarea name="report" required maxlength="10000" placeholder="${t('剩余 62%，2 小时 30 分后重置','62% remaining, resets in 2h 30m')}"></textarea></label>`,
    t('导入汇报','Import report'),async values=>{await api('ingest',values);await saved()}),
  refresh:async()=>{
    real = dashboard = await api('refresh',{})
    render()
    toast(t('已刷新，请查看各来源状态。','Updated. Check each source for errors.'))
  },
  'add-card':()=>modal(t('登记重置卡','Add reset card'),targets()+
    field('title',t('预告名称','Event name'),'text','','required maxlength="96"')+
    when('at',t('重置或过期时间','Reset or expiry'),null,'required'),
    t('登记重置卡','Add reset card'),async values=>{await api('reset-cards',values);await saved()}),
  'copy-task':async id=>{
    const [i,j] = id.split('-')
    const a = dashboard.alerts[i]
    const name = dashboard.pools.find(p=>p.id===a.provider)?.name
    await copy(`${demo?'[DEMO SANDBOX] ':''}${name} · ${a.plan[j].title} · ${t('请在重置前完成并汇报结果','Complete before reset and report results')} (${stamp(a.at,true)} CST)`)
  },
  'copy-digest':async()=>copy(dialog.open?$('#form pre').textContent:await digestText()),
  delete:async id=>{
    if (!confirm(t('删除这张重置卡？','Delete this reset card?'))) return
    await api('reset-cards/'+id,undefined,'DELETE')
    await reload()
  },
  send:async()=>{
    if (!confirm(t('确认向已配置的真实飞书通道发送今天的晚报？','Send to the configured live Lark channel?'))) return
    const [result]=await api('digest',{send:true,lang})
    const msg = ({sent:t('已发送至飞书','Sent to Lark'),duplicate:t('今日已发送过，已自动去重（21:30 定时或此前已送达）','Already sent today (deduplicated).'),failed:t('发送失败','Delivery failed')+' · '+(result.error||'error')})[result.status] || result.status
    toast(msg)
  }
}
const restricted = new Set(['calibrate','edit','add','manage','report','refresh','add-card','delete','send'])
async function runAction(action,id) {
  if (!dashboard) return
  if (demo && restricted.has(action)) return toast(sandboxNotice())
  try { await actions[action](id) }
  catch (error) { failure(error) }
}
document.addEventListener('click',async event=>{
  const button = event.target.closest('[data-action]')
  if (!button) return
  button.disabled=true
  try {await runAction(button.dataset.action,button.dataset.id)}
  finally {button.disabled=false}
})


function command() {
  const entries = [
    ['home',t('监控台','Dashboard'),'grid'],['radar',t('重置雷达','Reset radar'),'radar'],
    ['tokens',t('Token 消耗','Tokens'),'tokens'],
    ['recommend',t('调度推荐','Dispatch advisor'),'route'],['digest',t('飞书晚报预览','Digest preview'),'mail'],
    ['refresh',t('刷新额度','Refresh pools'),'refresh'],['demo',demo?t('退出演练','Exit demo'):t('进入演练沙盒','Enter demo sandbox'),'rocket'],
    ['theme',t('切换深浅主题','Switch theme'),'moon'],['lang',t('切换语言 · English','Language · 中文'),'globe'],
    ['copy-digest',t('复制飞书日报','Copy Lark digest'),'copy'],
    ...dashboard.pools.filter(p=>!p.usage_only).map(p=>['calibrate',t('校准','Calibrate')+' · '+p.name,'target',p.id])
  ]
  palette.innerHTML = `<div class="finder">${icon('search')}
    <input role="combobox" aria-controls="commands" aria-expanded="true" autocomplete="off"
      placeholder="${t('搜索指令、工具或视图…','Search commands, tools or views…')}"><kbd>ESC</kbd></div>
    <div id="commands" role="listbox"></div>
    <div class="guide"><span>↑ ↓ ${t('选择','Navigate')}</span><span>↵ ${t('执行','Run')}</span><b>COMMAND PALETTE</b></div>`
  const input = $('#palette input'), list = $('#commands')
  let matches, index
  function choose(i) {
    if (!matches.length) return
    index = (i+matches.length)%matches.length
    Array.from(list.children).forEach((el,j)=>el.setAttribute('aria-selected',String(index===j)))
    input.setAttribute('aria-activedescendant','cmd-'+index)
    list.children[index].scrollIntoView({block:'nearest'})
  }
  function execute(i) {
    if (!matches[i]) return
    const [action,,,id] = matches[i]
    palette.close()
    if (dialog.open) dialog.close()
    runAction(action,id)
  }
  input.oninput = ()=>{
    const terms = input.value.trim().toLowerCase().split(/\s+/)
    matches = entries.filter(([action,label])=>terms.every(word=>(label+' '+action).toLowerCase().includes(word)))
    list.innerHTML = matches.map(([,label,symbol],i)=>`<button role="option" id="cmd-${i}" data-index="${i}" tabindex="-1">
      ${icon(symbol)}${esc(label)}${icon('return')}</button>`).join('')||`<p class="empty">${t('未找到指令','No commands found')}</p>`
    choose(0)
  }
  list.onclick = event=>{
    const node = event.target.closest('[data-index]')
    if (node) execute(+node.dataset.index)
  }
  input.onkeydown = e=>{
    if (e.isComposing || !['ArrowUp','ArrowDown','Enter'].includes(e.key)) return
    e.preventDefault()
    if (e.key==='Enter') execute(index)
    else choose(index+(e.key==='ArrowUp'?-1:1))
  }
  palette.showModal()
  input.oninput()
  input.focus()
}
document.addEventListener('keydown',e=>{
  if (dashboard && (e.ctrlKey || e.metaKey) && e.key.toLowerCase()==='k') {
    e.preventDefault()
    if (palette.open) palette.close()
    else command()
  }
})
for (const el of [dialog,palette]) el.addEventListener('click',e=>{
  if (e.target===el) {
    const box = el.getBoundingClientRect()
    if (e.clientX<box.left || e.clientX>box.right || e.clientY<box.top || e.clientY>box.bottom) el.close()
  }
})

// 静止偏好、页面不可见时不保持动画循环。
function stardust() {
  const canvas = $('#stars'), ctx = canvas.getContext('2d')
  const stars = Array.from({length:165},()=>[Math.random(),Math.random(),Math.random()+.3,Math.random()*6])
  let frame, last = 0
  function paint(time) {
    if (time-last>=16 || !time) {
      ctx.clearRect(0,0,canvas.width,canvas.height)
      ctx.fillStyle = '#a9ddff'
      for (const [u,v,r,phase] of stars) {
        ctx.globalAlpha = .45+.32*Math.sin(time*.0008+phase)
        ctx.fillRect(u*canvas.width,(v*canvas.height+time*.001*r)%canvas.height,r,r)
      }
      last = time
    }
    if (!motion.matches && !document.hidden) frame = requestAnimationFrame(paint)
  }
  function reset() {
    cancelAnimationFrame(frame)
    canvas.width = innerWidth
    canvas.height = innerHeight
    paint(0)
  }
  motion.addEventListener('change',reset)
  document.addEventListener('visibilitychange',reset)
  window.addEventListener('resize',reset)
  reset()
}
stardust()
setInterval(()=>{
  if (!demo && !inFlight && !dialog.open && !palette.open && !document.hidden && document.activeElement!==$('#query'))
    reload().catch(failure)
},60000)
reload().catch(failure)
