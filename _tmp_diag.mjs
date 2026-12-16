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
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id) }
    }
    ws.onerror = (e) => reject(e)
    ws.onopen = () => {
      const send = (method, params = {}) => new Promise((res) => {
        const mid = ++id; pending.set(mid, res)
        ws.send(JSON.stringify({ id: mid, method, params }))
      })
      resolve({ send, ws })
    }
  })
}
async function evalJs(send, expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
  if (r.result?.exceptionDetails) return { __err: r.result.exceptionDetails.text }
  return r.result?.result?.value
}
async function main() {
  const { send, ws } = await connect(await getPageWs())
  await send('Runtime.enable')

  console.log('location =', await evalJs(send, 'location.href'))
  const ls = await evalJs(send, `Object.keys(localStorage).map(k => k + ' = ' + (localStorage.getItem(k)||'').slice(0,80))`)
  console.log('localStorage:', JSON.stringify(ls, null, 0))

  const probe = await evalJs(send, `
    (async () => {
      const out = {};
      out.tokenKeys = Object.keys(localStorage).filter(k => k.includes('token') || k.includes('user') || k.includes('apc'));
      const token = localStorage.getItem('apc_token_product-a') || localStorage.getItem('apc_access_token');
      out.token = token ? token.slice(0,30)+'...' : null;
      const uid = 'usr_0af09ce9b88741ad83582471';
      const tryFetch = async (url, headers) => {
        try {
          const r = await fetch(url, { headers });
          const text = await r.text();
          return { status: r.status, body: text.slice(0,200) };
        } catch (e) { return { err: String(e) }; }
      };
      out.withToken = await tryFetch('/api/engine/v1/threads?uid='+uid, { Authorization: 'Bearer '+token });
      out.noToken = await tryFetch('/api/engine/v1/threads?uid='+uid, {});
      out.defaultUser = await tryFetch('/api/engine/v1/threads?uid=default-user', { Authorization: 'Bearer '+token });
      return out;
    })()
  `)
  console.log('probe:', JSON.stringify(probe, null, 2))
  ws.close(); process.exit(0)
}
main().catch(e => { console.error('ERR', e); process.exit(1) })