const $ = selector => document.querySelector(selector)
const form = $('#form')
const dialog = $('#dialog')
const root = document.documentElement

const palette = $('#palette')
let lang = localStorage.lang === 'en' ? 'en' : 'zh'
root.dataset.theme = localStorage.theme === 'light' ? 'light' : 'dark'
let dashboard, real, demo = false, view = 'home', filter = 'all', radarFeed = 'all', search = '', selected = '', timer
let inFlight = 0, clockTimer, standbyOpen = null, dispatchOpen = false, preset = 'general'
let tokenRange = '7d', tokenSource = 'all'
const openVendors = new Set()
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
    clock.textContent = now.slice(11,19)
    clock.dateTime = now.slice(0,19)+'+08:00'
  }
  for (const node of document.querySelectorAll('[data-date]')) node.textContent = duration(secondsLeft(node.dataset.date))
}
const source = v => ({manual:t('手动校准','Manual'),assistant:t('助手汇报','Assistant'),
  manual_and_assistant:t('手动 / 助手','Manual / assistant')})[v] || esc(v)
const dot = '<i class="dot"></i>'
const poolName = id => esc(dashboard.pools.find(p=>p.id===id)?.name || id)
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

const presets = {
  general:{task_type:'general',privacy:'public',estimate:0,unit:'',cash_authorized:false},
  private:{task_type:'coding',privacy:'private',estimate:5,unit:'%',cash_authorized:false},
  cash:{task_type:'batch',privacy:'public',estimate:0,unit:'',cash_authorized:true}
}
const presetLabels = ()=>({general:t('通用','General'),private:t('隐私代码','Private code'),cash:t('批量+现金','Batch + cash')})
const reason = key => t(({
  private_data:'仅公开数据',cash_unauthorized:'未授权现金',guardrail_only:'仅安全阀',unsupported_task:'任务不匹配',
  agy_pair_not_ready:'五小时或周额度不足、未核实',tight:'额度偏紧',stale_unknown:'未校准',unit_mismatch:'单位不同',
  insufficient_budget:'可用量不足',surge_window:'紧急窗口',surplus:'富余',off_peak:'闲时半价',non_cash:'非现金',specialized:'任务匹配'
})[key]||key,({
  private_data:'Public tasks only',cash_unauthorized:'Cash not authorized',guardrail_only:'Guardrail only',
  unsupported_task:'Task type mismatch',agy_pair_not_ready:'Both Antigravity windows must be ready',
  tight:'Quota tight',stale_unknown:'Needs calibration',unit_mismatch:'Unit mismatch',
  insufficient_budget:'Insufficient balance',surge_window:'Surge',off_peak:'Off-peak',non_cash:'No cash',
  specialized:'Task fit',surplus:'Surplus'
})[key]||key.replaceAll('_',' '))
const scoreBar = score => `<div class="score"><i style="width:${clamp(score/1.4)}%"></i></div>`
function advisor(result, collapsible=false) {
  const {recommendations,blocked} = result
  const top = recommendations[0] ? `<span class="advisor-top">${poolName(recommendations[0].id)}</span>` : ''
  const expanded = !collapsible || dispatchOpen
  return `<section class="triage-dispatch panel${collapsible?' collapsible':''}${expanded?' open':''}">
    <div class="row"><h2>${icon('route')}PAIOS ${t('调度预览','Preview')}</h2>
      ${collapsible?`<button type="button" class="link dispatch-fold" data-action="toggle-dispatch" aria-expanded="${dispatchOpen}">${top}${dispatchOpen?t('收起','Hide'):t('展开','Expand')}${icon('down')}</button>`:''}
      <div class="presets" role="group" aria-label="${t('任务预设','Task preset')}">${Object.entries(presetLabels()).map(([id,name])=>
        `<button data-action="preset" data-id="${id}" aria-pressed="${preset===id}">${name}</button>`).join('')}</div></div>
    <ol class="ranking">${recommendations.slice(0,3).map((r,i)=>`<li>
      <span class="rank">${i+1}</span><b>${poolName(r.id)}</b>${scoreBar(r.score)}<strong>${r.score}</strong>
      <div class="reasons">${r.reasons.map(k=>`<span class="tag">${esc(reason(k))}</span>`).join('')}</div>
    </li>`).join('')}</ol>
    ${recommendations.length?'':`<p class="hint">${t('暂无可用池，请检查额度和任务限制。','No eligible pools. Check balances and policy.')}</p>`}
    <div class="row dispatch-foot"><small>${t('本地预览，不占额','Local preview · No reservations')} · <span class="${blocked.length?'blocked':''}">${t(`已拦截 ${blocked.length}`,`${blocked.length} blocked`)}</span></small>
      ${btn('recommend',t('调度问路','Dispatch'),'arrow','link')}</div>
  </section>`
}
function amountLabel(value, currency, compact=false) {
  if (value==null) return '—'
  if (['CNY','USD'].includes(currency) && /^\d+(\.\d+)?$/.test(value)) {
    const [whole,fraction=''] = String(value).split('.')
    value = whole+'.'+fraction.padEnd(2,'0')
    if (compact) return (currency==='CNY'?'¥':'$')+value
  }
  return `${esc(value)}${currency==='%'?'':' '}${unit(currency)}`
}
function reading(p,compact=false) {
  if (!p || p.status==='stale_unknown') return '—'
  if (p.remaining_pct!=null && (p.unit==='%' || p.remaining==null)) return `${num(p.remaining_pct)}%`
  return amountLabel(p.remaining,p.unit,compact)
}
function windowLabel(p) {
  if (!p.window_hours) return kinds()[p.kind]
  return Number(p.window_hours)===168 ? t('周额度','Weekly') : `${esc(p.window_hours)}h`
}
function poolActions(p) {
  return `<div class="actions pool-actions">${p.usage_only?`<small>${t('只读','Read only')}</small>`:btn('calibrate',t('校准','Calibrate'),'','link',p.id)}
    ${btn('edit',t('编辑','Edit'),'','link subtle',p.id)}</div>`
}
function summary(result) {
  const totals = kind => Object.entries(dashboard.ledgers.balances.by_kind[kind])
    .map(([u,n])=>amountLabel(n,u,true)).join(' · ') || '—'
  return `<section class="summary panel">
    ${pill(dashboard.status)}<span>${t('北京','Beijing')} <time id="clock"></time></span>
    <span>${t('API 现金','API cash')} <b>${totals('api_cash')}</b></span>
    <span>${t('赠金','Grants')} <b>${totals('expiring_grant')}</b></span>
    <span>${t('首选','Top pick')} · ${presetLabels()[preset]} <strong>${result.recommendations.length?poolName(result.recommendations[0].id):'—'}</strong></span>
    <button data-action="toggle-dispatch" class="link" aria-expanded="${dispatchOpen}">${icon('route')}${dispatchOpen?t('收起调度','Hide advisor'):t('展开调度','Show advisor')}${icon('down')}</button>
  </section>${dispatchOpen?advisor(result):''}`
}
function taskButton(a,j,cls='icon-only') {
  return btn('copy-task',t('复制派工口令','Copy task'),'copy',cls,dashboard.alerts.indexOf(a)+'-'+j)
}
function triage() {
  const {pools,alerts,radar} = dashboard
  const result = previewRanking(presets[preset])
  const alert = alerts.find(a=>secondsLeft(a.at)>0)
  const surge = pools.find(p=>p.status==='surge_alert')
  const tight = pools.find(p=>p.status==='tight')
  const upcoming = radar.events.filter(a=>secondsLeft(a.at)>0).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))
  const outage = radar.outage
  if (!alert && !surge && !tight && !outage && !upcoming.length) return summary(result)

  const event = alert || (!surge && !tight ? upcoming[0] : null)
  const prioritizeTight = Boolean(!outage && tight && (!alert || !alert.plan?.length))
  const p = prioritizeTight ? tight : (event ? pools.find(p=>p.id===event.provider) : surge || tight)
  const deadline = prioritizeTight ? p?.deadline : (event?.at || p?.deadline)
  const blocked = !p || p.dispatch_blocked || p.status==='stale_unknown'
  const stop = p?.status==='tight'
  const consume = !outage && !blocked && !stop && p.surge_window && (!deadline || secondsLeft(deadline)>0)
  const label = outage?t('服务异常，暂停派单','Outage · Pause dispatch'):blocked?t('需要校准','Verify quota'):
    stop?t('偏紧停派','Tight · Pause dispatch'):consume?t('优先消耗','Use first'):t('核对重置预告','Check upcoming reset')
  const title = outage ? [outage.feed,outage.status].filter(Boolean).join(' · ') || t('来源异常','Source unavailable') :
    prioritizeTight ? p.name : (event?.title || p?.name || event?.provider)
  const detail = outage ? t('请在雷达核对服务恢复情况。','Check service recovery in the radar.') :
    blocked ? (p?.usage_only?t('请刷新并核实两个订阅窗口。','Refresh and verify both subscription windows.'):
      t('缺少有效读数，请核实余量后再派单。','Check remaining quota before dispatch.')) :
    stop ? t('为关键任务保留余量。','Save capacity for critical work.') :
    consume ? t('重置前优先处理。','Finish priority work before the window closes.') :
    t('请先确认适用范围与时间。','Confirm scope and time first.')
  const tasks = consume ? alert?.plan?.slice(0,2) : null
  return `<div class="triage">
    <section class="panel triage-focus ${event?'surge':''} ${outage||blocked||stop?'urgent':''}">
      <div class="row"><h2>${icon(consume?'bolt':'clock')}${label}</h2>
        ${deadline && !outage?countdown(deadline):''}
        ${btn('radar',t('重置雷达','Reset radar'),'arrow','link')}</div>
      <p><strong>${esc(title)}</strong>${p && !blocked && !outage?` · ${t('剩余','Left')} <b>${reading(p,true)}</b>`:''} · ${detail}</p>
      ${tasks?.length ? `<ol class="tasks">${tasks.map((task,j)=>`<li>
        <span class="priority">P${esc(task.priority)}</span><span>${esc(task.title)}</span>${taskButton(alert,j,'link')}</li>`).join('')}</ol>` :
        `<div class="actions">${!outage && p && !p.usage_only ? btn('calibrate',t('校准','Calibrate'),'target','secondary',p.id) :
          btn('refresh',t('刷新额度','Refresh'),'refresh','secondary')}</div>`}
    </section>${advisor(result, true)}
  </div>`
}

// 优先保留后端计划及它的原始索引，同一事件在提醒、雷达和常规账期中只展示一次。
function timeline() {
  const {alerts,pools,cards,radar} = dashboard
  const events = new Map(), deadlines = new Set()
  for (const a of [...alerts,...cards,...radar.events]) {
    const slot = `${a.provider}:${Date.parse(a.at)}`
    const key = a.id || slot
    if (!events.has(key)) events.set(key,a)
    deadlines.add(slot)
  }
  for (const p of pools) {
    if (!p.deadline || deadlines.has(`${p.id}:${Date.parse(p.deadline)}`)) continue
    events.set(`cycle:${p.id}`,{at:p.deadline,source:'window',
      title:p.name+' · '+(p.expires_at===p.deadline?t('到期','Expiry'):t('重置','Reset'))})
  }
  const items = [...events.values()].filter(a=>secondsLeft(a.at)>0 && secondsLeft(a.at)<=86400)
    .sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))
  return `<section class="panel timeline"><div class="row"><h2>${icon('clock')}${t('未来 24 小时','Next 24 hours')}</h2>
    ${btn('radar',t('重置雷达','Reset radar'),'arrow','link')}</div>
    <ol>${items.map(a=>`<li class="${a.source==='window'||a.source==='aihot'?'reset':'personal'}">
      <time title="${stamp(a.at,true)}">${bjTime(Date.parse(a.at)).slice(11,16)}</time>
      <span>${esc(a.title)}</span>${a.plan?.length?taskButton(a,0):''}${countdown(a.at)}
    </li>`).join('')}</ol>${items.length?'':`<p class="hint">${t('暂无重置或到期提醒','No resets or expiries scheduled')}</p>`}</section>`
}

function selectPool(id) {
  selected = id
  const rows = [...document.querySelectorAll('#pools [data-pool]')]
  const matched = rows.some(r => r.dataset.pool === id)
  rows.forEach((row, i) => {
    const active = row.dataset.pool === id
    row.setAttribute('aria-current', String(active))
    row.tabIndex = active || (!matched && i === 0) ? 0 : -1
  })
  chart()
}
function chart() {
  const {pools,history} = dashboard
  const p = pools.find(pool=>pool.id===selected) ||
    pools.find(pool=>pool.status!=='stale_unknown' && history[pool.id]?.length) ||
    pools.find(pool=>pool.status!=='stale_unknown') || pools[0]
  selected = p?.id || ''
  const panel = $('#trend')
  if (!p) {
    panel.innerHTML = `<p class="empty">${t('添加工具后可查看趋势','Add a tool to see its trend')}</p>`
    return
  }
  const rows = (history[selected] || []).slice(-24)
  const pct = rows.at(-1)?.remaining_pct!=null && (p.unit==='%' || rows.at(-1).remaining==null)
  const key = pct ? 'remaining_pct' : 'remaining'
  const points = rows.filter(row=>row[key]!=null)
  const values = points.map(r=>Number(r[key]))
  const dates = points.map(r=>Date.parse(r.at))
  const span = dates.at(-1)-dates[0]
  const high = Math.max(...values,0), low = Math.min(...values,high)
  const margin = Math.max((high-low)*.17, pct?2:high*.02, .01)
  const currency = pct?'%':p.unit
  const xy = values.map((v,i)=>[6+348*(span?(dates[i]-dates[0])/span:i/Math.max(1,values.length-1)),
    103-98*(v-low+margin)/(high-low+margin*2)])
  const line = xy.map(([x,y],i)=>`${i?'L':'M'}${x} ${y}`).join(' ')
  const axis = points.length>1 ? [0,.5,1].map(f=>`<span>${bjTime(dates[0]+f*span)
    .slice(span>=86400000?5:11,16).replace('T',' ')}</span>`).join('') : ''
  const graph = `<svg class="wave" viewBox="0 0 360 108" preserveAspectRatio="none" role="img" aria-label="${t('余量趋势','Remaining trend')}">
    <defs><linearGradient id="area" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".19"/><stop offset="1" stop-color="currentColor" stop-opacity=".01"/></linearGradient></defs>
    <path d="M6 6H354M6 38H354M6 70H354M6 102H354" stroke="var(--line)" stroke-dasharray="3 4"/>
    ${points.length?`<path d="${line}V108H${xy[0][0]}Z" fill="url(#area)"/>
      <path d="${line}" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" fill="none" stroke-linejoin="round"/>
      ${xy.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="${i===xy.length-1?3.6:2}" data-point="${i}"/>`).join('')}`:''}
  </svg>`
  const info = (label,value)=>`<div><dt>${label}</dt><dd>${value}</dd></div>`
  panel.innerHTML = `<div class="row"><h2>${icon('pulse')}${t('余量趋势','Remaining trend')}</h2>
    <select id="trend-pool" aria-label="${t('选择额度池','Select pool')}">${pools.map(pool=>
      `<option value="${esc(pool.id)}" ${selected===pool.id?'selected':''}>${esc(pool.name)}</option>`).join('')}</select></div>
    <div class="row chart-head"><strong>${reading(p)}</strong>${pill(p.status)}
      <small>${points.length} ${t('个读数','samples')}</small></div>
    <div class="plot" ${points.length?`tabindex="0" aria-label="${t('左右方向键查看读数','Explore readings with left and right arrows')}"`:''}>${graph}<output hidden></output>
      ${points.length<2?`<span class="baseline">${t('采集两次后显示趋势','Two readings start a trend')}</span>`:''}</div>
    <div class="axis">${axis}</div>
    <dl class="metadata">${info(t('来源','Source'),source(p.source)||'—')}${info(t('更新于','Updated'),stamp(p.updated_at))}
      ${info(t('今日 Token','Tokens today'),tokenChip(p)||btn('tokens',t('查看消耗','View usage'),'tokens','link'))}
      ${info(t('在途','Held'),amountLabel(p.held,p.unit))}
      ${info(t('续费','Renewal'),p.renewal_at?stamp(p.renewal_at,true):'—')}</dl>
    ${p.dispatch_blocked?`<p class="warning">${esc(p.advice?.[lang])}</p>`:''}
    <div class="row inspector-actions">${btn('matrix',t('返回矩阵','Back to pools'),'grid','link')}${poolActions(p)}</div>`
  $('#trend-pool').onchange = e => {
    selectPool(e.target.value)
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
    tip.innerHTML = `${stamp(row.at)} · <b>${amountLabel(row[key],currency)}</b>`
    tip.hidden = false
    const half = Math.ceil(tip.offsetWidth/2)
    tip.style.left = `clamp(${half}px,${xy[index][0]/3.6}%,calc(100% - ${half}px))`
  }
  plot.onpointermove = e => {
    const rect = plot.getBoundingClientRect()
    if (rect.width <= 0) return
    const x = (e.clientX-rect.left)*360/rect.width
    const distance = i => Math.abs(xy[i][0]-x)
    show(nodes.reduce((a,node,i)=>distance(i)<distance(a)?i:a,0))
  }
  plot.onpointerdown = e => {
    if (e.pointerId != null && plot.setPointerCapture) {
      try { plot.setPointerCapture(e.pointerId) } catch {}
    }
    plot.onpointermove(e)
  }
  plot.onpointerup = e => {
    if (e.pointerId != null && plot.hasPointerCapture?.(e.pointerId)) {
      try { plot.releasePointerCapture(e.pointerId) } catch {}
    }
  }
  plot.onfocus = ()=>show(index)
  plot.onblur = plot.onpointerleave = plot.onpointercancel = ()=>{tip.hidden=true; nodes[index]?.classList.remove('lit')}
  plot.onkeydown = e => {
    if (['ArrowLeft','ArrowRight'].includes(e.key)) {
      e.preventDefault()
      show(index+(e.key==='ArrowLeft'?-1:1))
    } else if (e.key === 'Home') {
      e.preventDefault()
      show(0)
    } else if (e.key === 'End') {
      e.preventDefault()
      show(nodes.length-1)
    } else if (e.key === 'Escape') {
      tip.hidden = true
      nodes[index]?.classList.remove('lit')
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

const familyOf = p => {
  const s = `${p.id} ${p.name}`.toLowerCase()
  if ((s.includes('gemini') || s.includes('google')) && !s.includes('antigravity') && !s.includes('agy')) return 'gemini'
  return vendorFamily(s)
}
const familyNames = {codex:'Codex',antigravity:'Antigravity',gemini:'Gemini',grok:'Grok',claude:'Claude',deepseek:'DeepSeek'}
const demoBrands = {
  codex:{viewBox:'0 0 24 24',fill:'#F1F5F9',d:'M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z'},
  grok:{viewBox:'0 0 24 24',fill:'#F1F5F9',d:'M9.27 15.29l7.978-5.897c.391-.29.95-.177 1.137.272.98 2.369.542 5.215-1.41 7.169-1.951 1.954-4.667 2.382-7.149 1.406l-2.711 1.257c3.889 2.661 8.611 2.003 11.562-.953 2.341-2.344 3.066-5.539 2.388-8.42l.006.007c-.983-4.232.242-5.924 2.75-9.383.06-.082.12-.164.179-.248l-3.301 3.305v-.01L9.267 15.292M7.623 16.723c-2.792-2.67-2.31-6.801.071-9.184 1.761-1.763 4.647-2.483 7.166-1.425l2.705-1.25a7.808 7.808 0 00-1.829-1A8.975 8.975 0 005.984 5.83c-2.533 2.536-3.33 6.436-1.962 9.764 1.022 2.487-.653 4.246-2.34 6.022-.599.63-1.199 1.259-1.682 1.925l7.62-6.815'},
  antigravity:{viewBox:'0 0 180 180',fill:'#3186FF',d:'M144.248 149.062C151.748 154.688 162.998 150.938 152.685 140.625C121.748 110.625 128.31 28.125 89.8727 28.125C51.4352 28.125 57.9977 110.625 27.0602 140.625C15.8102 151.875 27.9977 154.688 35.4977 149.062C64.5602 129.375 62.6852 94.6875 89.8727 94.6875C117.06 94.6875 115.185 129.375 144.248 149.062Z'},
  deepseek:{viewBox:'0 0 24 24',fill:'#4D6BFE',d:'M23.748 4.482c-.254-.124-.364.113-.512.234-.051.039-.094.09-.137.136-.372.397-.806.657-1.373.626-.829-.046-1.537.214-2.163.848-.133-.782-.575-1.248-1.247-1.548-.352-.156-.708-.311-.955-.65-.172-.241-.219-.51-.305-.774-.055-.16-.11-.323-.293-.35-.2-.031-.278.136-.356.276-.313.572-.434 1.202-.422 1.84.027 1.436.633 2.58 1.838 3.393.137.093.172.187.129.323-.082.28-.18.552-.266.833-.055.179-.137.217-.329.14a5.526 5.526 0 01-1.736-1.18c-.857-.828-1.631-1.742-2.597-2.458a11.365 11.365 0 00-.689-.471c-.985-.957.13-1.743.388-1.836.27-.098.093-.432-.779-.428-.872.004-1.67.295-2.687.684a3.055 3.055 0 01-.465.137 9.597 9.597 0 00-2.883-.102c-1.885.21-3.39 1.102-4.497 2.623C.082 8.606-.231 10.684.152 12.85c.403 2.284 1.569 4.175 3.36 5.653 1.858 1.533 3.997 2.284 6.438 2.14 1.482-.085 3.133-.284 4.994-1.86.47.234.962.327 1.78.397.63.059 1.236-.03 1.705-.128.735-.156.684-.837.419-.961-2.155-1.004-1.682-.595-2.113-.926 1.096-1.296 2.746-2.642 3.392-7.003.05-.347.007-.565 0-.845-.004-.17.035-.237.23-.256a4.173 4.173 0 001.545-.475c1.396-.763 1.96-2.015 2.093-3.517.02-.23-.004-.467-.247-.588z'}
}
function avatar(p) {
  // 演练模式内联矢量品牌标（保持 0 网络请求），真实模式按需加载 /icons/*.svg；加载失败由捕获监听回退到矢量/字母标。
  const family = familyOf(p)
  const brand = !demo && brandMark(`${p.name} ${p.id} ${p.source||''}`.toLowerCase())
  if (brand) return `<span class="avatar" style="background:${brand.color}" data-family="${esc(family)}" data-name="${esc(p.name)}"><img src="${brand.src}" alt=""></span>`
  const glyph = demoBrands[family]
  if (glyph) return `<span class="avatar ${family}" aria-hidden="true"><svg viewBox="${glyph.viewBox}" fill="${glyph.fill}" aria-hidden="true"><path d="${glyph.d}"/></svg></span>`
  const mark = Array.from(String(p.name || '?'))[0] || '?'
  return `<span class="avatar ${familyNames[family]?family:''}" aria-hidden="true">${esc(mark)}</span>`
}
function burnBar(p) {
  if (p.remaining_pct==null) {
    if (!p.off_peak) return `<small>${t('未设置总额','No limit set')}</small>`
    return `<div class="price"><small>${p.off_peak.active?t('半价结束','Discount ends'):t('半价开始','Discount starts')}</small>
      ${countdown(p.off_peak.next_at)}</div>`
  }
  const remaining = clamp(p.remaining_pct)
  const cursor = p.elapsed_pct==null?null:clamp(100-p.elapsed_pct)
  const title = t('剩余','Left')+` ${num(remaining)}% · `+t('剩余账期','Time left')+' '+(cursor==null?'—':num(cursor)+'%')
  return `<div class="burn" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(remaining*10)/10}" aria-valuetext="${esc(title)}" aria-label="${esc(title)}" title="${esc(title)}">
    <i class="fill" style="width:${remaining}%"></i>
    ${cursor==null?'':`<i class="cursor" style="left:${cursor}%"></i>`}</div>`
}
function pace(p) {
  if (p.dispatch_blocked) return t('双窗未就绪','Pair blocked')
  const used = p.used_pct
  if (used==null || p.elapsed_pct==null || !p.deadline) return p.expires_at?t('到期失效','Expires'):
    p.kind==='api_cash'?t('按量付费','Pay as you go'):t('账期未知','Unknown cycle')
  // 同一快照按实际起止时刻推算，避免周初放大两位小数的进度误差。
  const end = Date.parse(p.deadline)
  const span = p.starts_at ? end-Date.parse(p.starts_at) : p.window_hours*3600000
  const elapsed = span>0 && dashboard?.now
    ? clamp(100*(Date.parse(dashboard.now)-(end-span))/span) : p.elapsed_pct
  if (elapsed===0) return t('账期开始','Cycle started')
  const ratio = used/elapsed
  // 消耗比恰好落在 ±4% 边界时，除法的末位误差不应改变判定。
  if (ratio>1.04+Number.EPSILON && elapsed<100) {
    const windowHours = span>0 ? span/3600000 : secondsLeft(p.deadline)/36/(100-elapsed)
    const hours = (1-1/ratio)*windowHours
    return t(`预计提前 ${num(+hours.toFixed(1))}h 耗尽`,`Empty ${num(+hours.toFixed(1))}h early`)
  }
  if (ratio<.96-Number.EPSILON) return t(`预计富余 ${Math.round(100*(1-ratio))}%`,`${Math.round(100*(1-ratio))}% projected surplus`)
  return t('消耗同步','On pace')
}
function rowStart(p,classes='') {
  const active = p.id === selected
  return `<article class="card pool-row ${classes}${esc(p.status)}" data-pool="${esc(p.id)}"
    tabindex="${active?0:-1}" aria-label="${esc(p.name)} · ${t('查看趋势','View trend')}" aria-current="${active}">`
}
function identity(p) {
  return `<div class="identity">${avatar(p)}<div><h3>${esc(p.name)}</h3>
    <div class="caption">${windowLabel(p)} ${pill(p.status)}${p.dispatch_blocked?`<span class="blocked">${t('停派','Blocked')}</span>`:''}</div></div></div>`
}
function poolRow(p) {
  const reminder = !p.deadline && dashboard.alerts.find(a=>a.provider===p.id && secondsLeft(a.at)>0)
  const deadline = p.deadline || reminder?.at
  const timing = reminder ? t('重置提醒','Reset reminder') : pace(p)
  const offPeak = p.off_peak?.active ? `<span class="offpeak">${icon('bolt')}${t('闲时半价 50%','50% off-peak')}</span>` : ''
  const pass = p.reset_credits?`<small class="credit">${t('重置卡','Reset pass')} ×${esc(p.reset_credits)}</small>`:''
  const priceChange = p.off_peak && p.remaining_pct!=null ? `<small>${p.off_peak.active?t('半价结束','Ends'):t('半价开始','Starts')} ${countdown(p.off_peak.next_at)}</small>`:''
  return `${rowStart(p)}${identity(p)}
    <div class="burn-cell">${burnBar(p)}${priceChange}</div>
    <div class="value"><strong>${reading(p,true)}</strong>${offPeak}${pass}</div>
    <div class="cycle">${deadline?countdown(deadline):'—'}<small>${timing}</small></div>
    ${poolActions(p)}</article>`
}
function guardRow(p) {
  return `${rowStart(p,'guard ')}${identity(p)}
    <div class="value"><strong>${num(p.remaining)} / ${num(p.limit)}</strong> ${unit(p.unit)}</div>
    ${burnBar(p)}${p.deadline?countdown(p.deadline):''}${poolActions(p)}</article>`
}
function standbyRow(p) {
  const errors = {outdated:t('读数已过期','Outdated reading'),expired:t('账期已结束','Window ended'),
    missing_measurement:t('缺少有效读数','Reading missing'),timeout:t('采集超时','Timed out')}
  const hint = p.usage_only ? (p.error==='agy_disabled' ? t('未开启只读查询','Read-only query disabled') :
    t('请检查 agy 登录状态并刷新','Check agy sign-in and refresh')) :
    (p.error && p.error!=='unobserved' ? errors[p.error] || esc(p.error) : t('暂无有效读数','No reading yet'))
  return `${rowStart(p,'standby ')}${identity(p)}<small>${hint}</small>${poolActions(p)}</article>`
}
function matchesFilter(p,key) {
  if (key==='attention') return ['tight','surge_alert','renewal_soon','stale_unknown'].includes(p.status) || p.dispatch_blocked
  return key==='all' || key===p.kind
}
function renderPools() {
  const data = dashboard.pools
  const choices = {all:t('全部','All'),attention:t('需关注','Attention'),...kinds()}
  $('#filters').innerHTML = Object.entries(choices).map(([key,name]) =>
    `<button data-action="filter" data-id="${key}" aria-pressed="${filter===key}">${name}<span>${data.filter(p=>matchesFilter(p,key)).length}</span></button>`).join('')
  const term = search.trim().toLowerCase()
  const pools = data.filter(p=>matchesFilter(p,filter) && `${p.name} ${p.id}`.toLowerCase().includes(term))
  if (pools.length && !pools.some(p=>p.id===selected)) {
    selected = (pools.find(p=>p.status!=='stale_unknown') || pools[0]).id
    chart()
  }
  const active = pools.filter(p=>p.status!=='stale_unknown')
  const standby = pools.filter(p=>p.status==='stale_unknown')
  const vendors = new Map()
  for (const p of active.filter(p=>p.kind==='subscription')) {
    const family = familyOf(p)
    if (!vendors.has(family)) vendors.set(family,[])
    vendors.get(family).push(p)
  }
  const funds = active.filter(p=>['api_cash','expiring_grant'].includes(p.kind))
  const guards = active.filter(p=>p.kind==='local_guardrail')
  const parts = []
  for (const [family,group] of vendors) {
    group.sort((a,b)=>(a.window_hours||Infinity)-(b.window_hours||Infinity))
    parts.push(`<section class="group">
      <h2>${esc(familyNames[family]||group[0].name)}<small>${kinds().subscription}</small></h2>
      ${group.map(poolRow).join('')}</section>`)
  }
  if (funds.length) parts.push(`<section class="group"><h2>${icon('wallet')}${t('API 资金与赠金','API cash and grants')}</h2>
    ${funds.map(poolRow).join('')}</section>`)
  if (guards.length) parts.push(`<section class="group"><h2>${icon('shield')}${kinds().local_guardrail}</h2>
    <div class="guards">${guards.map(guardRow).join('')}</div></section>`)
  if (standby.length) {
    const open = standbyOpen ?? (!active.length || filter==='attention' || Boolean(term))
    parts.push(`<section class="group standby-group">
      <button class="standby-toggle" data-action="toggle-standby" aria-expanded="${open}">
        ${icon('down')}${t('待校准','Unknown')} · ${standby.length}
        <span>${open?t('收起','Collapse'):t('展开','Expand')}</span></button>
      ${open?standby.map(standbyRow).join(''):''}</section>`)
  }
  $('#pools').innerHTML = parts.join('') || `<div class="empty">${t('没有符合条件的额度池','No matching pools')}</div>`
  const visibleRows = [...$('#pools').querySelectorAll('[data-pool]')]
  if (visibleRows.length && !visibleRows.some(r => r.tabIndex === 0)) visibleRows[0].tabIndex = 0
}
function home() {
  const legend = t('条=余量 · 竖标=剩余账期','Bar = quota left · Line = time left')
  $('#view').innerHTML = `<div id="triage">${triage()}</div>
    <div class="workspace">
      <section class="matrix panel">
        <div class="tools">
          <div class="row heading"><h1>${t('额度矩阵','Quota matrix')}</h1><span class="legend">${legend}</span>
            <div class="actions">${btn('refresh',t('刷新额度','Refresh'),'refresh','primary')}
              ${btn('report',t('助手汇报','Import'),'upload','secondary')}
              ${btn('add',t('新增工具','Add tool'),'plus','secondary')}
              ${btn('manage',t('管理','Manage'),'settings','secondary')}</div></div>
          <div class="row toolbar"><div id="filters" role="group" aria-label="${t('筛选额度池','Filter pools')}"></div>
            <label class="search">${icon('search')}<input type="search" id="query" aria-label="${t('搜索工具','Search pools')}" placeholder="${t('搜索工具','Search pools')}" value="${esc(search)}"></label></div>
        </div>
        <div id="pools"></div>
      </section>
      <aside class="inspector"><section class="panel" id="trend" tabindex="-1"></section>${timeline()}</aside>
    </div>`
  $('#query').oninput = e => { search=e.target.value; standbyOpen=null; renderPools() }
  const inspect = row=>{
    selectPool(row.dataset.pool)
    if (matchMedia('(max-width: 1080px)').matches) {
      $('#trend').focus({preventScroll:true})
      $('#trend').scrollIntoView({block:'start'})
    }
  }
  $('#pools').onclick = e=>{
    const row = e.target.closest('[data-pool]')
    if (row && !e.target.closest('button')) inspect(row)
  }
  $('#pools').onkeydown = e=>{
    if (!e.target.matches('[data-pool]')) return
    if (['Enter',' '].includes(e.key)) {
      e.preventDefault()
      inspect(e.target)
    } else if (['ArrowDown','ArrowUp','Home','End'].includes(e.key)) {
      e.preventDefault()
      const rows = [...$('#pools').querySelectorAll('[data-pool]')]
      const cur = rows.indexOf(e.target)
      if (cur < 0 || !rows.length) return
      const next = e.key==='Home' ? 0 : e.key==='End' ? rows.length-1 :
        (cur + (e.key==='ArrowDown' ? 1 : -1) + rows.length) % rows.length
      rows[next].focus()
      selectPool(rows[next].dataset.pool)
    }
  }
  chart()
  renderPools()
}

function banners() {
  if (demo) return `<div class="sandbox">${icon('shield')}<strong>${t('演练沙盒','Demo sandbox')}</strong>
    <span>${t('仅使用内存数据，已暂停本页同步。','Simulated data · Page sync paused.')}</span>
    ${btn('demo',t('退出演练','Exit demo'),'close','link')}</div>`
  if (view==='home' && dashboard.pools.every(p=>p.status==='stale_unknown')) return `<div class="welcome">
    ${icon('radio')}<span>${t('暂无有效读数。校准一个工具，或先用演练数据体验。','No readings yet. Calibrate a pool or explore sample data.')}</span>
    ${btn('demo',t('进入演练','Try demo'),'arrow','link')}</div>`
  return ''
}
function render() {
  const d = dashboard
  root.lang = lang === 'zh' ? 'zh-CN':'en'
  root.dataset.status = d.status
  $('#nav').setAttribute('aria-label',t('视图','Views'))
  $('#nav').innerHTML = btn('home',t('配额台','Dashboard'),'grid') + btn('radar',t('重置雷达','Reset radar'),'radar') +
    btn('tokens',t('Token 消耗','Tokens'),'tokens')
  $(`#nav [data-action="${view}"]`).setAttribute('aria-current','page')
  $('#preferences').setAttribute('aria-label',t('工具','Tools'))
  $('#preferences').innerHTML = btn('recommend',t('调度问路','Dispatch'),'route') + btn('digest',t('飞书晚报','Digest'),'mail') +
    `<button data-action="command" class="hotkey" aria-label="${t('打开指令面板','Open commands')}">${icon('search')}<kbd>Ctrl K</kbd></button>` +
    btn('demo',demo?t('演练中','Demo on'):t('演练沙盒','Demo'),'rocket','demo-btn') +
    btn('theme',t('切换主题','Switch theme'),root.dataset.theme==='dark'?'sun':'moon','icon-only') +
    btn('lang',t('EN','中文'),'globe')
  $('#alerts').innerHTML = banners()
  if (view==='home') home()
  else if (view==='tokens') tokens()
  else radar()
  $('#footer').innerHTML = `<span>${dot}${demo?t('演练沙盒 · 仅浏览器内存','Demo · In memory only'):d.external?t('本机运行 · 外部采集已开启','Local · External sources enabled'):d.allow_agy_usage?t('本机运行 · 仅查询 Antigravity','Local · Antigravity only'):t('本机运行 · 离线模式','Local · Offline')}</span>
    <span>${t('北京时间','Beijing time')} · UTC+8</span>
    <span>${t('上次刷新','Refreshed')} · ${stamp(d.refreshed_at)}</span>`
  clearInterval(clockTimer)
  tick()
  clockTimer = setInterval(tick,1000)
}

const tokenColors = {codex:'var(--blue)',antigravity:'var(--indigo)',grok:'var(--teal)',dsh:'var(--amber)'}
const compact = new Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1})
const tok = n => n == null ? '—' : compact.format(n)
const tokenValue = n => `<span title="${num(n)}">${tok(n)}</span>`
const tokenDot = id => `<i class="dot" style="color:${tokenColors[id]}"></i>`
const tokenOrigins = () => ({desktop:t('桌面客户端','Desktop'),cli:'CLI',unknown:t('未知','Unknown')})

function tokenChip(pool) {
  const today = dashboard.token_usage_today
  if (!today?.enabled || pool.kind==='local_guardrail') return ''
  const text = `${pool.id} ${pool.name} ${pool.source||''}`.toLowerCase()
  const family = vendorFamily(text)
  const id = family==='deepseek' || text.includes('dsh') ? 'dsh' :
    text.includes('agy') ? 'antigravity' : text.includes('chatgpt') ? 'codex' : family
  if (!Object.hasOwn(tokenColors,id)) return ''
  const value = today.by_vendor?.[id]
  if (value == null) return ''
  return `<button class="token-chip" data-action="tokens" data-id="${esc(id)}" title="${num(value)} tokens">
    ${icon('tokens')}${tok(value)} tok</button>`
}

function tokenKpis({totals, vendors}) {
  const known = vendors.filter(v=>v.total!=null).length
  const metric = (title,value,sub,symbol,color)=>`<article class="panel token-kpi" style="--accent:var(--${color})">
    <div class="row">${title}${icon(symbol)}</div><strong>${known?value:'—'}</strong><small>${sub}</small></article>`
  const pct = totals.cache_hit_pct == null ? '—' : num(totals.cache_hit_pct)+'%'
  return `<div class="token-kpis">
    ${metric(t('Token 总量','Total tokens'),tokenValue(totals.total),
      t('缓存写入','Cache writes')+' · '+tokenValue(known?totals.cache_write:null),'stack','blue')}
    ${metric(t('输入','Input'),tokenValue(totals.input),t('缓存命中率','Cache hit rate')+' · '+pct,'target','indigo')}
    ${metric(t('输出','Output'),tokenValue(totals.output),
      t('其中推理','Reasoning')+' · '+tokenValue(known?totals.reasoning:null),'route','teal')}
    ${metric(t('活跃来源','Active sources'),totals.active_vendors+' / 4',
      t(`${known} 个来源有数据`,`${known} source${known===1?'':'s'} reporting`),'radio','amber')}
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
      <span class="pill ${v.status==='ok'?'healthy':v.status==='error'?'tight':'stale_unknown'}">${statuses[v.status]}${cached?t(' · 缓存',' · Cached'):''}</span></div>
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
    return `<g tabindex="0" role="button" class="contact ${h<=6?'surge_alert':item.source==='aihot'?'public':'personal'}"
        data-contact="${i}" aria-label="${esc(item.title)} ${stamp(item.at)}" transform="translate(${x} ${y})">
      <circle r="15" fill="transparent" stroke="none"/><circle r="10" class="ping" fill="none"/>
      <circle r="5" fill="currentColor" stroke="var(--surface)" stroke-width="1.5"/>
    </g>`
  }).join('')
  return `<div class="sonar"><svg viewBox="0 0 360 360" fill="none" stroke="currentColor">
    <g class="range">${rings}
      <path d="M24 180H336M180 24V336M70 70L290 290M70 290L290 70" stroke-dasharray="3 5"/>
      <path d="${ticks(180,167,48,4)}"/>
    </g><circle cx="180" cy="180" r="3" fill="currentColor"/>${points}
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
    <div class="actions">
    ${btn('add-card',t('登记重置卡','Add reset card'),'plus','secondary')}
    ${btn('refresh',t('刷新','Refresh'),'refresh','primary')}</div></div>
    <div class="radar-grid">
      <section class="panel scope">
        <div class="row"><h2>${icon('radar')}${t('未来 24 小时','Next 24 hours')}</h2><small>${pad(contacts.length)} ${t('个信号','signals')}</small></div>
        ${sonar(contacts)}<div id="contact-info" aria-live="polite"></div>
      </section>
      <section class="panel plan ${alerts.length?'surge':''}"><h2>${icon('bolt')}${t('优先任务','Priority tasks')}</h2>
        ${plans||`<p class="hint">${t('暂无紧急窗口','No urgent windows')}</p>`}</section>
      <section class="panel intel"><h2>${icon('pulse')}AIHOT · ${t('来源状态','Monitor')}</h2>
        <div class="heartbeat ${!fresh||r.outage?'warning':''}">${dot}<b>${esc(r.error||(!fresh?t('待校准','Unknown'):m?.status||t('已更新','Updated')))}</b>
          <span>${t('核验','Verified')} ${stamp(m?.last_verified_at||r.updated_at)}</span></div>
        ${feedPills}
        <div class="row"><span>${t('待确认','Pending')} <b>${m?.pending_count??'—'}</b></span>
          <span>${t('保留窗口','Held windows')} <b>${m?.held_window_count??'—'}</b></span></div>
        ${r.outage?`<p class="warning">${t('服务异常','Outage')}${r.outage.feed?` (${esc(r.outage.feed)})`:''} · ${esc(r.outage.status)} ${stamp(r.outage.started_at)}</p>`:''}
        <h2>${icon('radio')}${t('近期重置','Recent resets')}</h2>${recent||missing}
        <h2>${icon('globe')}${t('官方动态','Official signals')}</h2>${signals||missing}</section>
      <section class="panel schedule"><h2>${icon('clock')}${t('个人重置卡与公开预告','Cards and announcements')}</h2>
        ${events||missing}</section>
    </div>`
  function highlight(i) {
    const a = contacts[i]
    $('#contact-info').innerHTML = a ?
      `<b>${esc(a.title)}</b><span>${stamp(a.at)} · ${countdown(a.at)}</span>` :
      t('未来 24 小时暂无信号','No signals within 24 hours')
    document.querySelectorAll('[data-contact]').forEach((node,j)=>node.classList.toggle('lit',j===i))
  }
  for (const node of document.querySelectorAll('[data-contact]')) {
    node.onfocus = node.onpointerenter = node.onclick = ()=>highlight(Number(node.dataset.contact))
    node.onkeydown = e=>{
      if (e.key==='Enter' || e.key===' ') {
        e.preventDefault()
        highlight(Number(node.dataset.contact))
      }
    }
  }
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
    {id:'codex',name:'Codex · Weekly',status:'surge_alert',remaining_pct:68,window_hours:168,deadline:at(4),surge_window:true,reset_credits:1},
    {id:'grok',name:'Grok Build',status:'surplus',remaining_pct:78,window_hours:168,deadline:at(51),public_only:true},
    {id:'agy',name:'Antigravity',status:'healthy',remaining_pct:64,window_hours:5,deadline:at(3.2)},
    {id:'cash',name:'DeepSeek API',kind:'api_cash',unit:'CNY',remaining:'328.60',off_peak:money,public_only:true},
    {id:'grant',name:'DeepSeek · Grant',kind:'expiring_grant',unit:'CNY',remaining:'86.40',
      off_peak:money,public_only:true,deadline:at(52),expires_at:at(52)},
    {id:'agy-rounds',name:'Antigravity · Daily',kind:'local_guardrail',unit:'rounds',remaining:'2',limit:4},
    {id:'codex-rounds',name:'Codex · Daily',kind:'local_guardrail',unit:'rounds',remaining:'3',limit:6},
    {id:'codex-short',name:'Codex · 5h',remaining_pct:48,window_hours:5,deadline:at(2.8)},
  ].map((row,i)=>{
    const p = {kind:'subscription',unit:'%',status:'healthy',updated_at:at(-.035),...row}
    if (p.limit) Object.assign(p,{remaining_pct:100*p.remaining/p.limit,window_hours:24,deadline:at(12)})
    if (p.remaining_pct!=null) {
      p.used_pct = 100-p.remaining_pct
      p.remaining ??= String(p.remaining_pct)
      p.elapsed_pct = 100*(1-(Date.parse(p.deadline)-demoStart)/3600000/p.window_hours)
    }
    p.source = ['Codex CLI','Grok CLI','Antigravity','DeepSeek','DeepSeek','Local','Local','Codex CLI'][i]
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
    ledgers:{subscriptions:{count:4,unknown:0},guardrails:{count:2,unknown:0},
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
  if (!dashboard) {
    $('#view').innerHTML = `<section class="panel empty" role="alert">${t('无法读取本地额度。','Could not load local quotas.')}
      ${btn('retry',t('重试','Retry'),'refresh','secondary')}</section>`
  } else if (dialog.open) {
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
    $('.form-error').hidden = true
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

// 预览只读当前快照，沿用后端的可用量、任务限制及双窗口判定。
function previewRanking(values) {
  const recommendations = [], blocked = []
  const cost = Number(values.estimate || 0)
  const targetUnit = values.unit || (cost ? '%' : '')
  const pairIds = ['antigravity','antigravity-week']
  const paired = dashboard.pools.some(p=>p.usage_only && pairIds.includes(p.id))
  const windows = []
  for (const p of dashboard.pools) {
    const reasons = []
    if (p.dispatch_blocked) reasons.push('agy_pair_not_ready')
    if (values.privacy==='private' && p.public_only) reasons.push('private_data')
    if (p.kind==='api_cash' && !values.cash_authorized) reasons.push('cash_unauthorized')
    if (p.kind==='local_guardrail') reasons.push('guardrail_only')
    if (p.tasks?.length && !p.tasks.includes(values.task_type)) reasons.push('unsupported_task')
    if (p.status==='tight' || p.status==='stale_unknown') reasons.push(p.status)
    if (targetUnit && p.unit!==targetUnit) reasons.push('unit_mismatch')
    const available = Object.hasOwn(p,'available') ? p.available : p.remaining
    const availNum = (available === '' || available == null) ? NaN : Number(available)
    if (!Number.isFinite(availNum) || availNum < cost || availNum <= 0) reasons.push('insufficient_budget')
    if (reasons.length) blocked.push({id:p.id,reasons})
    else {
      const bonuses = {surge_window:p.surge_window?100:0,surplus:p.status==='surplus' && p.non_rollover!==false?40:0,
        off_peak:p.off_peak?.active?15:0,non_cash:p.kind!=='api_cash'?20:0,specialized:p.tasks?.length?5:0}
      const target = paired && pairIds.includes(p.id) ? windows : recommendations
      target.push({id:p.id,reasons:Object.keys(bonuses).filter(k=>bonuses[k]),
        score:Object.values(bonuses).reduce((a,b)=>a+b,0)})
    }
  }
  if (windows.length===2) recommendations.push(windows.find(r=>r.id===pairIds[0]))
  else if (windows.length) blocked.push({id:windows[0].id,reasons:['agy_pair_not_ready']})
  recommendations.sort((a,b)=>b.score-a.score || (a.id<b.id?-1:1))
  return {recommendations,blocked}
}
function recommend() {
  const unitOptions = {'':t('不限（全池对比）','Any unit'),'%':'% · '+t('订阅比例','Percent'),'CNY':'CNY · '+t('人民币','CNY'),'USD':'USD · '+t('美元','USD')}
  let latestQuery = 0
  const choices = `<div class="presets">${Object.entries(presetLabels()).map(([id,label])=>
    `<button type="button" data-preset="${id}">${label}</button>`).join('')}</div>`
  async function runQuery(values) {
    const req = {
      task_type: values.task_type || 'general',
      privacy: values.privacy || 'public',
      estimate: Number(values.estimate || 0),
      unit: values.unit || null,
      cash_authorized: Boolean(values.cash_authorized),
    }
    const target = $('#result')
    const request = ++latestQuery
    const result = demo ? previewRanking(req) : await api('recommend',req)
    if (!target.isConnected || request!==latestQuery) return
    function ranked(rows) {
      return rows.map(r=>`<div class="entry"><div class="row"><b>${poolName(r.id)}</b><strong>${r.score??''}</strong></div>
        ${r.score!=null?scoreBar(r.score):''}
        ${r.reasons.map(key=>`<span class="tag ${r.score==null?'blocked':''}">${esc(reason(key))}</span>`).join('')}</div>`).join('')||`<p class="hint">${t('暂无匹配项','None')}</p>`
    }
    target.innerHTML=`<h3>PAIOS · ${t('优先顺序','Ranked')}</h3>${ranked(result.recommendations)}
      <h3>${t('已拦截','Blocked')}</h3>${ranked(result.blocked)}`
  }
  modal(t('调度推荐（PAIOS 问路）','Dispatch advisor (PAIOS)'),
    choices +
    pair(field('task_type',t('任务类型','Task type'),'text','general','required'),
      select('privacy',t('数据隐私','Privacy'),{public:t('公开','Public'),private:t('私密','Private')}))+
    pair(field('estimate',t('预估用量','Estimate'),'number',0,'min="0" step="any" required'),
      select('unit',t('用量单位','Unit'),unitOptions,''))+
    check('cash_authorized',t('允许推荐付费现金池','Include paid cash pools'),false)+
    `<div class="hint">${t('仅问路，不占额、不执行任务。','Read only. No reservations or execution.')}</div><div id="result"></div>`,
    t('重新查询','Dispatch'),async values=>{
      values.cash_authorized = form.elements.cash_authorized.checked
      await runQuery(values)
    })
  form.querySelectorAll('[data-preset]').forEach(button=>{
    button.onclick = () => {
      const values = presets[button.dataset.preset]
      for (const [name,value] of Object.entries(values)) {
        const field = form.elements[name]
        if (field.type==='checkbox') field.checked = value
        else field.value = value
      }
      runQuery(values).catch(failure)
    }
  })
  runQuery(presets.general).catch(failure)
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
  const copied = dialog.open && $('#copied')
  if (copied) {
    copied.textContent = t('已复制','Copied')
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
  selected = search = ''
  filter = radarFeed = 'all'
  standbyOpen = null
  dispatchOpen = false
  preset = 'general'
  $('#toast').hidden = true
  navigation('home')
}
function updateTriage(action) {
  $('#triage').innerHTML = triage()
  tick()
  $(`#triage [data-action="${action}"]${action==='preset'?'[aria-pressed=true]':''}`)?.focus({preventScroll:true})
}
const actions = {
  retry:reload, close:()=>dialog.close(), manage, digest, recommend, calibrate, edit:editor, add:()=>editor(), command,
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
  filter:id=>{
    filter=id
    standbyOpen=null
    renderPools()
    $('#filters [aria-pressed=true]').focus({preventScroll:true})
  },
  'toggle-standby':()=>{
    standbyOpen=$('.standby-toggle').getAttribute('aria-expanded')!=='true'
    renderPools()
    $('.standby-toggle').focus({preventScroll:true})
  },
  'toggle-dispatch':()=>{dispatchOpen=!dispatchOpen;updateTriage('toggle-dispatch')},
  preset:id=>{preset=id;updateTriage('preset')},
  matrix:()=>($('#pools [aria-current=true]') || $('#query')).focus(),
  'radar-feed':id=>{radarFeed=id;radar()},
  theme:()=>{localStorage.theme=root.dataset.theme=root.dataset.theme==='dark'?'light':'dark';render()},
  lang:()=>{
    $('#toast').hidden=true
    localStorage.lang=lang=lang==='zh'?'en':'zh'
    if (demo) dashboard=scenario()
    render()
  },
  report:()=>modal(t('助手汇报','Import'),targets()+
    `<label>${t('汇报文本或 JSON','Report text or JSON')}<textarea name="report" required maxlength="10000" placeholder="${t('剩余 62%，2 小时 30 分后重置','62% remaining, resets in 2h 30m')}"></textarea></label>`,
    t('导入汇报','Import'),async values=>{await api('ingest',values);await saved()}),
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
    const m = /^(\d+)-(\d+)$/.exec(id || '')
    if (!m) return
    const a = dashboard.alerts[+m[1]]
    const task = a?.plan?.[+m[2]]
    if (!task) return
    const name = dashboard.pools.find(p=>p.id===a.provider)?.name || a.provider || ''
    await copy(`${demo?'[DEMO SANDBOX] ':''}${name} · ${task.title} · ${t('请在重置前完成并汇报结果','Complete before reset and report results')} (${stamp(a.at,true)} CST)`)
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
  if (!dashboard && action!=='retry') return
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
    ['home',t('配额台','Dashboard'),'grid'],['radar',t('重置雷达','Reset radar'),'radar'],
    ['tokens',t('Token 消耗','Tokens'),'tokens'],
    ['recommend',t('调度问路','Dispatch'),'route'],['digest',t('飞书晚报预览','Digest preview'),'mail'],
    ['refresh',t('刷新额度','Refresh pools'),'refresh'],['demo',demo?t('退出演练','Exit demo'):t('进入演练沙盒','Enter demo sandbox'),'rocket'],
    ['theme',t('切换深浅主题','Switch theme'),'moon'],['lang',t('切换语言 · English','Language · 中文'),'globe'],
    ['copy-digest',t('复制飞书日报','Copy Lark digest'),'copy'],
    ...dashboard.pools.filter(p=>!p.usage_only).map(p=>['calibrate',t('校准','Calibrate')+' · '+p.name,'target',p.id])
  ]
  palette.setAttribute('aria-label',t('指令面板','Command palette'))
  palette.innerHTML = `<div class="finder">${icon('search')}
    <input aria-label="${t('搜索指令','Search commands')}" role="combobox" aria-controls="commands" aria-expanded="true" autocomplete="off"
      placeholder="${t('搜索指令、工具或视图…','Search commands, tools or views…')}"><kbd>ESC</kbd></div>
    <div id="commands" role="listbox"></div>
    <div class="guide"><span>↑ ↓ ${t('选择','Navigate')}</span><span>↵ ${t('执行','Run')}</span><b>${t('指令面板','Command palette')}</b></div>`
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

document.addEventListener('error',e=>{
  const img = e.target
  if (!(img instanceof HTMLImageElement)) return
  const wrap = img.closest('.avatar[data-family]')
  if (!wrap) return
  const family = wrap.dataset.family || ''
  const glyph = demoBrands[family]
  wrap.style.background = ''
  if (familyNames[family]) wrap.classList.add(family)
  wrap.setAttribute('aria-hidden','true')
  if (glyph) wrap.innerHTML = `<svg viewBox="${glyph.viewBox}" fill="${glyph.fill}" aria-hidden="true"><path d="${glyph.d}"/></svg>`
  else wrap.textContent = Array.from(String(wrap.dataset.name || '?'))[0] || '?'
},true)
setInterval(()=>{
  if (!demo && !inFlight && !dialog.open && !palette.open && !document.hidden && document.activeElement!==$('#query'))
    reload().catch(failure)
},60000)
reload().catch(failure)
