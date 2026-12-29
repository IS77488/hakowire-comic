function statusOf(err) {
  if (!err) return 0
  if (typeof err === 'number') return err
  if (typeof err.status === 'number') return err.status
  if (typeof err.statusCode === 'number') return err.statusCode
  const msg = String(err.message || err || '')
  const m = /\bHTTP\s+(\d{3})\b/i.exec(msg) || /^(\d{3})\b/.exec(msg.trim())
  return m ? Number(m[1]) : 0
}

function errorMessage(err) {
  if (!err) return '未知错误'
  const raw = typeof err === 'string' ? err : (err.detail || err.message || String(err))
  const msg = String(raw || '').trim()
  if (/Plugin not found/i.test(msg) || (statusOf(err) === 404 && /hakowire-comic/i.test(msg))) {
    return '当前聚焦的智能体/连接未启用 Hakowire Comic 插件（Plugin not found），请在左侧切换到已启用的智能体会话后再刷新。'
  }
  return msg || '请求失败'
}

let pluginRest = null

function setPluginRest(fn) {
  pluginRest = typeof fn === 'function' ? fn : null
}

async function api(path, options = {}) {
  const method = options.method || 'GET'
  const rawBody = options.body
  const body = rawBody !== undefined && typeof rawBody === 'string'
    ? (() => { try { return JSON.parse(rawBody) } catch { return rawBody } })()
    : rawBody
  const reqOpts = { method, ...(body !== undefined ? { body } : {}) }
  if (typeof pluginRest === 'function') {
    return await pluginRest(path, reqOpts)
  }
  if (typeof host !== 'undefined' && host && typeof host.rest === 'function') {
    return await host.rest(path, reqOpts)
  }
  const url = API + path
  const bridge = typeof window !== 'undefined' ? window.hermesDesktop : null
  if (bridge && typeof bridge.api === 'function') {
    return await bridge.api({ path: url, ...reqOpts })
  }
  const resp = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
    ...(body !== undefined ? { body: JSON.stringify(body) } : {})
  })
  const text = await resp.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!resp.ok) {
    const detail = (data && typeof data === 'object' && (data.detail || data.error)) || text || `HTTP ${resp.status}`
    const e = new Error(String(detail))
    e.status = resp.status
    throw e
  }
  return data
}
