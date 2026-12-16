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
  await send('Page.enable'); await send('Runtime.enable')

  console.log('===== 阶段3: 问题1 验证 —— 新会话→提问→AI回复→刷新→停留当前会话 =====')

  // 1. 点击"新会话"
  const afterNew = await evalJs(send, `(async () => {
    const btn = document.querySelector('.new-btn')
    if (!btn) return { ok:false, reason:'no new-btn' }
    btn.click()
    await new Promise(r => setTimeout(r, 1500))
    return { ok:true, location: location.href, hasNewParam: location.search.includes('_new=1'), emptyState: !!document.querySelector('.empty-state') }
  })()`)
  console.log('1. 点击新会话后:', JSON.stringify(afterNew))

  // 2. 输入消息并发送
  const sent = await evalJs(send, `(async () => {
    const ta = document.querySelector('.chat-input-area textarea')
    if (!ta) return { ok:false, reason:'no textarea' }
    const setVal = (el, val) => {
      const proto = Object.getPrototypeOf(el)
      const setter = Object.getOwnPropertyDescriptor(proto, 'value').set
      setter.call(el, val)
      el.dispatchEvent(new Event('input', { bubbles: true }))
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }
    setVal(ta, '你好，请用一句话介绍你自己')
    await new Promise(r => setTimeout(r, 400))
    const btns = Array.from(document.querySelectorAll('.chat-input-area button'))
    const sendBtn = btns.find(b => /发送|send/i.test(b.innerText) && !b.disabled)
    if (!sendBtn) return { ok:false, reason:'no send btn (disabled?)', btnTexts: btns.map(b=>b.innerText.trim()) }
    sendBtn.click()
    return { ok:true }
  })()`)
  console.log('2. 发送触发:', JSON.stringify(sent))
  if (!sent.ok) { ws.close(); process.exit(1) }

  // 3. 等待 AI 回复完成（轮询最多 100s）
  let replyDone = false
  let lastMsgCount = 0
  for (let i = 0; i < 50; i++) {
    await sleep(2000)
    const st = await evalJs(send, `(() => {
      const msgs = document.querySelectorAll('.message')
      const running = document.querySelectorAll('.message.running, .message .typing, .message .is-loading').length
      const sendBtn = Array.from(document.querySelectorAll('.chat-input-area button')).find(b => /发送|send/i.test(b.innerText))
      const cancelBtn = Array.from(document.querySelectorAll('.chat-input-area button')).find(b => /取消|cancel|停止/i.test(b.innerText))
      return { msgCount: msgs.length, running, sendBtnExists: !!sendBtn, cancelBtnExists: !!cancelBtn, url: location.href }
    })()`)
    lastMsgCount = st.msgCount
    if (st.__err) { console.log('轮询出错', st.__err); continue }
    console.log(`  轮询 ${i+1}: msgCount=${st.msgCount} running=${st.running} sendBtn=${st.sendBtnExists} cancelBtn=${st.cancelBtnExists}`)
    // 回复完成标志：至少2条消息（user+assistant），无 running/typing，且发送按钮存在（非取消状态）
    if (st.msgCount >= 2 && st.running === 0 && st.sendBtnExists && !st.cancelBtnExists) {
      replyDone = true
      break
    }
  }
  console.log('3. AI 回复完成:', replyDone ? 'YES' : 'NO (超时)')
  if (!replyDone) { ws.close(); process.exit(1) }

  // 4. 验证 URL 中 _new 已清除
  const afterReply = await evalJs(send, `({
    location: location.href,
    hasNewParam: location.search.includes('_new=1'),
    msgCount: document.querySelectorAll('.message').length,
  })`)
  console.log('4. 回复后 URL（应无 _new）:', JSON.stringify(afterReply))
  const newCleared = !afterReply.hasNewParam
  console.log('   _new 已清除:', newCleared ? 'PASS ✓' : 'FAIL ✗')

  // 记录当前 thread id（用于刷新后对比）
  const threadBefore = await evalJs(send, `new URLSearchParams(location.search).get('thread')`)
  const msgCountBefore = afterReply.msgCount
  console.log('   刷新前 thread =', threadBefore, '消息数 =', msgCountBefore)

  // 5. 刷新页面，验证停留在当前会话
  await send('Page.reload', { ignoreCache: true })
  await sleep(5000)
  const afterRefresh = await evalJs(send, `(() => {
    const sp = new URLSearchParams(location.search)
    const msgs = document.querySelectorAll('.message')
    return {
      location: location.href,
      thread: sp.get('thread'),
      hasNewParam: sp.get('_new') === '1',
      msgCount: msgs.length,
      itemCount: document.querySelectorAll('.session-item').length,
    }
  })()`)
  console.log('5. 刷新后:', JSON.stringify(afterRefresh))
  const stays = afterRefresh.thread === threadBefore && !afterRefresh.hasNewParam && afterRefresh.msgCount >= 2
  console.log('>>> 阶段3 结果（刷新停留当前会话）:', stays ? 'PASS ✓' : 'FAIL ✗')

  const shot = await send('Page.captureScreenshot', { format: 'png' })
  const fs = await import('node:fs')
  fs.writeFileSync('_tmp_e2e_stage3.png', Buffer.from(shot.result.data, 'base64'))

  ws.close(); process.exit(stays && newCleared ? 0 : 1)
}
main().catch(e => { console.error('E2E ERROR:', e); process.exit(1) })