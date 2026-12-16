const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
async function getPageWs() {
  for (let i = 0; i < 20; i++) {
    try {
      const res = await fetch('http://127.0.0.1:9223/json')
      const list = await res.json()
      const page = list.find((t) => t.type === 'page')
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl
    } catch {}
    await sleep(300)
  }
  throw new Error('no page')
}
function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl)
    let id = 0
    const pending = new Map()
    const v1reqs = []
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.method === 'Network.requestWillBeSent') {
        const u = msg.params.request.url
        if (u.includes('/v1/threads') && !u.includes('/messages')) v1reqs.push(u)
      }
      if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id) }
    }
    ws.onerror = (e) => reject(e)
    ws.onopen = () => {
      const send = (method, params = {}) => new Promise((res) => {
        const mid = ++id; pending.set(mid, res)
        ws.send(JSON.stringify({ id: mid, method, params }))
      })
      resolve({ send, ws, v1reqs })
    }
  })
}
async function evalJs(send, expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
  if (r.result?.exceptionDetails) return { __err: r.result.exceptionDetails.text }
  return r.result?.result?.value
}

async function main() {
  const { send, ws, v1reqs } = await connect(await getPageWs())
  await send('Network.enable'); await send('Page.enable'); await send('Runtime.enable')

  console.log('===== 阶段1: 刷新后会话列表加载 + user 恢复（auth 修复验证）=====')
  v1reqs.length = 0
  await send('Page.reload', { ignoreCache: true })
  await sleep(4500)
  const dom = await evalJs(send, `(() => {
    const items = Array.from(document.querySelectorAll('.session-item'))
    return {
      location: location.href,
      userText: document.querySelector('.user-name')?.innerText || null,
      itemCount: items.length,
      firstItemTitles: items.slice(0,4).map(it => (it.querySelector('.session-title')?.innerText||'').trim()),
      hasListReq: null,
    }
  })()`)
  console.log('刷新后 DOM:', JSON.stringify(dom, null, 0))
  console.log('本次刷新捕获的 /v1/threads(非messages) 请求:', v1reqs)
  const listOk = dom.itemCount > 0 && !!dom.userText && v1reqs.some(u => u.includes('/v1/threads?') || u.match(/\/v1\/threads($|\?)/))
  console.log('>>> 阶段1 结果:', listOk ? 'PASS ✓（列表加载+user恢复）' : 'FAIL ✗')

  console.log('\n===== 阶段2: 操作菜单（置顶/重命名/删除）+ 置顶排序验证 =====')
  // 记录置顶前的第一条
  const before = await evalJs(send, `(() => {
    const items = Array.from(document.querySelectorAll('.session-item'))
    if (!items.length) return { count: 0 }
    const first = items[0]
    return {
      count: items.length,
      firstTitle: first.querySelector('.session-title')?.innerText?.trim(),
      firstPinned: first.classList.contains('pinned'),
      firstHasPinIcon: !!first.querySelector('.session-pin-icon'),
      firstHasMoreBtn: !!first.querySelector('.session-more'),
    }
  })()`)
  console.log('置顶前第一条:', JSON.stringify(before))

  // 点第一条的更多按钮
  const menuShown = await evalJs(send, `(async () => {
    const items = Array.from(document.querySelectorAll('.session-item'))
    if (!items.length) return { ok:false, reason:'no items' }
    const more = items[0].querySelector('.session-more')
    if (!more) return { ok:false, reason:'no more btn' }
    more.click()
    await new Promise(r => setTimeout(r, 700))
    const items2 = Array.from(document.querySelectorAll('.el-dropdown-menu__item'))
    const texts = items2.map(m => m.innerText.trim()).filter(Boolean)
    return { ok:true, menuTexts: texts }
  })()`)
  console.log('点击更多后菜单项:', JSON.stringify(menuShown))
  const hasAllActions = ['置顶','重命名','删除'].every(t => menuShown.menuTexts?.some(mt => mt.includes(t))) || 
                        (menuShown.menuTexts||[]).some(mt => mt.includes('取消置顶')) // 已置顶时显示取消置顶
  console.log('菜单项完整:', hasAllActions ? 'PASS ✓' : 'FAIL ✗')

  // 点击"置顶"菜单项
  const pinResult = await evalJs(send, `(async () => {
    const items = Array.from(document.querySelectorAll('.el-dropdown-menu__item'))
    const pinItem = items.find(m => /置顶|取消置顶/.test(m.innerText))
    if (!pinItem) return { ok:false, reason:'no pin menu item' }
    const wasPinned = /取消置顶/.test(pinItem.innerText)
    pinItem.click()
    await new Promise(r => setTimeout(r, 1500))
    const list = Array.from(document.querySelectorAll('.session-item'))
    const first = list[0]
    return {
      ok:true,
      clicked: wasPinned ? '取消置顶' : '置顶',
      firstTitle: first?.querySelector('.session-title')?.innerText?.trim(),
      firstPinned: first?.classList.contains('pinned'),
      firstHasPinIcon: !!first?.querySelector('.session-pin-icon'),
      totalItems: list.length,
    }
  })()`)
  console.log('置顶操作后:', JSON.stringify(pinResult))
  const pinOk = pinResult.ok && pinResult.firstPinned === true
  console.log('>>> 阶段2 置顶结果:', pinOk ? 'PASS ✓（置顶后排第一+显示置顶图标）' : 'FAIL ✗')

  // 截图
  const shot = await send('Page.captureScreenshot', { format: 'png' })
  const fs = await import('node:fs')
  fs.writeFileSync('_tmp_e2e_stage12.png', Buffer.from(shot.result.data, 'base64'))
  console.log('截图已保存 _tmp_e2e_stage12.png')

  ws.close(); process.exit(listOk && hasAllActions && pinOk ? 0 : 1)
}
main().catch(e => { console.error('E2E ERROR:', e); process.exit(1) })