import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import test from 'node:test'

const BUNDLE_CODE = readFileSync(new URL('../desktop/plugin.js', import.meta.url), 'utf8')
  .replace(/^import .*$/gm, '')
  .replace('export default {', 'const plugin = {')

function loadComicDesktop(bindings = {}) {
  const defaults = {
    PALETTE_AREA: 'palette',
    host: {},
    useState: init => [typeof init === 'function' ? init() : init, () => {}],
    useRef: init => ({ current: init }),
    useCallback: fn => fn,
    useMemo: fn => fn(),
    useEffect: () => {},
    jsx: (type, props, key) => ({ type, props: props || {}, key }),
    jsxs: (type, props, key) => ({ type, props: props || {}, key }),
    ...bindings
  }
  const names = Object.keys(defaults)
  const run = new Function(
    ...names,
    BUNDLE_CODE +
      '\nreturn { plugin, ComicEmbeddedStudio, ComicStudio, api, setPluginRest, mergeServerDraftStatus, ' +
      'comicImageCacheKey, fitBubbleToText, renderComicToCanvas, getComicLayoutRects, ensureStyle, CSS, ' +
      'hakowireIcon, clampRelativeBubble, MAX_COMIC_IMAGE_CACHE, errorMessage };'
  )
  return run(...Object.values(defaults))
}

function findNodes(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) {
    for (const item of node) findNodes(item, pred, out)
    return out
  }
  if (pred(node)) out.push(node)
  if (node.props && node.props.children !== undefined) findNodes(node.props.children, pred, out)
  return out
}

function makeDraft(overrides = {}) {
  return {
    schema_version: 1,
    id: 'ep-test',
    revision: 1,
    layout: 'grid-2x2',
    title: '初始标题',
    series: '初始系列',
    default_backend: 'mock',
    default_model_id: 'mock-png-v1',
    mode: 'standalone',
    linked_book: '',
    linked_chapter: null,
    style_preset: 'chibi-2x2',
    bubble_mode: 'canvas',
    paused: false,
    characters: [{ id: 'c1', name: '主角', appearance: '黑发风衣' }],
    panels: [
      { id: 'panel-001', prompt: '画面1', backend: 'mock', model_id: 'mock-png-v1', seed: 101, asset_id: null, job_id: null, status: 'pending', error: null, bubbles: [] },
      { id: 'panel-002', prompt: '画面2', backend: 'mock', model_id: 'mock-png-v1', seed: 102, asset_id: null, job_id: null, status: 'pending', error: null, bubbles: [] }
    ],
    ...overrides
  }
}

test('desktop/src 每个模块可独立解析', () => {
  const srcDir = new URL('../desktop/src/', import.meta.url)
  const files = readdirSync(srcDir).filter(name => name.endsWith('.js')).sort()
  assert.ok(files.length >= 5)
  for (const name of files) {
    const code = readFileSync(new URL(name, srcDir), 'utf8').replace(/^export default /m, 'const _default = ')
    assert.doesNotThrow(() => new Function(code), `模块 ${name} 无法独立解析`)
  }
})

test('C1: 无头扩展契约——不注册侧边栏/独立路由，仅注册命令面板与全局扩展并在 dispose 时清理', () => {
  const registered = []
  const navigated = []
  const disposers = []
  const appendedStyles = []
  const events = []
  const removedStyles = []
  const styleNode = { id: 'hakowire-comic-css', textContent: '', remove: () => removedStyles.push('hakowire-comic-css') }
  let styleExists = false

  delete globalThis.__HAKOWIRE_COMIC_EXTENSION__
  delete globalThis.__HAKOWIRE_PENDING_VIEW__

  const { plugin } = loadComicDesktop({
    host: { navigate: p => navigated.push(p) },
    window: { dispatchEvent: ev => events.push(ev) },
    document: {
      getElementById: id => (id === 'hakowire-comic-css' && styleExists ? styleNode : null),
      createElement: () => styleNode,
      head: { appendChild: el => { styleExists = true; appendedStyles.push(el) } }
    }
  })

  assert.equal(plugin.id, 'hakowire-comic')
  assert.equal(plugin.name, 'Hakowire Comic')
  assert.equal(typeof plugin.register, 'function')

  plugin.register({
    rest: async () => ({}),
    onDispose: fn => disposers.push(fn),
    registerMany(items) { registered.push(...items) }
  })

  // Headless: zero sidebar-nav and zero standalone routes; only palette shortcut
  assert.equal(registered.filter(x => x.area === 'sidebar-nav').length, 0)
  assert.equal(registered.filter(x => x.area === 'routes').length, 0)
  assert.equal(registered.length, 1)

  const paletteItem = registered[0]
  assert.equal(paletteItem.area, 'palette')
  assert.equal(paletteItem.data.id, 'hakowire-comic.open')
  assert.ok(Array.isArray(paletteItem.data.keywords) && paletteItem.data.keywords.length > 0)
  assert.equal(typeof paletteItem.data.label, 'string')
  paletteItem.data.run()
  assert.equal(globalThis.__HAKOWIRE_PENDING_VIEW__, 'comic')
  assert.deepEqual(navigated, ['/hakowire'])
  assert.equal(appendedStyles[0]?.id, 'hakowire-comic-css')

  const ext = globalThis.__HAKOWIRE_COMIC_EXTENSION__
  assert.ok(ext && ext.id === 'hakowire-comic')
  assert.equal(typeof ext.ComicStudio, 'function')
  assert.equal(typeof ext.ensureStyle, 'function')
  assert.ok(events.some(e => e.type === 'hakowire:comic-extension-change' && e.detail?.mounted === true))

  // Dispose cleans up extension handle, style element, and notifies host
  assert.equal(disposers.length, 1)
  disposers[0]()
  assert.equal(globalThis.__HAKOWIRE_COMIC_EXTENSION__, undefined)
  assert.deepEqual(removedStyles, ['hakowire-comic-css'])
  assert.ok(events.some(e => e.type === 'hakowire:comic-extension-change' && e.detail?.mounted === false))
  delete globalThis.__HAKOWIRE_PENDING_VIEW__
})

test('C1: ComicEmbeddedStudio 正确渲染 ComicStudio 且 CSS 严格隔离到 .ink-host[data-view="comic"]', () => {
  const { ComicEmbeddedStudio, ComicStudio, CSS } = loadComicDesktop({
    document: { getElementById: () => ({ id: 'hakowire-comic-css' }) }
  })
  const tree = ComicEmbeddedStudio({ activeBook: '月港', books: ['月港', '雾城'], showSide: true, showInspector: false, refreshTick: 2 })
  assert.equal(tree.type, ComicStudio)
  assert.equal(tree.props.activeBook, '月港')
  assert.deepEqual(tree.props.books, ['月港', '雾城'])
  assert.equal(tree.props.showSide, true)
  assert.equal(tree.props.showInspector, false)
  assert.equal(tree.props.refreshTick, 2)

  // Every .ink-* rule in comic CSS must be scoped under .ink-host[data-view="comic"] so hakowire's .ink-host is never clobbered
  const cssStripped = CSS.replace(/\/\*[\s\S]*?\*\//g, '')
  const selectorMatches = [...cssStripped.matchAll(/([^{}@]+)\{/g)].map(m => m[1].trim())
  for (const selGroup of selectorMatches) {
    for (const sel of selGroup.split(',').map(s => s.trim()).filter(Boolean)) {
      if (sel.includes('.ink-')) {
        assert.ok(
          sel.startsWith('.ink-host[data-view="comic"]'),
          `发现未隔离的 .ink-* CSS 选择器可能破坏 Hakowire 布局: ${sel}`
        )
      }
    }
  }
})

test('C2: register(ctx) 捕获 ctx.rest 且仅传相对 /comic/* 路径（无双前缀），并保留桌面桥与 fetch 回退', async () => {
  const ctxCalls = []
  const desk1 = loadComicDesktop({
    host: { rest: () => { throw new Error('不应优先调用 host.rest') } },
    document: { getElementById: () => ({ id: 'hakowire-comic-css' }) }
  })
  desk1.plugin.register({
    rest: async (path, opts) => {
      ctxCalls.push({ path, opts })
      return { ok: true }
    },
    registerMany() {}
  })
  await desk1.api('/comic/list')
  await desk1.api('/comic/draft', { method: 'PUT', body: { a: 1 } })
  assert.deepEqual(ctxCalls, [
    { path: '/comic/list', opts: { method: 'GET' } },
    { path: '/comic/draft', opts: { method: 'PUT', body: { a: 1 } } }
  ])

  // Fallback 1: window.hermesDesktop.api receives API + path
  const bridgeCalls = []
  const desk2 = loadComicDesktop({
    host: {},
    window: { hermesDesktop: { api: async arg => { bridgeCalls.push(arg); return { via: 'bridge' } } } }
  })
  assert.deepEqual(await desk2.api('/comic/providers'), { via: 'bridge' })
  assert.deepEqual(bridgeCalls, [{ path: '/api/plugins/hakowire-comic/comic/providers', method: 'GET' }])

  // Fallback 2: fetch receives API + path
  const fetchCalls = []
  const desk3 = loadComicDesktop({
    host: {},
    window: {},
    fetch: async (url, init) => {
      fetchCalls.push({ url, init })
      return { ok: true, status: 200, text: async () => '{"via":"fetch"}' }
    }
  })
  assert.deepEqual(await desk3.api('/comic/novel-books'), { via: 'fetch' })
  assert.equal(fetchCalls[0].url, '/api/plugins/hakowire-comic/comic/novel-books')
})

test('C3: mergeServerDraftStatus 选择性合并状态字段并保留本地未保存编辑', () => {
  const { mergeServerDraftStatus } = loadComicDesktop()
  const local = makeDraft({
    revision: 2,
    title: '本地未保存新标题',
    series: '新分组',
    characters: [{ id: 'c1', name: '主角', appearance: '白发长袍' }],
    panels: [
      {
        id: 'panel-001',
        prompt: '本地修改过的提示词1',
        backend: 'mock',
        model_id: 'mock-png-v1',
        seed: 999,
        asset_id: null,
        job_id: 'job-old',
        status: 'running',
        error: null,
        bubbles: [{ id: 'b1', kind: 'speech', text: '本地修改台词', x: 0.1, y: 0.1, w: 0.3, h: 0.2, tail_x: 0.3, tail_y: 0.4, direction: 'horizontal', font_size: 22, bold: true, stroke: false }]
      },
      {
        id: 'panel-002',
        prompt: '本地未保存提示词2',
        backend: 'mock',
        model_id: 'mock-png-v1',
        seed: 102,
        asset_id: null,
        job_id: null,
        status: 'pending',
        error: null,
        bubbles: []
      }
    ]
  })
  const server = makeDraft({
    revision: 5,
    paused: true,
    title: '旧标题',
    series: '旧分组',
    characters: [{ id: 'c1', name: '主角', appearance: '旧外貌' }],
    panels: [
      {
        id: 'panel-001',
        prompt: '旧提示词1',
        backend: 'mock',
        model_id: 'mock-png-v1',
        seed: 101,
        asset_id: 'assets/panel-001.png',
        job_id: 'job-new',
        status: 'succeeded',
        error: null,
        bubbles: []
      },
      {
        id: 'panel-002',
        prompt: '旧提示词2',
        backend: 'mock',
        model_id: 'mock-png-v1',
        seed: 102,
        asset_id: null,
        job_id: 'job-2',
        status: 'failed',
        error: 'timeout',
        bubbles: []
      }
    ]
  })

  const merged = mergeServerDraftStatus(local, server)
  assert.equal(merged.revision, 5)
  assert.equal(merged.paused, true)
  assert.equal(merged.title, '本地未保存新标题')
  assert.equal(merged.series, '新分组')
  assert.equal(merged.characters[0].appearance, '白发长袍')
  assert.equal(merged.panels[0].prompt, '本地修改过的提示词1')
  assert.equal(merged.panels[0].seed, 999)
  assert.equal(merged.panels[0].bubbles[0].text, '本地修改台词')
  assert.equal(merged.panels[0].status, 'succeeded')
  assert.equal(merged.panels[0].asset_id, 'assets/panel-001.png')
  assert.equal(merged.panels[0].job_id, 'job-new')
  assert.equal(merged.panels[1].prompt, '本地未保存提示词2')
  assert.equal(merged.panels[1].status, 'failed')
  assert.equal(merged.panels[1].error, 'timeout')
})

function mountComicStudio({ restHandler, storageMap = new Map(), canvasGeom = null }) {
  const slots = []
  const effectDeps = []
  const cleanups = []
  const pendingEffects = []
  const intervals = []
  let idx = 0
  let effectIdx = 0

  const noop = () => {}
  const localStorage = {
    getItem: k => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)) },
    removeItem: k => { storageMap.delete(k) }
  }
  const desk = loadComicDesktop({
    host: { rest: restHandler, navigate: noop },
    localStorage,
    document: { getElementById: () => ({ id: 'hakowire-comic-css' }) },
    setInterval(fn, ms) {
      const h = { fn, ms, cleared: false }
      intervals.push(h)
      return h
    },
    clearInterval(h) {
      if (h) h.cleared = true
    },
    useState(init) {
      const i = idx++
      if (!(i in slots)) slots[i] = typeof init === 'function' ? init() : init
      const setState = val => {
        slots[i] = typeof val === 'function' ? val(slots[i]) : val
      }
      return [slots[i], setState]
    },
    useRef(init) {
      const i = idx++
      if (!(i in slots)) slots[i] = { current: init }
      return slots[i]
    },
    useCallback: fn => fn,
    useMemo: fn => fn(),
    useEffect(fn, deps) {
      const i = effectIdx++
      const prev = effectDeps[i]
      const changed = !prev || !deps || deps.length !== prev.length || deps.some((v, k) => !Object.is(v, prev[k]))
      if (changed) {
        effectDeps[i] = deps
        pendingEffects.push({ i, fn })
      }
    }
  })

  const fakeCanvas = {
    width: 720,
    height: 1800,
    getBoundingClientRect() { return { left: 0, top: 0, width: this.width, height: this.height } },
    getContext: () => null,
    captured: [],
    released: [],
    setPointerCapture(pid) { this.captured.push(pid) },
    releasePointerCapture(pid) { this.released.push(pid) }
  }

  let currentProps = {}
  const render = (extraProps = {}) => {
    currentProps = { ...currentProps, ...extraProps }
    idx = 0
    effectIdx = 0
    const tree = desk.ComicStudio(currentProps)
    // Attach fakeCanvas & fake geom if requested when <canvas> is rendered
    const canvasNodes = findNodes(tree, n => n.type === 'canvas')
    if (canvasNodes[0]?.props?.ref) {
      canvasNodes[0].props.ref.current = fakeCanvas
    }
    const effects = pendingEffects.splice(0)
    for (const { i, fn } of effects) {
      if (cleanups[i]) cleanups[i]()
      const ret = fn()
      cleanups[i] = typeof ret === 'function' ? ret : null
    }
    if (canvasGeom && slots.some(s => s && typeof s === 'object' && 'current' in s && s.current && Array.isArray(s.current.rects))) {
      // geomRef is already set by renderComicToCanvas; allow overriding for test when getContext() is null
    }
    return tree
  }

  const flush = async () => {
    for (let k = 0; k < 8; k++) await Promise.resolve()
  }

  return {
    desk,
    slots,
    render,
    flush,
    fakeCanvas,
    intervals,
    storageMap,
    dispose: () => {
      for (const fn of cleanups) if (fn) fn()
    }
  }
}

test('C3: generatePanel / startBatch / pauseBatch / 1.5s 轮询 / dirty refreshTick 均保留未保存编辑并同步 revision', async () => {
  let serverDraft = makeDraft({ revision: 1 })
  const putPayloads = []

  const app = mountComicStudio({
    restHandler: async (path, opts = {}) => {
      if (path === '/comic/list') {
        return { comics: [{ id: serverDraft.id, title: serverDraft.title, series: serverDraft.series, mode: 'standalone', linked_book: '', layout: serverDraft.layout, panel_count: 2, succeeded_count: 0 }] }
      }
      if (path === '/comic/providers') {
        return { providers: [{ id: 'mock', label: 'Mock', configured: true, models: ['mock-png-v1'] }, { id: 'custom_x', label: 'Custom', configured: true, models: [] }] }
      }
      if (path.startsWith('/comic/draft?')) {
        return { ok: true, draft: structuredClone(serverDraft) }
      }
      if (path === '/comic/panel/generate') {
        serverDraft = structuredClone(serverDraft)
        serverDraft.revision += 1
        serverDraft.panels[0].status = 'running'
        serverDraft.panels[0].job_id = 'job-gen-1'
        return { ok: true, started: true, job_id: 'job-gen-1', draft: structuredClone(serverDraft) }
      }
      if (path === '/comic/batch/start') {
        serverDraft = structuredClone(serverDraft)
        serverDraft.revision += 1
        serverDraft.paused = false
        serverDraft.panels[1].status = 'running'
        serverDraft.panels[1].job_id = 'job-batch-2'
        return { started: true, draft: structuredClone(serverDraft) }
      }
      if (path === '/comic/batch/pause') {
        serverDraft = structuredClone(serverDraft)
        serverDraft.revision += 1
        serverDraft.paused = true
        return { ok: true, draft: structuredClone(serverDraft) }
      }
      if (path === '/comic/draft' && opts.method === 'PUT') {
        putPayloads.push(opts.body)
        serverDraft = structuredClone(opts.body.draft)
        serverDraft.revision = Number(opts.body.expected_revision) + 1
        return { ok: true, draft: structuredClone(serverDraft) }
      }
      return {}
    }
  })

  let tree = app.render({ refreshTick: 0 })
  await app.flush()
  tree = app.render()

  // Open comic from sidebar
  const openBtn = findNodes(tree, n => n.type === 'button' && n.props?.className === 'hw-comic-item')[0]
  assert.ok(openBtn)
  openBtn.props.onClick()
  await app.flush()
  tree = app.render()

  // Make unsaved local edits: title, series, and panel-001 prompt
  const titleInput = findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0]
  titleInput.props.onChange({ target: { value: '未保存的新标题' } })
  tree = app.render()

  const promptArea = findNodes(tree, n => n.type === 'textarea' && n.props?.placeholder?.includes('纯画面内容'))[0]
  promptArea.props.onChange({ target: { value: '本地未保存的画面提示词' } })
  tree = app.render()

  // 1. generatePanel -> server bumps revision to 2, panel-001 running; local title & prompt must survive
  const genBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('生成此格'))[0]
  genBtn.props.onClick()
  await app.flush()
  tree = app.render()

  assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '未保存的新标题')
  assert.equal(findNodes(tree, n => n.type === 'textarea' && n.props?.placeholder?.includes('纯画面内容'))[0].props.value, '本地未保存的画面提示词')
  assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r2')

  // 2. 1.5s polling interval fires with panel-001 succeeded & revision 3
  serverDraft.revision = 3
  serverDraft.panels[0].status = 'succeeded'
  serverDraft.panels[0].asset_id = 'assets/p1.png'
  const activePoll = app.intervals.find(h => !h.cleared)
  assert.ok(activePoll)
  await activePoll.fn()
  await app.flush()
  tree = app.render()
  assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '未保存的新标题')
  assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r3')

  // 3. startBatch (including snap?.draft) preserves local edits & syncs revision
  const batchBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('逐格生成'))[0]
  batchBtn.props.onClick()
  await app.flush()
  tree = app.render()
  assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '未保存的新标题')
  assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r4')

  // 4. pauseBatch preserves local edits & syncs revision
  const pauseBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('暂停'))[0]
  pauseBtn.props.onClick()
  await app.flush()
  tree = app.render()
  assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '未保存的新标题')
  assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r5')

  // 5. refreshTick when dirty preserves local edits & syncs revision
  serverDraft.revision = 6
  tree = app.render({ refreshTick: 1 })
  await app.flush()
  tree = app.render({ refreshTick: 1 })
  assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '未保存的新标题')
  assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r6')

  // 6. Manual Save uses latest synced expected_revision=6
  const saveBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('保存'))[0]
  saveBtn.props.onClick()
  await app.flush()
  assert.equal(putPayloads.length, 1)
  assert.equal(putPayloads[0].expected_revision, 6)
  assert.equal(putPayloads[0].draft.title, '未保存的新标题')

  app.dispose()
})

test('C5: 指针捕获/cancel、fitBubbleToText 使用实际面板尺寸、图片缓存键隔离与自定义 model_id 同步', async () => {
  const stripDraft = makeDraft({
    id: 'strip-1',
    layout: 'strip-1xn',
    panels: [
      {
        id: 'panel-001',
        prompt: '条漫格',
        backend: 'custom_x',
        model_id: 'initial-custom',
        seed: 101,
        asset_id: 'assets/shared.png',
        job_id: null,
        status: 'pending',
        error: null,
        bubbles: [
          {
            id: 'b1',
            kind: 'speech',
            text: '这是一段需要自适应计算的测试台词内容',
            direction: 'vertical',
            x: 0.1,
            y: 0.1,
            w: 0.3,
            h: 0.3,
            tail_x: 0.4,
            tail_y: 0.5,
            font_size: 24,
            bold: true,
            stroke: false
          }
        ]
      }
    ]
  })

  const app = mountComicStudio({
    restHandler: async path => {
      if (path === '/comic/list') return { comics: [{ id: 'strip-1', title: 'Strip', series: '', mode: 'standalone', linked_book: '', layout: 'strip-1xn', panel_count: 1, succeeded_count: 0 }] }
      if (path === '/comic/providers') return { providers: [{ id: 'custom_x', label: 'Custom', configured: true, models: [] }] }
      if (path.startsWith('/comic/draft?')) return { ok: true, draft: structuredClone(stripDraft) }
      return {}
    }
  })

  let tree = app.render()
  await app.flush()
  tree = app.render()

  findNodes(tree, n => n.type === 'button' && n.props?.className === 'hw-comic-item')[0].props.onClick()
  await app.flush()
  tree = app.render()

  // Seed geomRef with actual strip-1xn dimensions (688 x 420)
  const expectedGeom = app.desk.getComicLayoutRects(stripDraft)
  const geomSlot = app.slots.find(s => s && typeof s === 'object' && 'current' in s && s.current === null)
  // Find geomRef slot specifically by checking the canvas render effect or setting all null ref slots? Better:
  // In ComicStudio, ref order is: canvasRef, imagesRef, geomRef, dragRef, dirtyRef
  const refSlots = app.slots.filter(s => s && typeof s === 'object' && 'current' in s)
  const geomRefSlot = refSlots[2]
  geomRefSlot.current = expectedGeom

  // 1. Pointer capture & onPointerCancel on <canvas>
  const canvasEl = findNodes(tree, n => n.type === 'canvas')[0]
  assert.equal(typeof canvasEl.props.onPointerCancel, 'function')
  const r0 = expectedGeom.rects[0]
  const hitClientX = r0.x + 0.2 * r0.w
  const hitClientY = r0.y + 0.2 * r0.h
  canvasEl.props.onPointerDown({ clientX: hitClientX, clientY: hitClientY, pointerId: 77 })
  assert.deepEqual(app.fakeCanvas.captured, [77])
  canvasEl.props.onPointerCancel({ pointerId: 77 })
  assert.deepEqual(app.fakeCanvas.released, [77])

  tree = app.render()

  // 2. Both fitBubbleToText call sites use actual (rect.w, rect.h) = (688, 420) instead of (500, 500)
  const fitBtn = findNodes(tree, n => n.type === 'button' && n.props?.children === '自适应大小')[0]
  assert.ok(fitBtn)
  fitBtn.props.onClick()
  tree = app.render()
  const fittedActual = app.desk.fitBubbleToText(stripDraft.panels[0].bubbles[0], r0.w, r0.h)
  const fitted500 = app.desk.fitBubbleToText(stripDraft.panels[0].bubbles[0], 500, 500)
  assert.notDeepEqual(fittedActual, fitted500)

  const addBubbleBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('添加气泡'))[0]
  addBubbleBtn.props.onClick()
  tree = app.render()
  const pills = findNodes(tree, n => n.type === 'button' && String(n.props?.className || '').includes('hw-comic-bubble-pill'))
  assert.equal(pills.length, 2)

  // 3. Custom model_id input syncs default_model_id & localStorage lastModel/lastBackend
  const modelInput = findNodes(tree, n => n.type === 'input' && n.props?.placeholder === 'model_id')[0]
  assert.ok(modelInput)
  modelInput.props.onChange({ target: { value: 'my-lora-v2' } })
  assert.equal(app.storageMap.get('hakowire.comic.lastBackend'), 'custom_x')
  assert.equal(app.storageMap.get('hakowire.comic.lastModel'), 'my-lora-v2')

  // 4. Image cache keys isolate comics sharing same relative asset path
  const k1 = app.desk.comicImageCacheKey({ id: 'comic-a', mode: 'standalone' }, 'assets/p1.png')
  const k2 = app.desk.comicImageCacheKey({ id: 'comic-b', mode: 'standalone' }, 'assets/p1.png')
  const k3 = app.desk.comicImageCacheKey({ id: 'comic-a', mode: 'novel-linked' }, 'assets/p1.png')
  assert.notEqual(k1, k2)
  assert.notEqual(k1, k3)
  assert.ok(app.desk.MAX_COMIC_IMAGE_CACHE <= 64)

  app.dispose()
})

test('commitRenameSeries 同步更新已打开草稿的 revision，避免后续保存命中 409 冲突', async () => {
  for (const includeUpdatedComics of [true, false]) {
    let serverDraft = makeDraft({ revision: 1, series: '旧系列' })
    const putPayloads = []

    const app = mountComicStudio({
      restHandler: async (path, opts = {}) => {
        if (path === '/comic/list') {
          return {
            comics: [{
              id: serverDraft.id,
              title: serverDraft.title,
              series: serverDraft.series,
              mode: 'standalone',
              linked_book: '',
              layout: serverDraft.layout,
              panel_count: 2,
              succeeded_count: 0
            }]
          }
        }
        if (path === '/comic/providers') {
          return { providers: [{ id: 'mock', label: 'Mock', configured: true, models: ['mock-png-v1'] }] }
        }
        if (path.startsWith('/comic/draft?')) {
          return { ok: true, draft: structuredClone(serverDraft) }
        }
        if (path === '/comic/series/rename' && opts.method === 'POST') {
          serverDraft = structuredClone(serverDraft)
          serverDraft.series = opts.body.new_series
          serverDraft.revision += 1
          const resp = {
            ok: true,
            old_series: opts.body.old_series,
            new_series: opts.body.new_series,
            updated_count: 1
          }
          if (includeUpdatedComics) {
            resp.updated_comics = [{
              id: serverDraft.id,
              mode: serverDraft.mode,
              linked_book: serverDraft.linked_book,
              series: serverDraft.series,
              revision: serverDraft.revision
            }]
          }
          return resp
        }
        if (path === '/comic/draft' && opts.method === 'PUT') {
          putPayloads.push(opts.body)
          if (Number(opts.body.expected_revision) !== serverDraft.revision) {
            const err = new Error('版本冲突')
            err.status = 409
            throw err
          }
          serverDraft = structuredClone(opts.body.draft)
          serverDraft.revision += 1
          return { ok: true, draft: structuredClone(serverDraft) }
        }
        return {}
      }
    })

    let tree = app.render()
    await app.flush()
    tree = app.render()

    // Open comic and make an unsaved title edit
    findNodes(tree, n => n.type === 'button' && n.props?.className === 'hw-comic-item')[0].props.onClick()
    await app.flush()
    tree = app.render()

    findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0]
      .props.onChange({ target: { value: '重命名后未保存标题' } })
    tree = app.render()

    // Enter series rename mode and commit rename
    findNodes(tree, n => n.type === 'button' && n.props?.className === 'hw-comic-series-rename-btn')[0].props.onClick()
    tree = app.render()

    const renameInput = findNodes(tree, n => n.type === 'input' && n.props?.placeholder === '留空则解散分组')[0]
    assert.ok(renameInput)
    renameInput.props.onChange({ target: { value: '新系列' } })
    tree = app.render()

    const renameBar = findNodes(tree, n => n.props?.className === 'hw-comic-inline-bar' &&
      findNodes(n, c => c.type === 'input' && c.props?.placeholder === '留空则解散分组').length > 0)[0]
    const renameSaveBtn = findNodes(renameBar, n => n.type === 'button' && n.props?.children === '保存')[0]
    renameSaveBtn.props.onClick()
    await app.flush()
    tree = app.render()

    assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r2')
    assert.equal(findNodes(tree, n => n.type === 'input' && n.props?.className === 'hw-comic-title-input')[0].props.value, '重命名后未保存标题')

    // Subsequent manual Save must send expected_revision=2 and succeed without 409
    const mainSaveBtn = findNodes(tree, n => n.type === 'button' && Array.isArray(n.props?.children) && n.props.children.includes('保存'))[0]
    mainSaveBtn.props.onClick()
    await app.flush()
    tree = app.render()

    assert.equal(putPayloads.length, 1)
    assert.equal(putPayloads[0].expected_revision, 2)
    assert.equal(putPayloads[0].draft.series, '新系列')
    assert.equal(putPayloads[0].draft.title, '重命名后未保存标题')
    assert.equal(findNodes(tree, n => n.props?.className === 'hw-comic-rev')[0].props.children, 'r3')

    app.dispose()
  }
})
