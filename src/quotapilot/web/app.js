const $ = selector => document.querySelector(selector)
const form = $('#form')
const dialog = $('#dialog')
const root = document.documentElement
let lang = localStorage.lang || 'zh'
root.dataset.theme = localStorage.theme || 'light'
let dashboard, filter = 'all', search = '', timer
const t = (zh, en) => lang === 'zh' ? zh : en
const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const icons = {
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
  bolt:'M14 2 4 14h7l-1 8 10-13h-7z'
}
const icon = name => name ? `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>` : ''
const btn = (action, text, symbol='', cls='', id='') =>
  `<button type="button" data-action="${action}" data-id="${esc(id)}" class="${cls}" title="${esc(text)}" aria-label="${esc(text)}">${icon(symbol)}${cls === 'icon-only' ? '' : esc(text)}</button>`
const kinds = () => ({subscription:t('固定订阅','Subscriptions'), api_cash:t('API 现金','API cash'),
  expiring_grant:t('临期赠金','Grants'), local_guardrail:t('本地轮次','Local rounds')})
const status = key => ({
  healthy:t('健康','Healthy'),stale_unknown:t('待校准','Unknown'),surge_alert:t('紧急冲刺','Surge'),
  surplus:t('富余','Surplus'),tight:t('偏紧','Tight'),renewal_soon:t('即将续费','Renewal due')
})[key]
const pill = key => `<span class="pill ${key}">${status(key)}</span>`
const unit = u => u === 'rounds' ? t('轮','rounds') : esc(u)
const num = n => n == null ? '—' : Number(n).toLocaleString(lang,{maximumFractionDigits:6})
const stamp = (date, full=false) => !date ? t('暂无记录','No data') :
  new Date(date).toLocaleString(lang === 'zh'?'zh-CN':'en-GB',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',...(full ? {year:'numeric'} : {})})
function duration(seconds) {
  if (seconds <= 0) return t('已到期','Due')
  const mins = Math.ceil(seconds / 60), hours = Math.floor(mins/60)
  return hours >= 24 ? Math.floor(hours/24)+'d '+hours%24+'h' : (hours? hours+'h ':'') + mins%60+'m'
}
const countdown = date => `<span data-date="${esc(date)}">${duration((Date.parse(date)-Date.now())/1000)}</span>`
const source = v => ({manual:t('手动校准','Manual'),assistant:t('助手汇报','Assistant'),manual_and_assistant:t('手动 / 助手','Manual / Assistant')})[v] || esc(v)
function illustration(index) {
  const layers = [24,12,0].map((y,i) => `<g transform="translate(0 ${y})">
    <path d="M21 42 66 20l45 22v7L66 72 21 49Z" fill="currentColor" opacity="${.17+i*.18}"/>
    <path d="M21 42 66 20l45 22-45 23Z" fill="url(#a0)" stroke="white" stroke-width="1.5"/>
    </g>`).join('')
  const coins = [0,1,2,3].map(i=>`<g transform="translate(0 ${-i*9})">
    <path d="M23 79v-8h58v8c0 16-58 16-58 0Z" fill="currentColor" opacity=".6"/>
    <ellipse cx="52" cy="71" rx="29" ry="11.7" fill="url(#a1)" stroke="white"/></g>`).join('')
  const art = [layers + '<path d="M54 42 66 36l12 6-12 6z" fill="white" opacity=".9"/>',
    coins + '<g transform="rotate(20 85 66)"><ellipse cx="85" cy="66" rx="21" ry="26" fill="url(#a1)" stroke="white" stroke-width="2"/><path d="M76 56l9 11 8-11M85 67v11M77 66h16m-16 5h16" stroke="white" stroke-width="3" fill="none"/></g>',
    '<path d="m68 16 37 15v24Q104 81 68 99 32 81 32 55V31Z" fill="url(#a2)" stroke="white" stroke-width="2"/><path d="m68 25 29 12v18q0 20-29 35Q40 75 40 55V37Z" stroke="white" fill="none" opacity=".6"/><path d="m54 54 10 10 18-21" stroke="white" stroke-linecap="round" stroke-linejoin="round" stroke-width="6" fill="none"/>']
  return `<svg class="illustration" aria-hidden="true" viewBox="0 0 132 112">
    <defs><linearGradient id="a${index}" x1="0" x2=".85" y1="0" y2="1">
    <stop stop-color="white"/><stop offset=".55" stop-color="currentColor" stop-opacity=".55"/>
    <stop offset="1" stop-color="currentColor" stop-opacity=".95"/></linearGradient></defs>
    <ellipse cx="67" cy="85" rx="58" ry="20" fill="none" stroke="currentColor" stroke-dasharray="3 4" opacity=".35"/>
    <path d="M21 19v14m-7-7h14m82 27v12m-6-6h12" stroke="currentColor" stroke-width="2" opacity=".5"/>
    <circle cx="95" cy="15" r="3" fill="currentColor" opacity=".45"/>${art[index]}</svg>`
}
function avatar(p) {
  const text = p.name.toLowerCase()
  let color = '#6355cc', art = ''
  if (p.kind === 'local_guardrail') return `<span class="avatar" style="background:#bd792f">${icon('shield')}</span>`
  if (text.includes('codex')) {
    color='#1c2031'
    art='<path d="m6 11 8 8-8 8m12 0h12" stroke="white" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
  } else if (text.includes('grok')) {
    color='#111216'
    art='<path d="M27 9A12 12 0 1 0 30 14M5 32 32 5" stroke="white" stroke-width="2.8" fill="none"/>'
  } else if (text.includes('claude')) {
    color='#c66642'
    art=Array.from({length:12},(_,i)=>`<path d="M18 4v14" stroke="white" stroke-width="3" transform="rotate(${i*30} 18 18)"/>`).join('')
  } else if (text.includes('antigravity')) {
    color='#f1f3ff'
    art='<path d="M4 28C12 26 13 7 18 7S24 26 32 28" stroke="#5167ed" stroke-width="5" stroke-linecap="round" fill="none"/><path d="M25 21q3 6 7 7" stroke="#f37748" stroke-width="5" stroke-linecap="round"/>'
  } else if (text.includes('deepseek')) {
    color='#3975f6'
    art='<path d="M2 16q8-12 18 0 4 4 7 1l-1-7q7 0 8 8-5 0-6 4Q17 36 2 16Z" fill="white"/><circle cx="11" cy="17" r="1.6" fill="#3975f6"/>'
  }
  return `<span class="avatar" style="background:${color}">${art ? `<svg viewBox="0 0 36 36" aria-hidden="true">${art}</svg>` : esc(p.name[0])}</span>`
}
function summaries() {
  const {subscriptions, balances, guardrails} = dashboard.ledgers
  const total = kind => Object.entries(balances.by_kind[kind]).map(([u,n])=>num(n)+' '+unit(u)).join(' · ') || '—'
  const money = `<div class="metric money">${t('现金','Cash')} <strong>${total('api_cash')}</strong></div>
    <div class="metric money">${t('赠金','Grants')} <strong>${total('expiring_grant')}</strong></div>`
  return [subscriptions,balances,guardrails].map((ledger,i)=>`
    <article class="summary" style="--accent:${['#7b5cf5','#10b89a','#ed9b33'][i]}">
      <h2>${icon(['stack','wallet','shield'][i])}${[t('订阅额度','Subscriptions'),t('API 资金','API balances'),t('本地安全阀','Local limits')][i]}</h2>
      ${i===1 ? money : `<div class="metric"><strong>${ledger.count}</strong>${i===0?t('个订阅池','pools'):t('个轮次池','limits')}</div>
      <p class="sub">${t('数据有效','Current')} ${ledger.count-ledger.unknown} / ${ledger.count}</p>`}
      ${illustration(i)}
    </article>`).join('')
}
function card(p) {
  const left = p.remaining == null ? (p.remaining_pct == null ? '—' : num(p.remaining_pct)+'%') :
    num(p.remaining) + (p.unit==='%' ? '%' : ' '+unit(p.unit))
  const progress = p.used_pct != null ? `<span style="width:${p.remaining_pct}%"></span><span style="width:${p.used_pct}%"></span>` : ''
  const marker = p.elapsed_pct == null ? '' : `<i style="left:calc(${p.elapsed_pct}% - 1.5px)" title="${t('账期已过','Elapsed')} ${p.elapsed_pct}%"></i>`
  const price = p.off_peak
  const priceTag = price ? `<span class="discount ${price.active?'healthy':'stale_unknown'}" title="${t('切换时间','Switch')} ${stamp(price.next_at)}">${price.active?t('闲时半价','50% off'):t('常规时段','Standard')} · ${countdown(price.next_at)}</span>` : ''
  const reset = p.deadline ? (p.expires_at === p.deadline?t('到期','Expires'):t('重置','Resets'))+' '+countdown(p.deadline) : t('重置时间未知','Reset unknown')
  const renewal = p.status==='renewal_soon' ? ' · '+t('续费','Renewal')+' '+stamp(p.renewal_at) : ''
  const advisory = p.status === 'stale_unknown' && p.error === 'unobserved' ? '' :
    `<p class="advice">${esc(p.advice[lang])} ${p.error ? ' · '+esc(p.error) : ''}</p>`
  return `<article class="card" data-pool="${esc(p.id)}">
    <div class="card-head">${avatar(p)}<div class="card-name"><h3 title="${esc(p.name)}">${esc(p.name)}</h3>
    <div class="caption">${kinds()[p.kind]}${p.window_hours?' · '+p.window_hours+'h':''}</div></div>
    ${pill(p.status)}${btn('edit',t('编辑工具','Edit tool'),'more','icon-only',p.id)}</div>
    <div class="row quantity"><div><small>${t('剩余','Left')}</small><strong>${left}</strong></div>
    <span class="used">${t('已用','Used')} ${p.used_pct == null?'—':num(p.used_pct)+'%'}</span></div>
    <div class="track ${progress?'':'unknown'}" title="${t('剩余 / 已用','Remaining / used')}">${progress}${marker}</div>
    <div class="facts">${icon('clock')} ${reset}${renewal} ${priceTag}</div>
    ${advisory}
    ${Number(p.held)>0?`<p class="advice">${t('在途','Held')} ${num(p.held)} ${unit(p.unit)}</p>`:''}
    <div class="card-foot"><span class="meta" title="${stamp(p.updated_at,true)}">${source(p.source)} · ${stamp(p.updated_at)}</span>
    ${btn('calibrate',t('校准','Calibrate'),'edit','link',p.id)}</div></article>`
}

function renderPools() {
  const data = dashboard.pools
  $('#filters').innerHTML = Object.entries({all:t('全部额度','All pools'),...kinds()}).map(([key,name]) =>
    `<button data-action="filter" data-id="${key}" class="${filter===key?'active':''}">${name}<span class="count">${data.filter(p=>key==='all'||p.kind===key).length}</span></button>`).join('')
  const pools = data.filter(p=>(filter==='all'||p.kind===filter) && p.name.toLowerCase().includes(search.toLowerCase()))
  $('#pools').innerHTML = pools.map(card).join('') || `<div class="empty">${t('没有符合条件的额度池','No matching pools')}</div>`
}
function render() {
  const d = dashboard
  root.lang = lang === 'zh' ? 'zh-CN':'en'
  $('#nav').innerHTML = btn('home',t('监控台','Dashboard'),'grid','active') + btn('radar',t('重置雷达','Reset radar'),'radar') +
    btn('recommend',t('调度推荐','Dispatch'),'route') + btn('digest',t('飞书晚报','Digest'),'mail')
  $('#preferences').innerHTML = btn('theme',t('切换主题','Switch theme'),root.dataset.theme==='dark'?'sun':'moon','icon-only') +
    '<span class="separator"></span>' + btn('lang',t('EN','中文'),'globe')
  $('#hero').innerHTML = `<div><div class="title"><h1>${t('额度总览','Quota overview')}</h1>${pill(d.status)}</div>
    <p class="sub">${t('北京时间','Beijing time')} · ${stamp(d.now,true)}　/　${d.refreshed_at?t('上次刷新 ','Refreshed ')+stamp(d.refreshed_at):t('尚未刷新','Not refreshed')}</p></div>
    <div class="actions">${btn('report',t('助手汇报','Import'),'upload','secondary')}
    ${btn('add',t('新增工具','Add tool'),'plus','secondary')}${btn('refresh',t('刷新额度','Refresh'),'refresh','primary')}</div>`
  const alert = d.alerts[0]
  $('#alerts').innerHTML = alert ? `<div class="row alert"><strong>${icon('bolt')} ${t('紧急重置','Urgent')} · ${esc(alert.title)} · ${countdown(alert.at)}</strong>
    ${btn('radar',t('查看冲刺清单','View plan')+' ('+d.alerts.length+')','route','link')}</div>` : ''
  $('#overview').innerHTML = summaries()
  $('#search').innerHTML = `<label>${icon('search')}<input type="search" id="query" placeholder="${t('搜索工具','Search tools')}" value="${esc(search)}"></label>` +
    btn('manage',t('管理','Manage'),'settings','secondary')
  $('#query').oninput = e => {search=e.target.value; renderPools()}
  renderPools()
  $('#footer').innerHTML = `<span><i class="dot"></i> ${d.external?t('本机运行 · 已启用外部采集','Local · External sources enabled'):t('本机运行 · 离线模式','Local · Offline mode')}</span>
    <span>${t('深色条表示剩余，浅色条表示已用，竖线标记账期进度','Solid = remaining · Pale = used · Marker = elapsed')}</span>`
}

async function api(path, body, method) {
  const options = body === undefined ? {method:method||'GET'} : {
    method:method||'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}
  const response = await fetch('/api/'+path, options)
  const data = await response.json()
  if (!response.ok) throw new Error(response.status===403 ? t('操作被拒绝，请核对本地策略。','Denied by local policy.') :
    t('操作失败，请检查字段、单位和时间。','Check fields, units and dates.')+' ('+data.error+')')
  return data
}
function toast(message) {
  clearTimeout(timer)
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
  dashboard = await api('dashboard')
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
  form.innerHTML = `<div class="row"><h2>${title}</h2>${btn('close',t('关闭','Close'),'close','icon-only')}</div>
    ${content}<div class="form-error" role="alert" hidden></div>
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
    when(timeKey,timeKey==='expires_at'?t('到期时间','Expires'):t('重置时间','Reset'),p[timeKey]) +
    `<p class="hint">${t('将记录本次校准时间。下一次成功采集会更新读数。','This updates freshness until the next collection.')}</p>`,
    t('确认校准','Calibrate'),async values=>{
      if (!values[timeKey]) delete values[timeKey]
      await api('providers/'+id+'/calibrate',values)
      await saved()
    })
}
function manage() {
  modal(t('管理工具','Manage tools'),dashboard.providers.map(p=>`<div class="entry row">
    <div>${esc(p.name)}<div class="hint">${p.enabled===false?t('已停用','Disabled'):kinds()[p.kind]}</div></div>
    ${btn('edit',t('编辑','Edit'),'edit','link',p.id)}</div>`).join('')+btn('add',t('新增工具','Add tool'),'plus','secondary'))
}
function radar() {
  const data=dashboard
  const alerts=data.alerts.map(a=>`<div class="entry"><strong>${esc(a.title)} · ${countdown(a.at)}</strong>
    <div class="hint">${stamp(a.at,true)} · ${esc(a.source)}</div>
    ${a.plan.length ? `<ol>${a.plan.map(task=>`<li>${esc(task.title)} · P${esc(task.priority)}</li>`).join('')}</ol>` :
    `<p>${t('先核实余额、适用资格与重置时间。','Check balance, eligibility and deadline first.')}</p>`}</div>`).join('')
  const cards=data.cards.map(c=>`<div class="entry row"><div>${esc(c.title)} · ${esc(c.provider)}
    <p class="hint">${stamp(c.at,true)}</p></div>${btn('delete',t('删除','Remove'),'close','link',c.id)}</div>`).join('')
  const feed=data.radar.events.filter(e=>Date.parse(e.at)>Date.now()).map(e=>`<p>${esc(e.title)} · ${stamp(e.at,true)}</p>`).join('')
  modal(t('重置雷达','Reset radar'),`<div class="section"><h3>${t('24 小时冲刺清单','24-hour surge plan')}</h3>
    ${alerts||t('当前没有紧急窗口','No urgent windows')}</div>
    <div class="section"><h3>AIHOT</h3><p class="hint">${stamp(data.radar.updated_at)} ${esc(data.radar.error)}</p>${feed}</div>
    <div class="section"><h3>${t('个人重置卡','Personal cards')}</h3>${cards}</div>` +
    targets()+field('title',t('预告名称','Event name'),'text','','required maxlength="96"')+
    when('at',t('重置或过期时间','Reset or expiry'),null,'required'),
    t('登记重置卡','Add reset card'),async values=>{
      await api('reset-cards',values)
      await reload()
      radar()
    })
}
function recommend() {
  modal(t('调度推荐','Dispatch advisor'),
    pair(field('task_type',t('任务类型','Task type'),'text','general','required'),
      select('privacy',t('数据隐私','Privacy'),{public:t('公开','Public'),private:t('私密','Private')}))+
    pair(field('estimate',t('预估用量','Estimate'),'number',0,'min="0" step="any" required'),field('unit',t('用量单位','Unit'),'text','%'))+
    check('cash_authorized',t('允许推荐付费现金池','Include paid cash pools'),false)+
    `<div class="hint">${t('仅问路，不占额、不执行任务。','Read only. No reservations or execution.')}</div><div id="result"></div>`,
    t('查询推荐','Recommend'),async values=>{
      values.cash_authorized=!!values.cash_authorized
      const result = await api('recommend',values)
      const reasons = {private_data:'仅公开数据',cash_unauthorized:'未授权现金',guardrail_only:'仅安全阀',unsupported_task:'任务类型不匹配',
        tight:'额度偏紧',stale_unknown:'未校准',unit_mismatch:'单位不同',insufficient_budget:'可用量不足',surge_window:'紧急窗口',
        surplus:'富余',off_peak:'闲时半价',non_cash:'不使用现金',specialized:'任务匹配'}
      const list = rows=>rows.map(r=>`<p>${esc(dashboard.pools.find(p=>p.id===r.id)?.name)} ${r.score??''}
        <span class="hint">${r.reasons.map(key=>t(reasons[key],key.replaceAll('_',' '))).join(' · ')}</span></p>`).join('')||'—'
      $('#result').innerHTML=`<h3>${t('优先顺序','Ranked')}</h3>${list(result.recommendations)}<h3>${t('已拦截','Blocked')}</h3>${list(result.blocked)}`
    })
}
async function digest() {
  const [preview]=await api('digest',{lang})
  modal(t('飞书晚报预览','Lark digest preview'),`<pre>${esc(preview.text)}</pre>
    <p class="hint">${dashboard.external?t('正式发送使用本地配置的收件人，按日去重。','Uses your configured recipient once per day.'):t('离线模式仅预览，真实发送已关闭。','Offline preview. Sending is disabled.')}</p>`+
    (dashboard.external?btn('send',t('发送今日晚报','Send today’s digest'),'mail','primary'):''))
}
const actions = {
  close:()=>dialog.close(), manage, radar, digest, recommend, calibrate, edit:editor, add:()=>editor(),
  home:()=>{search='';filter='all';render();window.scrollTo(0,0)},
  filter:id=>{filter=id;renderPools()},
  theme:()=>{localStorage.theme=root.dataset.theme=root.dataset.theme==='dark'?'light':'dark';render()},
  lang:()=>{$('#toast').hidden=true;localStorage.lang=lang=lang==='zh'?'en':'zh';render()},
  report:()=>modal(t('助手汇报','Import report'),targets()+
    `<label>${t('汇报文本或 JSON','Report text or JSON')}<textarea name="report" required maxlength="10000" placeholder="${t('剩余 62%，2 小时 30 分后重置','62% remaining, resets in 2h 30m')}"></textarea></label>`,
    t('导入汇报','Import report'),async values=>{await api('ingest',values);await saved()}),
  refresh:async()=>{dashboard=await api('refresh',{});render();toast(t('已刷新，请查看各来源状态。','Updated. Check each source for errors.'))},
  delete:async id=>{
    if (!confirm(t('删除这张重置卡？','Delete this reset card?'))) return
    await api('reset-cards/'+id,undefined,'DELETE')
    await reload()
    radar()
  },
  send:async()=>{
    if (!confirm(t('确认向已配置的真实飞书通道发送今天的晚报？','Send to the configured live Lark channel?'))) return
    const [result]=await api('digest',{send:true,lang})
    dialog.close()
    toast(({sent:t('已发送','Sent'),duplicate:t('今日已发送，未重复推送。','Already sent today.'),failed:t('发送失败','Delivery failed')+' · '+result.error})[result.status])
  }
}
document.addEventListener('click',async event=>{
  const button = event.target.closest('[data-action]')
  if (!button) return
  button.disabled=true
  try {await actions[button.dataset.action](button.dataset.id)}
  catch(error) {failure(error)}
  finally {button.disabled=false}
})
setInterval(()=>{
  for (const node of document.querySelectorAll('[data-date]')) node.textContent=duration((Date.parse(node.dataset.date)-Date.now())/1000)
},10000)
setInterval(()=>{if (!dialog.open && !document.hidden && document.activeElement!==$('#query')) reload().catch(failure)},60000)
reload().catch(failure)
