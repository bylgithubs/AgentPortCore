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
  throw new Error('no page target')
}

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl)
    let id = 0
    const pending = new Map()
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.id && pending.has(msg.id)) {
        pending.get(msg.id)(msg)
        pending.delete(msg.id)
      }
    }
    ws.onerror = (e) => reject(e)
    ws.onopen = () => {
      const send = (method, params = {}) =>
        new Promise((res) => {
          const mid = ++id
          pending.set(mid, res)
          ws.send(JSON.stringify({ id: mid, method, params }))
        })
      resolve({ send, ws })
    }
  })
}

async function evalJs(send, expr) {
  const r = await send('Runtime.evaluate', {
    expression: expr,
    returnByValue: true,
    awaitPromise: true,
    allowUnsafeEvalBlockedByDOM: false,
  })
  if (r.result?.exceptionDetails) {
    return { __err: r.result.exceptionDetails.text || 'exception', detail: r.result.exceptionDetails }
  }
  return r.result?.result?.value
}

async function main() {
  const wsUrl = await getPageWs()
  const { send, ws } = await connect(wsUrl)
  await send('Page.enable')
  await send('Runtime.enable')
  await send('Page.setLifecycleEventsEnabled', { enabled: true })

  console.log('[1] navigate to http://localhost/')
  await send('Page.navigate', { url: 'http://localhost/' })
  await sleep(3500)

  const loc = await evalJs(send, 'location.href')
  console.log('    location =', loc)

  // 探查登录页输入框
  const inputs = await evalJs(send, `
    Array.from(document.querySelectorAll('input')).map(i => ({
      type: i.type, placeholder: i.placeholder, name: i.name, className: i.className
    }))
  `)
  console.log('[2] inputs on page:', JSON.stringify(inputs, null, 0))

  const btns = await evalJs(send, `
    Array.from(document.querySelectorAll('button')).map(b => b.innerText.trim()).filter(Boolean)
  `)
  console.log('    buttons:', JSON.stringify(btns))

  // 登录：填写用户名密码，触发 input 事件，点击登录按钮
  const loginOk = await evalJs(send, `
    (() => {
      const setVal = (el, val) => {
        const proto = Object.getPrototypeOf(el);
        const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        setter.call(el, val);
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      };
      const inputs = Array.from(document.querySelectorAll('input'));
      const user = inputs.find(i => /user|账号|用户名|identifier/i.test(i.placeholder + i.name)) || inputs[0];
      const pass = inputs.find(i => i.type === 'password') || inputs[1];
      if (!user || !pass) return { ok:false, reason:'no inputs', n: inputs.length };
      setVal(user, 'user123');
      setVal(pass, 'user123');
      const btn = Array.from(document.querySelectorAll('button')).find(b => /登录|login|登 录/i.test(b.innerText));
      if (!btn) return { ok:false, reason:'no login btn' };
      btn.click();
      return { ok:true };
    })()
  `)
  console.log('[3] login trigger:', JSON.stringify(loginOk))
  await sleep(5000)

  const loc2 = await evalJs(send, 'location.href')
  console.log('    after login location =', loc2)

  // 验证会话列表
  const sessions = await evalJs(send, `
    (() => {
      const items = Array.from(document.querySelectorAll('.session-item'));
      return {
        count: items.length,
        moreBtns: items.filter(it => it.querySelector('.session-more')).length,
        pinIcons: items.filter(it => it.querySelector('.session-pin-icon')).length,
        titles: items.slice(0,6).map(it => it.innerText.replace(/\\n/g,' | ').trim().slice(0,60)),
      };
    })()
  `)
  console.log('[4] session list:', JSON.stringify(sessions, null, 0))

  // 验证更多按钮展开菜单
  const menu = await evalJs(send, `
    (async () => {
      const items = Array.from(document.querySelectorAll('.session-item'));
      if (!items.length) return { ok:false, reason:'no session items' };
      const more = items[0].querySelector('.session-more');
      if (!more) return { ok:false, reason:'no more btn on first item' };
      more.click();
      await new Promise(r => setTimeout(r, 600));
      const menuItems = Array.from(document.querySelectorAll('.el-dropdown-menu__item, .el-dropdown-menu .el-dropdown-menu__item'));
      // Element Plus renders dropdown menu in a teleport; query globally
      const all = Array.from(document.querySelectorAll('[class*="dropdown-menu"] [class*="dropdown-menu__item"], .el-popper .el-dropdown-menu__item'));
      const texts = (menuItems.length ? menuItems : all).map(m => m.innerText.trim()).filter(Boolean);
      return { ok:true, found: menuItems.length, texts };
    })()
  `)
  console.log('[5] dropdown menu after clicking more:', JSON.stringify(menu, null, 0))

  // 关闭菜单（按 Esc）
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape' })
  await sleep(300)

  // 截图保存
  const shot = await send('Page.captureScreenshot', { format: 'png' })
  const fs = await import('node:fs')
  fs.writeFileSync('_tmp_e2e_sessions.png', Buffer.from(shot.result.data, 'base64'))
  console.log('[6] screenshot saved -> _tmp_e2e_sessions.png')

  ws.close()
  process.exit(0)
}

main().catch((e) => { console.error('E2E ERROR:', e); process.exit(1) })