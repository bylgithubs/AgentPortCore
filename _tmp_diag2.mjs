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
    const requests = []
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.method === 'Network.requestWillBeSent') {
        const u = msg.params.request.url
        if (u.includes('/v1/')) requests.push({ url: u, headers: msg.params.request.headers })
      }
      if (msg.method === 'Network.responseReceived' && msg.params.response.url.includes('/v1/')) {
        const r = requests.find(x => x.url === msg.params.response.url)
        if (r) r.status = msg.params.response.status
      }
      if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id) }
    }
    ws.onerror = (e) => reject(e)
    ws.onopen = () => {
      const send = (method, params = {}) => new Promise((res) => {
        const mid = ++id; pending.set(mid, res)
        ws.send(JSON.stringify({ id: mid, method, params }))
      })
      resolve({ send, ws, requests })
    }
  })
}
async function evalJs(send, expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
  if (r.result?.exceptionDetails) return { __err: r.result.exceptionDetails.text }
  return r.result?.result?.value
}
async function main() {
  const { send, ws, requests } = await connect(await getPageWs())
  await send('Network.enable')
  await send('Page.enable')
  await send('Runtime.enable')

  console.log('=== 刷新前 location ===', await evalJs(send, 'location.href'))
  requests.length = 0
  await send('Page.reload', { ignoreCache: true })
  await sleep(5000)

  console.log('=== 刷新后 location ===', await evalJs(send, 'location.href'))
  console.log('=== /v1/ 请求捕获 ===')
  for (const r of requests) {
    const auth = r.headers['Authorization'] ? 'HAS_AUTH' : 'NO_AUTH'
    console.log(`  ${r.status || '?'} ${auth} ${r.url.slice(0,90)}`)
  }
  console.log('=== DOM 状态 ===')
  const dom = await evalJs(send, `
    (() => {
      const q = (s) => document.querySelector(s)
      return {
        userText: q('.user-name')?.innerText || null,
        loading: !!q('.session-loading'),
        empty: q('.session-empty')?.innerText || null,
        itemCount: document.querySelectorAll('.session-item').length,
        hasNewBtn: !!q('.new-btn'),
      }
    })()
  `)
  console.log(JSON.stringify(dom, null, 2))

  console.log('=== 手动检查 localStorage user 缓存 ===')
  console.log(await evalJs(send, `localStorage.getItem('apc_user_product-a')`))

  ws.close(); process.exit(0)
}
main().catch(e => { console.error('ERR', e); process.exit(1) })