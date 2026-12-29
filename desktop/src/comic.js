// Hakowire 漫画视图：纯函数核心 + 双风格 4 层 Canvas 渲染 + ComicStudio 工作台。
// 风格基准：
// - grid-2x2（chibi-2x2）：顶部彩色白描边大标题 + 2x2 粗黑圆角格框 + 横排圆润气泡/贴底胶囊旁白框
// - strip-1xn（manga-strip）：1xN 竖排条漫 + 厚黑横向分隔条 + 竖排从右向左对话/尖刺/云朵/拟声词贴字

const COMIC_BUBBLE_KINDS = [
  { id: 'speech', label: '对话气泡' },
  { id: 'narration', label: '旁白/心声' },
  { id: 'shout', label: '惊讶尖刺' },
  { id: 'cloud', label: '云朵/独白' },
  { id: 'sfx', label: '拟声词贴字' }
]

const COMIC_STATUS_LABELS = {
  pending: '待生成',
  running: '生成中…',
  succeeded: '已完成',
  failed: '失败',
  interrupted: '已中断',
  unknown: '超时待核对'
}

function clamp01(val, fallback = 0) {
  const num = Number(val)
  if (!Number.isFinite(num)) return fallback
  return Math.max(0, Math.min(1, Math.round(num * 10000) / 10000))
}

const MAX_COMIC_IMAGE_CACHE = 48

function comicImageCacheKey(draft, assetId) {
  if (!draft?.id || !assetId) return ''
  return `${draft.id}|${draft.mode || 'standalone'}|${assetId}`
}

function mergeServerDraftStatus(localDraft, serverDraft) {
  if (!serverDraft) return localDraft
  if (!localDraft || localDraft.id !== serverDraft.id) return serverDraft
  const serverPanels = new Map((serverDraft.panels || []).map(p => [p.id, p]))
  const localPanels = Array.isArray(localDraft.panels) ? localDraft.panels : []
  const mergedPanels = localPanels.map(lp => {
    const sp = serverPanels.get(lp.id)
    if (!sp) return lp
    return {
      ...lp,
      status: sp.status,
      job_id: sp.job_id ?? null,
      asset_id: sp.asset_id || lp.asset_id || null,
      error: sp.error ?? null
    }
  })
  const localIds = new Set(localPanels.map(p => p.id))
  for (const sp of serverDraft.panels || []) {
    if (!localIds.has(sp.id)) mergedPanels.push(sp)
  }
  return {
    ...localDraft,
    revision: serverDraft.revision,
    paused: Boolean(serverDraft.paused),
    panels: mergedPanels
  }
}

function clampRelativeBubble(b = {}) {
  const kind = COMIC_BUBBLE_KINDS.some(item => item.id === b.kind) ? b.kind : 'speech'
  const direction = b.direction === 'vertical' || b.direction === 'horizontal'
    ? b.direction
    : (kind === 'narration' ? 'horizontal' : 'vertical')
  const w = Math.max(0.06, clamp01(b.w, 0.42))
  const h = Math.max(0.06, clamp01(b.h, 0.24))
  const x = clamp01(Math.min(b.x ?? 0.08, 1 - w), 0.08)
  const y = clamp01(Math.min(b.y ?? 0.06, 1 - h), 0.06)
  const defaultTailX = clamp01(x + w * 0.52, 0.34)
  const defaultTailY = clamp01(y + h + 0.1, 0.38)
  return {
    id: String(b.id || ('b-' + Math.random().toString(36).slice(2, 7))),
    kind,
    text: String(b.text ?? ''),
    direction,
    x,
    y,
    w,
    h,
    tail_x: clamp01(b.tail_x, defaultTailX),
    tail_y: clamp01(b.tail_y, defaultTailY),
    font_size: Math.max(10, Math.min(96, Math.round(Number(b.font_size) || 24))),
    bold: b.bold !== false,
    stroke: Boolean(b.stroke ?? kind === 'sfx')
  }
}

function normalizeLayoutPanels(layout, panels = []) {
  const list = Array.isArray(panels) ? panels.slice() : []
  const makeBlank = idx => ({
    id: 'panel-' + String(idx).padStart(3, '0'),
    prompt: '',
    characters: [],
    provider_id: 'hakowire-visual',
    backend: 'mock',
    model_id: 'mock-png-v1',
    seed: 100 + idx,
    references: [],
    asset_id: null,
    job_id: null,
    status: 'pending',
    error: null,
    bubbles: []
  })
  if (layout === 'grid-2x2') {
    while (list.length < 4) list.push(makeBlank(list.length + 1))
    return list.slice(0, 4)
  }
  if (!list.length) return [1, 2, 3, 4].map(makeBlank)
  return list.slice(0, 12)
}

function wrapHorizontalText(text, maxChars = 10) {
  const cap = Math.max(1, Math.floor(maxChars))
  const lines = []
  for (const para of String(text || '').split(/\r?\n/)) {
    if (!para.length) { lines.push(''); continue }
    for (let i = 0; i < para.length; i += cap) {
      lines.push(para.slice(i, i + cap))
    }
  }
  return lines.length ? lines : ['']
}

function layoutVerticalColumns(text, maxCharsPerCol = 6) {
  const cap = Math.max(1, Math.floor(maxCharsPerCol))
  const cols = []
  for (const para of String(text || '').split(/\r?\n/)) {
    if (!para.length) continue
    for (let i = 0; i < para.length; i += cap) {
      cols.push(Array.from(para.slice(i, i + cap)))
    }
  }
  return cols.length ? cols : [['']]
}

function buildPanelPrompt(panel, characters = [], stylePreset = 'chibi-2x2', bubbleMode = 'canvas') {
  const parts = [
    stylePreset === 'manga-strip'
      ? 'soft pastel Japanese webtoon manga strip, expressive characters, warm light'
      : 'cute chibi anime 4-koma illustration, crisp dark outline, vibrant clean coloring'
  ]
  const map = new Map((characters || []).map(c => [c.name, c]))
  for (const name of panel?.characters || []) {
    const info = map.get(name)
    parts.push(info?.appearance ? `${name}: ${info.appearance}` : name)
  }
  if (panel?.prompt) parts.push(panel.prompt)
  if (bubbleMode !== 'embedded') {
    parts.push('no text, no speech bubbles, clean composition with negative space for dialogue')
  }
  return parts.join(', ')
}

function drawRoundedRectPath(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + rr, y)
  ctx.arcTo(x + w, y, x + w, y + h, rr)
  ctx.arcTo(x + w, y + h, x, y + h, rr)
  ctx.arcTo(x, y + h, x, y, rr)
  ctx.arcTo(x, y, x + w, y, rr)
  ctx.closePath()
}

function fitBubbleToText(b, pw = 500, ph = 500) {
  const fz = Math.max(12, Math.round((b.font_size || 22) * (pw / 512)))
  const rawText = String(b.text || '').trim() || '台词'
  let boxW
  let boxH
  if (b.direction === 'vertical') {
    const maxPerCol = Math.max(4, Math.min(8, Math.ceil(Math.sqrt(rawText.length * 1.4))))
    const cols = layoutVerticalColumns(rawText, maxPerCol)
    const maxLen = Math.max(1, ...cols.map(c => c.length))
    boxW = cols.length * fz * 1.38 + fz * 2.1
    boxH = maxLen * fz * 1.15 + fz * 1.8
  } else {
    const targetChars = Math.max(5, Math.min(11, Math.ceil(Math.sqrt(rawText.length * 2.4))))
    const lines = wrapHorizontalText(rawText, targetChars)
    const maxLen = Math.max(1, ...lines.map(l => l.length))
    boxW = maxLen * fz * 1.08 + fz * 2.2
    boxH = lines.length * fz * 1.36 + fz * 1.6
  }
  const w = Math.min(0.72, Math.max(0.16, boxW / Math.max(1, pw)))
  const h = Math.min(0.52, Math.max(0.12, boxH / Math.max(1, ph)))
  const x = Math.min(Math.max(0, b.x ?? 0.05), 1 - w)
  const y = Math.min(Math.max(0, b.y ?? 0.04), 1 - h)
  return clampRelativeBubble({ ...b, x, y, w, h })
}

function drawComicBubble(ctx, b, px, py, pw, ph, selected) {
  const x = px + b.x * pw
  const y = py + b.y * ph
  const w = Math.max(40, b.w * pw)
  const h = Math.max(32, b.h * ph)
  const cx = x + w / 2
  const cy = y + h / 2
  const tx = px + b.tail_x * pw
  const ty = py + b.tail_y * ph

  ctx.save()
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  if (b.kind === 'speech') {
    const strokeW = selected ? 5 : 3.4
    const strokeColor = selected ? '#7c6cff' : '#1e1e2e'
    const ang = Math.atan2(ty - cy, tx - cx)
    const bx1 = cx + Math.cos(ang - 0.24) * (w * 0.36)
    const by1 = cy + Math.sin(ang - 0.24) * (h * 0.36)
    const bx2 = cx + Math.cos(ang + 0.24) * (w * 0.36)
    const by2 = cy + Math.sin(ang + 0.24) * (h * 0.36)

    // Soft ambient shadow for better separation over detailed artwork
    ctx.save()
    ctx.shadowColor = 'rgba(15, 18, 28, 0.22)'
    ctx.shadowBlur = 10
    ctx.shadowOffsetY = 3
    ctx.fillStyle = 'rgba(255, 255, 255, 0.94)'
    ctx.beginPath()
    ctx.ellipse(cx, cy, w / 2, h / 2, 0, 0, Math.PI * 2)
    ctx.fill()
    ctx.restore()

    // 4-step union outline so tail lines never poke inside the ellipse
    ctx.lineWidth = strokeW * 2
    ctx.strokeStyle = strokeColor
    ctx.beginPath()
    ctx.ellipse(cx, cy, w / 2, h / 2, 0, 0, Math.PI * 2)
    ctx.stroke()

    ctx.beginPath()
    ctx.moveTo(bx1, by1)
    ctx.lineTo(tx, ty)
    ctx.lineTo(bx2, by2)
    ctx.stroke()

    ctx.fillStyle = 'rgba(255, 255, 255, 0.94)'
    ctx.beginPath()
    ctx.ellipse(cx, cy, w / 2, h / 2, 0, 0, Math.PI * 2)
    ctx.fill()

    ctx.beginPath()
    ctx.moveTo(bx1, by1)
    ctx.lineTo(tx, ty)
    ctx.lineTo(bx2, by2)
    ctx.closePath()
    ctx.fill()
  } else if (b.kind === 'narration') {
    drawRoundedRectPath(ctx, x, y, w, h, Math.min(18, h * 0.42))
    ctx.fillStyle = 'rgba(255,255,255,0.96)'
    ctx.fill()
    ctx.lineWidth = selected ? 4.5 : 3
    ctx.strokeStyle = selected ? '#7c6cff' : '#1e1e2e'
    ctx.stroke()
  } else if (b.kind === 'shout') {
    const spikes = 16
    ctx.beginPath()
    for (let i = 0; i < spikes * 2; i++) {
      const a = (i / (spikes * 2)) * Math.PI * 2
      const mul = i % 2 === 0 ? 1.0 : 0.78
      const sx = cx + Math.cos(a) * (w / 2) * mul
      const sy = cy + Math.sin(a) * (h / 2) * mul
      if (i === 0) ctx.moveTo(sx, sy)
      else ctx.lineTo(sx, sy)
    }
    ctx.closePath()
    ctx.fillStyle = '#ffffff'
    ctx.fill()
    ctx.lineWidth = selected ? 4.5 : 3.2
    ctx.strokeStyle = selected ? '#7c6cff' : '#1e1e2e'
    ctx.stroke()
  } else if (b.kind === 'cloud') {
    const puffs = 10
    ctx.beginPath()
    for (let i = 0; i < puffs; i++) {
      const a = (i / puffs) * Math.PI * 2
      const rx = cx + Math.cos(a) * (w * 0.36)
      const ry = cy + Math.sin(a) * (h * 0.34)
      ctx.moveTo(rx + Math.min(w, h) * 0.22, ry)
      ctx.arc(rx, ry, Math.min(w, h) * 0.22, 0, Math.PI * 2)
    }
    ctx.fillStyle = '#ffffff'
    ctx.fill()
    ctx.lineWidth = selected ? 4 : 2.5
    ctx.strokeStyle = selected ? '#7c6cff' : '#1e1e2e'
    ctx.stroke()
    ctx.beginPath()
    ctx.ellipse(cx, cy, w * 0.38, h * 0.36, 0, 0, Math.PI * 2)
    ctx.fillStyle = '#ffffff'
    ctx.fill()
  }

  // Layer 3: Text (horizontal centered or vertical RTL)
  const fz = Math.max(12, Math.round((b.font_size || 24) * (pw / 512)))
  ctx.font = `${b.bold ? '700' : '500'} ${fz}px "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  const textFill = '#1f2335'
  if (b.direction === 'vertical') {
    const maxPerCol = Math.max(2, Math.floor((h * 0.78) / (fz * 1.12)))
    const cols = layoutVerticalColumns(b.text, maxPerCol)
    const colStep = fz * 1.24
    const totalW = (cols.length - 1) * colStep
    const startX = cx + totalW / 2 // right-to-left columns
    cols.forEach((col, ci) => {
      const gx = startX - ci * colStep
      const totalH = (col.length - 1) * fz * 1.1
      const startY = cy - totalH / 2
      col.forEach((ch, ri) => {
        const gy = startY + ri * fz * 1.1
        if (b.stroke || b.kind === 'sfx') {
          ctx.lineWidth = Math.max(4, fz * 0.24)
          ctx.strokeStyle = '#ffffff'
          ctx.strokeText(ch, gx, gy)
        }
        ctx.fillStyle = textFill
        ctx.fillText(ch, gx, gy)
      })
    })
  } else {
    const maxChars = Math.max(3, Math.floor((w * 0.84) / (fz * 0.96)))
    const lines = wrapHorizontalText(b.text, maxChars)
    const lh = fz * 1.26
    const startY = cy - ((lines.length - 1) * lh) / 2
    lines.forEach((line, li) => {
      const gy = startY + li * lh
      if (b.stroke || b.kind === 'sfx') {
        ctx.lineWidth = Math.max(4, fz * 0.24)
        ctx.strokeStyle = '#ffffff'
        ctx.strokeText(line, cx, gy)
      }
      ctx.fillStyle = textFill
      ctx.fillText(line, cx, gy)
    })
  }

  if (selected && b.kind === 'sfx') {
    ctx.setLineDash([6, 4])
    ctx.lineWidth = 2
    ctx.strokeStyle = '#7c6cff'
    ctx.strokeRect(x, y, w, h)
  }
  if (selected && b.kind === 'speech') {
    ctx.setLineDash([])
    ctx.beginPath()
    ctx.arc(tx, ty, 9, 0, Math.PI * 2)
    ctx.fillStyle = '#7c6cff'
    ctx.fill()
    ctx.lineWidth = 2.5
    ctx.strokeStyle = '#ffffff'
    ctx.stroke()
  }
  if (selected) {
    // Bottom-right resize handle
    const rx = x + w
    const ry = y + h
    ctx.setLineDash([])
    ctx.fillStyle = '#ffffff'
    ctx.strokeStyle = '#7c6cff'
    ctx.lineWidth = 2.5
    ctx.beginPath()
    ctx.roundRect(rx - 7, ry - 7, 14, 14, 4)
    ctx.fill()
    ctx.stroke()
  }
  ctx.restore()
}

function getComicLayoutRects(draft) {
  const layout = draft?.layout || 'grid-2x2'
  const panels = normalizeLayoutPanels(layout, draft?.panels || [])
  if (layout === 'grid-2x2') {
    const canvasW = 1080
    const headerH = 112
    const pad = 28
    const gap = 20
    const cell = Math.floor((canvasW - pad * 2 - gap) / 2)
    const canvasH = headerH + pad + cell * 2 + gap + pad
    const rects = panels.map((p, idx) => ({
      panel: p,
      x: pad + (idx % 2) * (cell + gap),
      y: headerH + pad + Math.floor(idx / 2) * (cell + gap),
      w: cell,
      h: cell,
      radius: 22,
      border: 6
    }))
    return { canvasW, canvasH, headerH, rects }
  }
  const canvasW = 720
  const pad = 16
  const gap = 14
  const panelH = 420
  const headerH = draft?.title ? 76 : 12
  const canvasH = headerH + panels.length * panelH + (panels.length - 1) * gap + pad * 2
  const rects = panels.map((p, idx) => ({
    panel: p,
    x: pad,
    y: headerH + pad + idx * (panelH + gap),
    w: canvasW - pad * 2,
    h: panelH,
    radius: 4,
    border: 6
  }))
  return { canvasW, canvasH, headerH, rects }
}

function renderComicToCanvas(canvas, draft, imagesMap, selectedPanelId = '', selectedBubbleId = '') {
  if (!canvas || !draft) return null
  const geom = getComicLayoutRects(draft)
  canvas.width = geom.canvasW
  canvas.height = geom.canvasH
  const ctx = canvas.getContext('2d')
  if (!ctx) return geom

  // Layer 4: Page background + optional 4-koma colorful banner title
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, geom.canvasW, geom.canvasH)
  if (draft.title) {
    ctx.save()
    ctx.font = draft.layout === 'grid-2x2'
      ? '900 56px "Microsoft YaHei", "PingFang SC", sans-serif'
      : '800 34px "Microsoft YaHei", "PingFang SC", sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const ty = geom.headerH * 0.56
    ctx.lineJoin = 'round'
    ctx.lineWidth = draft.layout === 'grid-2x2' ? 12 : 6
    ctx.strokeStyle = '#3b3360'
    ctx.strokeText(draft.title, geom.canvasW / 2, ty)
    ctx.fillStyle = draft.layout === 'grid-2x2' ? '#c9c4ff' : '#2f2c44'
    ctx.fillText(draft.title, geom.canvasW / 2, ty)
    ctx.restore()
  }

  for (const r of geom.rects) {
    const p = r.panel
    ctx.save()
    drawRoundedRectPath(ctx, r.x, r.y, r.w, r.h, r.radius)
    ctx.fillStyle = '#f3f4f8'
    ctx.fill()
    ctx.clip()

    // Layer 1: Base image (cover crop)
    const cacheKey = comicImageCacheKey(draft, p.asset_id)
    const img = (cacheKey && imagesMap?.get(cacheKey)) || (p.asset_id && imagesMap?.get(p.asset_id))
    if (img) {
      const scale = Math.max(r.w / img.width, r.h / img.height)
      const dw = img.width * scale
      const dh = img.height * scale
      ctx.drawImage(img, r.x + (r.w - dw) / 2, r.y + (r.h - dh) / 2, dw, dh)
    } else {
      ctx.fillStyle = '#6b7280'
      ctx.font = '600 22px "Microsoft YaHei", sans-serif'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(`${p.id} · ${COMIC_STATUS_LABELS[p.status] || p.status}`, r.x + r.w / 2, r.y + r.h / 2)
    }

    // Layers 2 & 3: Bubbles + Text
    for (const b of p.bubbles || []) {
      drawComicBubble(ctx, b, r.x, r.y, r.w, r.h, p.id === selectedPanelId && b.id === selectedBubbleId)
    }
    ctx.restore()

    // Frame border
    ctx.save()
    drawRoundedRectPath(ctx, r.x, r.y, r.w, r.h, r.radius)
    ctx.lineWidth = p.id === selectedPanelId ? r.border + 2 : r.border
    ctx.strokeStyle = p.id === selectedPanelId ? '#7c6cff' : '#1e1e2e'
    ctx.stroke()
    ctx.restore()
  }
  return geom
}

function ComicStudio({ activeBook = '', books = [], novelCatalog = [], onContextChange = null, refreshTick = 0, showSide = true, showInspector = true }) {
  const [comics, setComics] = useState([])
  const [providers, setProviders] = useState([])
  const [draft, setDraft] = useState(null)
  const [selectedPanelId, setSelectedPanelId] = useState('panel-001')
  const [selectedBubbleId, setSelectedBubbleId] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [newOpen, setNewOpen] = useState(false)
  const [newForm, setNewForm] = useState({ id: '', title: '', series: '', layout: 'grid-2x2', mode: 'standalone', book: activeBook || '' })
  const [seriesFilter, setSeriesFilter] = useState('')
  const [collapsedSeries, setCollapsedSeries] = useState({})
  const [customSeries, setCustomSeries] = useState(() => {
    try {
      const raw = typeof localStorage !== 'undefined' ? localStorage.getItem('hakowire.comic.customSeries') : ''
      const arr = raw ? JSON.parse(raw) : []
      return Array.isArray(arr) ? arr.map(s => String(s || '').trim()).filter(Boolean) : []
    } catch {
      return []
    }
  })
  const [newGroupOpen, setNewGroupOpen] = useState(false)
  const [newGroupName, setNewGroupName] = useState('')
  const [renamingSeries, setRenamingSeries] = useState('')
  const [renameSeriesVal, setRenameSeriesVal] = useState('')
  const [movingKey, setMovingKey] = useState('')
  const [importChapterNo, setImportChapterNo] = useState('1')
  const [zoomMode, setZoomMode] = useState('fit')
  const [batchPolling, setBatchPolling] = useState(false)
  const [pollingPanelId, setPollingPanelId] = useState('')
  const [confirmDeleteKey, setConfirmDeleteKey] = useState('')
  const [imagesTick, setImagesTick] = useState(0)
  const canvasRef = useRef(null)
  const imagesRef = useRef(new Map())
  const geomRef = useRef(null)
  const dragRef = useRef(null)
  const dirtyRef = useRef(false)

  const readPref = key => {
    try { return typeof localStorage !== 'undefined' ? (localStorage.getItem(key) || '') : '' } catch { return '' }
  }
  const writePref = (key, val) => {
    try { if (typeof localStorage !== 'undefined') localStorage.setItem(key, String(val || '')) } catch { /* ignore */ }
  }
  const getPreferredBackendModel = useCallback((list = providers) => {
    const savedB = readPref('hakowire.comic.lastBackend')
    const savedM = readPref('hakowire.comic.lastModel')
    if (savedB) {
      const pr = (list || []).find(item => item.id === savedB)
      if (pr && pr.configured !== false) {
        const models = Array.isArray(pr.models) ? pr.models : []
        const m = (savedM && (!models.length || models.includes(savedM))) ? savedM : (models[0] || '')
        return { backend: savedB, model_id: m }
      }
    }
    const nonMock = (list || []).find(item => item.id !== 'mock' && item.configured === true)
    if (nonMock) {
      const models = Array.isArray(nonMock.models) ? nonMock.models : []
      return { backend: nonMock.id, model_id: models[0] || '' }
    }
    return { backend: 'mock', model_id: 'mock-png-v1' }
  }, [providers])

  const refreshList = useCallback(async () => {
    try {
      const data = await api('/comic/list')
      setComics(Array.isArray(data?.comics) ? data.comics : [])
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [])

  const loadProviders = useCallback(async () => {
    try {
      const data = await api('/comic/providers')
      setProviders(Array.isArray(data?.providers) ? data.providers : [])
    } catch { /* degraded display */ }
  }, [])

  useEffect(() => {
    void refreshList()
    void loadProviders()
  }, [refreshList, loadProviders])

  useEffect(() => {
    if (!refreshTick) return
    void refreshList()
    if (draft?.id) {
      if (dirtyRef.current) {
        const qs = new URLSearchParams({
          comic_id: draft.id,
          mode: draft.mode || 'standalone',
          book: draft.linked_book || ''
        })
        void (async () => {
          try {
            const data = await api('/comic/draft?' + qs.toString())
            if (data?.draft) {
              setDraft(prev => (prev && prev.id === data.draft.id ? mergeServerDraftStatus(prev, data.draft) : prev))
            }
          } catch { /* ignore */ }
        })()
      } else {
        void openComic({ id: draft.id, mode: draft.mode, linked_book: draft.linked_book })
      }
    }
  }, [refreshTick])

  useEffect(() => {
    if (typeof onContextChange !== 'function') return
    onContextChange(draft ? {
      id: draft.id || '',
      title: draft.title || '',
      mode: draft.mode || 'standalone',
      linked_book: draft.linked_book || '',
      linked_chapter: draft.linked_chapter || null,
      layout: draft.layout || 'grid-2x2',
      selectedPanelId: selectedPanelId || ''
    } : null)
  }, [draft, selectedPanelId, onContextChange])

  const openComic = useCallback(async (item) => {
    setBusy(true); setError(''); setNotice('')
    try {
      const qs = new URLSearchParams({
        comic_id: item.id,
        mode: item.mode || 'standalone',
        book: item.linked_book || ''
      })
      const data = await api('/comic/draft?' + qs.toString())
      if (data?.draft) {
        dirtyRef.current = false
        setDraft(data.draft)
        setSelectedPanelId(data.draft.panels?.[0]?.id || 'panel-001')
        setSelectedBubbleId('')
        const hasRunning = (data.draft.panels || []).some(p => p.status === 'running')
        setPollingPanelId('')
        setBatchPolling(hasRunning)
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [])

  // Preload panel PNG assets via main plugin's own host.rest endpoint
  useEffect(() => {
    if (!draft) return
    let alive = true
    const missing = []
    for (const p of draft.panels || []) {
      const key = comicImageCacheKey(draft, p.asset_id)
      if (key && !imagesRef.current.has(key)) missing.push({ assetId: p.asset_id, key })
    }
    if (!missing.length) return
    ;(async () => {
      for (const { assetId, key } of missing) {
        try {
          const qs = new URLSearchParams({
            comic_id: draft.id,
            mode: draft.mode || 'standalone',
            book: draft.linked_book || '',
            asset_id: assetId
          })
          const res = await api('/comic/asset?' + qs.toString())
          if (!alive || !res?.data_b64 || typeof Image === 'undefined') continue
          const img = new Image()
          await new Promise(resolve => {
            img.onload = resolve
            img.onerror = resolve
            img.src = `data:${res.mime_type || 'image/png'};base64,${res.data_b64}`
          })
          if (imagesRef.current.size >= MAX_COMIC_IMAGE_CACHE) {
            const oldestKey = imagesRef.current.keys().next().value
            if (oldestKey !== undefined) imagesRef.current.delete(oldestKey)
          }
          imagesRef.current.set(key, img)
          if (alive) setImagesTick(t => t + 1)
        } catch { /* ignore individual asset failure */ }
      }
    })()
    return () => { alive = false }
  }, [draft])

  useEffect(() => {
    if (!canvasRef.current || !draft) return
    geomRef.current = renderComicToCanvas(canvasRef.current, draft, imagesRef.current, selectedPanelId, selectedBubbleId)
  }, [draft, imagesTick, selectedPanelId, selectedBubbleId])

  const saveDraft = useCallback(async (nextDraft) => {
    setBusy(true); setError('')
    try {
      const res = await api('/comic/draft', {
        method: 'PUT',
        body: {
          comic_id: nextDraft.id,
          mode: nextDraft.mode,
          book: nextDraft.linked_book || '',
          expected_revision: nextDraft.revision,
          draft: nextDraft
        }
      })
      if (res?.draft) {
        dirtyRef.current = false
        setDraft(res.draft)
        setNotice(`已保存 r${res.draft.revision}`)
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [])

  const createNewComic = useCallback(async () => {
    const id = newForm.id.trim()
    if (!id) return
    setBusy(true); setError('')
    try {
      const pref = getPreferredBackendModel(providers)
      const res = await api('/comic/create', {
        method: 'POST',
        body: {
          id,
          title: newForm.title.trim() || id,
          series: (newForm.series || '').trim(),
          layout: newForm.layout,
          mode: newForm.mode,
          linked_book: newForm.mode === 'novel-linked' ? (newForm.book || activeBook) : '',
          style_preset: newForm.layout === 'grid-2x2' ? 'chibi-2x2' : 'manga-strip',
          bubble_mode: 'canvas',
          backend: pref.backend,
          model_id: pref.model_id
        }
      })
      if (res?.draft) {
        dirtyRef.current = false
        setDraft(res.draft)
        setSelectedPanelId(res.draft.panels?.[0]?.id || 'panel-001')
        setNewOpen(false)
        setNewForm({ id: '', title: '', series: newForm.series || '', layout: 'grid-2x2', mode: 'standalone', book: activeBook || '' })
        void refreshList()
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [newForm, activeBook, refreshList, getPreferredBackendModel, providers])

  const selectedPanel = useMemo(
    () => (draft?.panels || []).find(p => p.id === selectedPanelId) || null,
    [draft, selectedPanelId]
  )
  const selectedBubble = useMemo(
    () => (selectedPanel?.bubbles || []).find(b => b.id === selectedBubbleId) || null,
    [selectedPanel, selectedBubbleId]
  )

  const mutatePanel = useCallback((pid, updater) => {
    dirtyRef.current = true
    setDraft(prev => {
      if (!prev) return prev
      return {
        ...prev,
        panels: prev.panels.map(p => (p.id === pid ? updater(p) : p))
      }
    })
  }, [])

  const generatePanel = useCallback(async (pid) => {
    if (!draft) return
    const p = draft.panels.find(item => item.id === pid)
    if (!p) return
    setBusy(true); setError(''); setNotice(`正在生成 ${pid}…`)
    try {
      const res = await api('/comic/panel/generate', {
        method: 'POST',
        body: {
          comic_id: draft.id,
          mode: draft.mode,
          book: draft.linked_book || '',
          panel_id: pid,
          backend: p.backend || 'mock',
          model_id: p.model_id || 'mock-png-v1',
          seed: p.seed,
          prompt: p.prompt || '',
          async: true
        }
      })
      if (res?.draft) {
        setDraft(prev => (prev && prev.id === res.draft.id ? mergeServerDraftStatus(prev, res.draft) : prev))
      }
      if (res?.started) {
        setPollingPanelId(pid)
        setBatchPolling(true)
        setNotice(`正在后台生成 ${pid}（本地 ComfyUI 约需 30–90 秒，进度自动刷新）…`)
      } else {
        setNotice(res?.ok ? `${pid} 已生成` : `${pid} 生成未成功：${res?.panel?.error || ''}`)
        void refreshList()
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [draft, refreshList])

  const pauseBatch = useCallback(async () => {
    if (!draft) return
    setBatchPolling(false)
    setPollingPanelId('')
    try {
      const res = await api('/comic/batch/pause', {
        method: 'POST',
        body: { comic_id: draft.id, mode: draft.mode, book: draft.linked_book || '' }
      })
      if (res?.draft) {
        setDraft(prev => (prev && prev.id === res.draft.id ? mergeServerDraftStatus(prev, res.draft) : prev))
      }
      setNotice('已暂停（不再提交下一格）')
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [draft])

  const startBatch = useCallback(async () => {
    if (!draft) return
    setError('')
    const activePanel = (draft.panels || []).find(item => item.id === selectedPanelId) || draft.panels?.[0]
    const activeBackend = draft.default_backend || activePanel?.backend || getPreferredBackendModel(providers).backend
    const activeModel = draft.default_model_id || activePanel?.model_id || getPreferredBackendModel(providers).model_id
    try {
      const res = await api('/comic/batch/start', {
        method: 'POST',
        body: {
          comic_id: draft.id,
          mode: draft.mode,
          book: draft.linked_book || '',
          backend: activeBackend,
          model_id: activeModel,
          panels: (draft.panels || []).map(p => ({
            id: p.id,
            prompt: p.prompt || '',
            backend: p.backend || activeBackend,
            model_id: p.model_id || activeModel,
            seed: p.seed
          }))
        }
      })
      if (res?.draft) {
        setDraft(prev => (prev && prev.id === res.draft.id ? mergeServerDraftStatus(prev, res.draft) : prev))
      }
      setPollingPanelId('')
      setBatchPolling(true)
      setNotice(draft.paused ? '已继续逐格串行生成，进度自动刷新中…' : '已开始逐格串行生成，进度自动刷新中…')
      const qs = new URLSearchParams({
        comic_id: draft.id,
        mode: draft.mode || 'standalone',
        book: draft.linked_book || ''
      })
      try {
        const snap = await api('/comic/draft?' + qs.toString())
        if (snap?.draft) {
          setDraft(prev => (prev && prev.id === snap.draft.id ? mergeServerDraftStatus(prev, snap.draft) : prev))
        }
        void refreshList()
      } catch { /* interval will retry */ }
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [draft, refreshList])

  const openComicFolder = useCallback(async (target) => {
    if (!target?.id) return
    setError('')
    try {
      const res = await api('/comic/open-folder', {
        method: 'POST',
        body: { comic_id: target.id, mode: target.mode || 'standalone', book: target.linked_book || '' }
      })
      setNotice(`已打开文件夹：${res?.path || target.id}`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [])

  const deleteComicProject = useCallback(async (item) => {
    if (!item?.id) return
    setBusy(true); setError('')
    try {
      await api('/comic/delete', {
        method: 'POST',
        body: { comic_id: item.id, mode: item.mode || 'standalone', book: item.linked_book || '' }
      })
      setConfirmDeleteKey('')
      const prefix = `${item.id}|${item.mode || 'standalone'}|`
      for (const k of Array.from(imagesRef.current.keys())) {
        if (k.startsWith(prefix)) imagesRef.current.delete(k)
      }
      if (draft?.id === item.id && (draft?.mode || 'standalone') === (item.mode || 'standalone') && (draft?.linked_book || '') === (item.linked_book || '')) {
        dirtyRef.current = false
        setDraft(null)
        setSelectedBubbleId('')
        setBatchPolling(false)
        setPollingPanelId('')
      }
      setNotice(`已删除漫画项目：${item.title || item.id}`)
      void refreshList()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [draft, refreshList])

  useEffect(() => {
    if (!batchPolling || !draft?.id) return
    let alive = true
    const qs = new URLSearchParams({
      comic_id: draft.id,
      mode: draft.mode || 'standalone',
      book: draft.linked_book || ''
    })
    const timer = setInterval(async () => {
      if (!alive) return
      try {
        const data = await api('/comic/draft?' + qs.toString())
        if (!alive || !data?.draft) return
        const next = data.draft
        setDraft(prev => (prev && prev.id === next.id ? mergeServerDraftStatus(prev, next) : prev))
        void refreshList()
        const panels = next.panels || []
        if (pollingPanelId) {
          const tp = panels.find(p => p.id === pollingPanelId)
          if (!tp || tp.status !== 'running') {
            setBatchPolling(false)
            setPollingPanelId('')
            setNotice(tp?.status === 'succeeded'
              ? `${pollingPanelId} 已生成`
              : `${pollingPanelId} 生成未成功：${tp?.error || tp?.status || ''}`)
          }
          return
        }
        const hasRunning = panels.some(p => p.status === 'running')
        const allTerminal = panels.length > 0 && panels.every(p =>
          p.status === 'succeeded' || p.status === 'failed' || p.status === 'unknown' || p.status === 'interrupted'
        )
        if (!hasRunning && (next.paused || allTerminal)) {
          setBatchPolling(false)
          const okCount = panels.filter(p => p.status === 'succeeded').length
          setNotice(next.paused ? `已暂停（已完成 ${okCount}/${panels.length} 格）` : `批量生成结束（${okCount}/${panels.length} 格已完成）`)
        }
      } catch { /* keep polling */ }
    }, 1500)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [batchPolling, pollingPanelId, draft?.id, draft?.mode, draft?.linked_book, refreshList])

  const exportPng = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas || !draft) return
    try {
      renderComicToCanvas(canvas, draft, imagesRef.current, '', '')
      const url = canvas.toDataURL('image/png')
      renderComicToCanvas(canvas, draft, imagesRef.current, selectedPanelId, selectedBubbleId)
      const a = document.createElement('a')
      a.href = url
      a.download = `${draft.id || 'comic'}.png`
      a.click()
      setNotice('已导出合成 PNG')
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [draft, selectedPanelId, selectedBubbleId])

  const canvasPointerDown = useCallback(event => {
    const canvas = canvasRef.current
    const geom = geomRef.current
    if (!canvas || !geom || !draft) return
    const box = canvas.getBoundingClientRect()
    const cx = (event.clientX - box.left) * (canvas.width / Math.max(1, box.width))
    const cy = (event.clientY - box.top) * (canvas.height / Math.max(1, box.height))
    for (const r of geom.rects) {
      if (cx >= r.x && cx <= r.x + r.w && cy >= r.y && cy <= r.y + r.h) {
        setSelectedPanelId(r.panel.id)
        const bubbles = (r.panel.bubbles || []).slice().reverse()
        // Check resize handles first for selected bubble
        const selB = bubbles.find(b => b.id === selectedBubbleId)
        if (selB) {
          const rx = r.x + (selB.x + selB.w) * r.w
          const ry = r.y + (selB.y + selB.h) * r.h
          if (Math.hypot(cx - rx, cy - ry) <= 20) {
            try { canvas.setPointerCapture?.(event.pointerId) } catch { /* ignore */ }
            dragRef.current = {
              mode: 'resize',
              panelId: r.panel.id,
              bubbleId: selB.id,
              rect: r,
              startX: cx,
              startY: cy,
              origW: selB.w,
              origH: selB.h
            }
            return
          }
        }
        // Check tail tip handles next (prioritize currently selected bubble)
        const tailOrder = bubbles.slice().sort((a, b) => (b.id === selectedBubbleId ? 1 : 0) - (a.id === selectedBubbleId ? 1 : 0))
        for (const b of tailOrder) {
          if (b.kind !== 'speech') continue
          const tx = r.x + b.tail_x * r.w
          const ty = r.y + b.tail_y * r.h
          if (Math.hypot(cx - tx, cy - ty) <= 24) {
            setSelectedBubbleId(b.id)
            try { canvas.setPointerCapture?.(event.pointerId) } catch { /* ignore */ }
            dragRef.current = {
              mode: 'tail',
              panelId: r.panel.id,
              bubbleId: b.id,
              rect: r,
              startX: cx,
              startY: cy,
              origTailX: b.tail_x,
              origTailY: b.tail_y
            }
            return
          }
        }
        for (const b of bubbles) {
          const bx = r.x + b.x * r.w
          const by = r.y + b.y * r.h
          const bw = b.w * r.w
          const bh = b.h * r.h
          if (cx >= bx && cx <= bx + bw && cy >= by && cy <= by + bh) {
            setSelectedBubbleId(b.id)
            try { canvas.setPointerCapture?.(event.pointerId) } catch { /* ignore */ }
            dragRef.current = {
              mode: 'move',
              panelId: r.panel.id,
              bubbleId: b.id,
              rect: r,
              startX: cx,
              startY: cy,
              origX: b.x,
              origY: b.y,
              origTailX: b.tail_x,
              origTailY: b.tail_y
            }
            return
          }
        }
        setSelectedBubbleId('')
        return
      }
    }
  }, [draft, selectedBubbleId])

  const canvasPointerMove = useCallback(event => {
    const drag = dragRef.current
    const canvas = canvasRef.current
    if (!drag || !canvas) return
    const box = canvas.getBoundingClientRect()
    const cx = (event.clientX - box.left) * (canvas.width / Math.max(1, box.width))
    const cy = (event.clientY - box.top) * (canvas.height / Math.max(1, box.height))
    const dx = (cx - drag.startX) / Math.max(1, drag.rect.w)
    const dy = (cy - drag.startY) / Math.max(1, drag.rect.h)
    mutatePanel(drag.panelId, p => ({
      ...p,
      bubbles: p.bubbles.map(b => {
        if (b.id !== drag.bubbleId) return b
        if (drag.mode === 'resize') {
          const nw = Math.min(0.85 - b.x, Math.max(0.14, drag.origW + dx))
          const nh = Math.min(0.85 - b.y, Math.max(0.10, drag.origH + dy))
          return clampRelativeBubble({ ...b, w: nw, h: nh })
        }
        if (drag.mode === 'tail') {
          return clampRelativeBubble({
            ...b,
            tail_x: clamp01(drag.origTailX + dx, drag.origTailX),
            tail_y: clamp01(drag.origTailY + dy, drag.origTailY)
          })
        }
        const nx = clamp01(Math.min(drag.origX + dx, 1 - b.w), drag.origX)
        const ny = clamp01(Math.min(drag.origY + dy, 1 - b.h), drag.origY)
        const adx = nx - drag.origX
        const ady = ny - drag.origY
        return clampRelativeBubble({
          ...b,
          x: nx,
          y: ny,
          tail_x: clamp01(drag.origTailX + adx, b.tail_x),
          tail_y: clamp01(drag.origTailY + ady, b.tail_y)
        })
      })
    }))
  }, [mutatePanel])

  const canvasPointerUp = useCallback(event => {
    if (dragRef.current && event?.pointerId !== undefined) {
      try { canvasRef.current?.releasePointerCapture?.(event.pointerId) } catch { /* ignore */ }
    }
    dragRef.current = null
  }, [])

  const activeProvider = useMemo(
    () => (providers || []).find(pr => pr.id === (selectedPanel?.backend || 'mock')) || null,
    [providers, selectedPanel?.backend]
  )

  const saveCustomSeries = useCallback(nextList => {
    const clean = Array.from(new Set((nextList || []).map(s => String(s || '').trim()).filter(Boolean)))
    setCustomSeries(clean)
    try {
      if (typeof localStorage !== 'undefined') localStorage.setItem('hakowire.comic.customSeries', JSON.stringify(clean))
    } catch { /* ignore */ }
  }, [])

  const createSeriesGroup = useCallback(() => {
    const name = newGroupName.trim().slice(0, 60)
    if (!name) return
    if (!customSeries.includes(name)) saveCustomSeries([...customSeries, name])
    setNewGroupName('')
    setNewGroupOpen(false)
    setNotice(`已创建分组：${name}`)
  }, [newGroupName, customSeries, saveCustomSeries])

  const commitRenameSeries = useCallback(async (oldName) => {
    const nextName = renameSeriesVal.trim().slice(0, 60)
    if (!oldName || nextName === oldName) {
      setRenamingSeries('')
      return
    }
    setBusy(true); setError('')
    try {
      const res = await api('/comic/series/rename', {
        method: 'POST',
        body: { old_series: oldName, new_series: nextName }
      })
      const replaced = customSeries.map(s => (s === oldName ? nextName : s)).filter(Boolean)
      saveCustomSeries(replaced)
      setDraft(d => {
        if (!d) return d
        const matched = Array.isArray(res?.updated_comics)
          ? res.updated_comics.find(u =>
              u?.id === d.id &&
              (u?.mode || 'standalone') === (d.mode || 'standalone') &&
              (u?.linked_book || '') === (d.linked_book || '')
            )
          : null
        if (matched) {
          return {
            ...d,
            series: matched.series !== undefined ? matched.series : nextName,
            revision: Number(matched.revision ?? (Number(d.revision || 0) + 1))
          }
        }
        if (String(d.series || '').trim() === oldName) {
          const bumped = !Array.isArray(res?.updated_comics) && res?.updated_count !== 0
          return {
            ...d,
            series: nextName,
            revision: bumped ? Number(d.revision || 0) + 1 : d.revision
          }
        }
        return d
      })
      setRenamingSeries('')
      setRenameSeriesVal('')
      setNotice(nextName ? `已将「${oldName}」重命名为「${nextName}」（更新 ${res?.updated_count || 0} 项）` : `已解散分组「${oldName}」`)
      void refreshList()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [renameSeriesVal, customSeries, saveCustomSeries, draft, refreshList])

  const importNovelChapter = useCallback(async () => {
    if (!draft?.id || !draft?.linked_book) return
    const ch = Math.max(1, parseInt(String(importChapterNo || '1'), 10) || 1)
    setBusy(true); setError('')
    try {
      const res = await api('/comic/import-from-chapter', {
        method: 'POST',
        body: { comic_id: draft.id, book: draft.linked_book, chapter: ch }
      })
      if (res?.draft) {
        dirtyRef.current = false
        setDraft(res.draft)
      }
      setNotice(`已导入《${draft.linked_book}》第 ${ch} 章分镜提示词`)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [draft, importChapterNo])

  const moveComicToSeries = useCallback(async (item, nextSeries) => {
    if (!item?.id) return
    const targetSeries = String(nextSeries || '').trim().slice(0, 60)
    setBusy(true); setError('')
    try {
      const res = await api('/comic/series/move', {
        method: 'POST',
        body: { comic_id: item.id, mode: item.mode || 'standalone', book: item.linked_book || '', series: targetSeries }
      })
      if (draft && draft.id === item.id && (draft.mode || 'standalone') === (item.mode || 'standalone') && (draft.linked_book || '') === (item.linked_book || '')) {
        if (res?.draft) setDraft(res.draft)
      }
      setMovingKey('')
      setNotice(`已移入分组：${targetSeries || '未分组'}`)
      void refreshList()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }, [draft, refreshList])

  const existingSeries = useMemo(
    () => Array.from(new Set([...(customSeries || []), ...(comics || []).map(c => String(c.series || '').trim())].filter(Boolean))).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN')),
    [comics, customSeries]
  )
  const groupedComics = useMemo(() => {
    const q = seriesFilter.trim().toLowerCase()
    const filtered = (comics || []).filter(item => {
      if (!q) return true
      return [item.title, item.id, item.series, item.linked_book].some(v => String(v || '').toLowerCase().includes(q))
    })
    const map = new Map()
    for (const s of customSeries || []) {
      const name = String(s || '').trim()
      if (!name) continue
      if (!q || name.toLowerCase().includes(q)) map.set(name, [])
    }
    for (const item of filtered) {
      const key = String(item.series || '').trim() || '未分组'
      if (!map.has(key)) map.set(key, [])
      map.get(key).push(item)
    }
    return Array.from(map.entries()).sort((a, b) => {
      if (a[0] === '未分组') return 1
      if (b[0] === '未分组') return -1
      return a[0].localeCompare(b[0], 'zh-Hans-CN')
    })
  }, [comics, customSeries, seriesFilter])

  const renderComicCard = item => {
    const total = Math.max(1, Number(item.panel_count) || 1)
    const done = Math.max(0, Number(item.succeeded_count) || 0)
    const pct = Math.min(100, Math.round((done / total) * 100))
    const itemKey = `${item.mode}:${item.linked_book}:${item.id}`
    const isActive = draft?.id === item.id && draft?.mode === item.mode
    const isConfirming = confirmDeleteKey === itemKey
    return jsxs('div', {
      className: 'hw-comic-item-card' + (isActive ? ' active' : ''),
      children: [
        jsxs('button', {
          type: 'button',
          className: 'hw-comic-item',
          onClick: () => void openComic(item),
          children: [
            jsxs('div', {
              className: 'hw-comic-item-top',
              children: [
                jsx('span', { children: item.title || item.id }),
                jsx('em', { className: 'hw-comic-chip', children: item.layout === 'grid-2x2' ? '2×2' : '1×N' })
              ]
            }),
            item.mode === 'novel-linked' && item.linked_book
              ? jsxs('div', {
                  className: 'hw-comic-item-link',
                  children: [hakowireIcon('link', 11), jsx('span', { children: item.linked_book })]
                })
              : null,
            jsxs('div', {
              className: 'hw-comic-item-meta',
              children: [
                jsx('small', { children: `${done}/${item.panel_count} 格` }),
                jsx('small', { children: `${pct}%` })
              ]
            }),
            jsx('div', {
              className: 'hw-comic-prog',
              children: jsx('div', { className: 'hw-comic-prog-fill', style: { width: `${pct}%` } })
            })
          ]
        }),
        isConfirming
          ? jsxs('div', {
              className: 'hw-comic-item-confirm',
              children: [
                jsx('span', { children: '确认删除？' }),
                jsx('button', {
                  type: 'button',
                  className: 'hw-comic-btn-danger',
                  disabled: busy,
                  onClick: () => void deleteComicProject(item),
                  children: '确认'
                }),
                jsx('button', {
                  type: 'button',
                  className: 'hw-comic-btn-ghost',
                  onClick: () => setConfirmDeleteKey(''),
                  children: '取消'
                })
              ]
            })
          : movingKey === itemKey
          ? jsxs('div', {
              className: 'hw-comic-move-row',
              children: [
                jsx('select', {
                  value: String(item.series || '').trim(),
                  onChange: e => void moveComicToSeries(item, e.target.value),
                  children: [
                    jsx('option', { value: '', children: '未分组' }, '__none__'),
                    ...existingSeries.map(name => jsx('option', { value: name, children: name }, name))
                  ]
                }),
                jsx('button', {
                  type: 'button',
                  className: 'hw-comic-btn-ghost',
                  onClick: () => setMovingKey(''),
                  children: '取消'
                })
              ]
            })
          : jsxs('div', {
              className: 'hw-comic-item-actions',
              children: [
                jsxs('button', {
                  type: 'button',
                  className: 'hw-comic-btn-ghost',
                  title: '移动到分组',
                  onClick: () => setMovingKey(itemKey),
                  children: [hakowireIcon('sliders', 11), '分组']
                }),
                jsxs('button', {
                  type: 'button',
                  className: 'hw-comic-btn-ghost',
                  title: '打开项目文件夹',
                  onClick: () => void openComicFolder(item),
                  children: [hakowireIcon('folder', 12), '目录']
                }),
                jsxs('button', {
                  type: 'button',
                  className: 'hw-comic-btn-ghost hw-comic-icon-danger',
                  title: '删除项目',
                  onClick: () => setConfirmDeleteKey(itemKey),
                  children: [hakowireIcon('trash', 12), '删除']
                })
              ]
            })
      ]
    }, itemKey)
  }

  return jsxs('div', {
    className: 'hw-comic-root',
    'data-side': showSide ? 'open' : 'closed',
    'data-inspector': showInspector ? 'open' : 'closed',
    children: [
      jsxs('aside', {
        className: 'hw-comic-side',
        hidden: !showSide,
        children: [
          jsxs('div', {
            className: 'hw-comic-side-head',
            children: [
              jsxs('div', {
                className: 'hw-comic-side-title',
                children: [
                  jsx('strong', { children: '漫画项目' }),
                  jsx('span', { className: 'hw-comic-count', children: comics.length })
                ]
              }),
              jsxs('button', {
                type: 'button',
                className: 'hw-comic-btn-accent',
                onClick: () => setNewOpen(o => !o),
                children: [hakowireIcon('add', 13), '新建']
              })
            ]
          }),
          newOpen ? jsxs('div', {
            className: 'hw-comic-new',
            children: [
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '项目 ID' }),
                  jsx('input', {
                    placeholder: '例如 ep01',
                    value: newForm.id,
                    onChange: e => setNewForm(f => ({ ...f, id: e.target.value }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '标题' }),
                  jsx('input', {
                    placeholder: '漫画标题',
                    value: newForm.title,
                    onChange: e => setNewForm(f => ({ ...f, title: e.target.value }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '系列 / 文件夹' }),
                  jsx('input', {
                    list: 'hw-comic-series-list',
                    placeholder: '可选，同系列自动收纳',
                    value: newForm.series || '',
                    onChange: e => setNewForm(f => ({ ...f, series: e.target.value }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '版式' }),
                  jsxs('div', {
                    className: 'hw-comic-seg',
                    role: 'group',
                    'aria-label': '漫画版式',
                    children: [
                      jsxs('button', {
                        type: 'button',
                        className: newForm.layout === 'grid-2x2' ? 'active' : '',
                        onClick: () => setNewForm(f => ({ ...f, layout: 'grid-2x2' })),
                        children: [hakowireIcon('comic', 12), '2×2 四格']
                      }),
                      jsxs('button', {
                        type: 'button',
                        className: newForm.layout === 'strip-1xn' ? 'active' : '',
                        onClick: () => setNewForm(f => ({ ...f, layout: 'strip-1xn' })),
                        children: [hakowireIcon('strip', 12), '1×N 条漫']
                      })
                    ]
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '模式' }),
                  jsxs('select', {
                    value: newForm.mode,
                    onChange: e => setNewForm(f => ({ ...f, mode: e.target.value })),
                    children: [
                      jsx('option', { value: 'standalone', children: '独立漫画' }),
                      jsx('option', { value: 'novel-linked', children: '联动小说' })
                    ]
                  })
                ]
              }),
              newForm.mode === 'novel-linked' ? jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '关联书目' }),
                  jsx('select', {
                    value: newForm.book || activeBook,
                    onChange: e => setNewForm(f => ({ ...f, book: e.target.value })),
                    children: (books || []).map(name => jsx('option', { value: name, children: name }, name))
                  })
                ]
              }) : null,
              jsx('button', {
                type: 'button',
                className: 'hw-comic-btn-primary',
                disabled: busy || !newForm.id.trim(),
                onClick: () => void createNewComic(),
                children: '创建项目'
              })
            ]
          }) : null,
          jsx('datalist', {
            id: 'hw-comic-series-list',
            children: existingSeries.map(name => jsx('option', { value: name }, name))
          }),
          jsxs('div', {
            className: 'hw-comic-filter-row',
            children: [
              jsx('input', {
                className: 'hw-comic-series-filter',
                placeholder: '筛选标题 / 系列…',
                value: seriesFilter,
                onChange: e => setSeriesFilter(e.target.value)
              }),
              jsxs('button', {
                type: 'button',
                className: 'hw-comic-btn-ghost hw-comic-newgroup-btn',
                title: '新建系列分组',
                onClick: () => setNewGroupOpen(o => !o),
                children: [hakowireIcon('add', 11), '分组']
              })
            ]
          }),
          newGroupOpen ? jsxs('div', {
            className: 'hw-comic-inline-bar',
            children: [
              jsx('input', {
                placeholder: '新分组名称',
                value: newGroupName,
                onChange: e => setNewGroupName(e.target.value),
                onKeyDown: e => { if (e.key === 'Enter') createSeriesGroup() }
              }),
              jsx('button', {
                type: 'button',
                className: 'hw-comic-btn-accent',
                disabled: !newGroupName.trim(),
                onClick: createSeriesGroup,
                children: '创建'
              })
            ]
          }) : null,
          jsx('div', {
            className: 'hw-comic-list',
            children: groupedComics.length
              ? groupedComics.map(([seriesName, items]) => {
                  const isCollapsed = !!collapsedSeries[seriesName]
                  const isUnnamed = seriesName === '未分组'
                  const isRenaming = renamingSeries === seriesName
                  return jsxs('div', {
                    className: 'hw-comic-series-group',
                    children: [
                      isRenaming
                        ? jsxs('div', {
                            className: 'hw-comic-inline-bar',
                            children: [
                              jsx('input', {
                                value: renameSeriesVal,
                                placeholder: '留空则解散分组',
                                onChange: e => setRenameSeriesVal(e.target.value),
                                onKeyDown: e => { if (e.key === 'Enter') void commitRenameSeries(seriesName) }
                              }),
                              jsx('button', {
                                type: 'button',
                                className: 'hw-comic-btn-accent',
                                disabled: busy,
                                onClick: () => void commitRenameSeries(seriesName),
                                children: '保存'
                              }),
                              jsx('button', {
                                type: 'button',
                                className: 'hw-comic-btn-ghost',
                                onClick: () => setRenamingSeries(''),
                                children: '取消'
                              })
                            ]
                          })
                        : jsxs('div', {
                            className: 'hw-comic-series-head-row',
                            children: [
                              jsxs('button', {
                                type: 'button',
                                className: 'hw-comic-series-head',
                                onClick: () => setCollapsedSeries(prev => ({ ...prev, [seriesName]: !prev[seriesName] })),
                                children: [
                                  jsxs('span', {
                                    className: 'hw-comic-series-head-left',
                                    children: [
                                      hakowireIcon('folder', 12),
                                      jsx('span', { children: seriesName })
                                    ]
                                  }),
                                  jsx('span', { className: 'hw-comic-count', children: `${isCollapsed ? '▸ ' : ''}${items.length}` })
                                ]
                              }),
                              isUnnamed ? null : jsx('button', {
                                type: 'button',
                                className: 'hw-comic-series-rename-btn',
                                title: '重命名分组',
                                onClick: () => { setRenamingSeries(seriesName); setRenameSeriesVal(seriesName) },
                                children: hakowireIcon('pen', 11)
                              })
                            ]
                          }),
                      isCollapsed ? null : (
                        items.length
                          ? items.map(renderComicCard)
                          : jsx('small', { className: 'hw-comic-empty', style: { paddingLeft: '6px' }, children: '空分组（点卡片「分组」移入）' })
                      )
                    ]
                  }, 'series:' + seriesName)
                })
              : jsxs('div', {
                  className: 'hw-comic-empty-card',
                  children: [
                    hakowireIcon('comic', 18),
                    jsx('p', { className: 'hw-comic-empty', children: seriesFilter.trim() ? '无匹配漫画项目' : '还没有漫画项目' }),
                    jsx('small', { className: 'hw-comic-empty', children: seriesFilter.trim() ? '清空筛选查看全部项目。' : '点击右上角「新建」或右侧模板卡片开始。' })
                  ]
                })
          })
        ]
      }),
      jsxs('main', {
        className: 'hw-comic-canvas-wrap',
        children: [
          error ? jsx('div', { className: 'ink-error', children: error }) : null,
          notice ? jsx('div', { className: 'hw-comic-notice', children: notice }) : null,
          draft ? jsxs('div', {
            className: 'hw-comic-toolbar',
            children: [
              jsxs('div', {
                className: 'hw-comic-title-wrap',
                children: [
                  jsx('input', {
                    className: 'hw-comic-title-input',
                    value: draft.title || '',
                    placeholder: '漫画标题',
                    onChange: e => {
                      dirtyRef.current = true
                      setDraft(d => ({ ...d, title: e.target.value }))
                    }
                  }),
                  jsx('input', {
                    className: 'hw-comic-series-input',
                    list: 'hw-comic-series-list',
                    value: draft.series || '',
                    placeholder: '系列',
                    title: '所属系列 / 文件夹（保存后生效）',
                    onChange: e => {
                      dirtyRef.current = true
                      setDraft(d => ({ ...d, series: e.target.value }))
                    }
                  }),
                  jsx('span', { className: 'hw-comic-rev', children: `r${draft.revision}` })
                ]
              }),
              jsx('span', { className: 'hw-comic-divider', 'aria-hidden': true }),
              jsxs('div', {
                className: 'hw-comic-zoom',
                role: 'group',
                'aria-label': '画布缩放',
                children: [
                  jsx('button', { type: 'button', className: zoomMode === 'fit' ? 'active' : '', onClick: () => setZoomMode('fit'), children: '适应' }),
                  jsx('button', { type: 'button', className: zoomMode === '75' ? 'active' : '', onClick: () => setZoomMode('75'), children: '75%' }),
                  jsx('button', { type: 'button', className: zoomMode === '100' ? 'active' : '', onClick: () => setZoomMode('100'), children: '100%' })
                ]
              }),
              jsx('span', { className: 'hw-comic-divider', 'aria-hidden': true }),
              jsxs('div', {
                className: 'hw-comic-toolbar-actions',
                children: [
                  jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-btn-ghost',
                    disabled: busy,
                    onClick: () => void saveDraft(draft),
                    children: [hakowireIcon('save', 13), '保存']
                  }),
                  jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-btn-primary',
                    disabled: busy || batchPolling,
                    onClick: () => void startBatch(),
                    children: [hakowireIcon('sparkles', 13), batchPolling ? '生成中…' : (draft.paused ? '继续生成' : '逐格生成')]
                  }),
                  jsxs('button', {
                    type: 'button',
                    className: draft.paused ? 'hw-comic-btn-warn' : 'hw-comic-btn-ghost',
                    onClick: () => void (draft.paused ? startBatch() : pauseBatch()),
                    children: [hakowireIcon(draft.paused ? 'play' : 'pause', 13), draft.paused ? '继续' : '暂停']
                  }),
                  jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-btn-ghost',
                    onClick: exportPng,
                    children: [hakowireIcon('download', 13), '导出 PNG']
                  }),
                  jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-btn-ghost',
                    title: '打开项目所在文件夹',
                    onClick: () => void openComicFolder(draft),
                    children: [hakowireIcon('folder', 13), '目录']
                  })
                ]
              })
            ]
          }) : null,
          draft
            ? jsx('div', {
                className: 'hw-comic-stage-frame',
                'data-zoom': zoomMode,
                children: jsx('canvas', {
                  ref: canvasRef,
                  className: 'hw-comic-canvas',
                  onPointerDown: canvasPointerDown,
                  onPointerMove: canvasPointerMove,
                  onPointerUp: canvasPointerUp,
                  onPointerCancel: canvasPointerUp
                })
              })
            : jsx('div', {
                className: 'hw-comic-empty-stage',
                children: jsxs('div', {
                  className: 'hw-comic-hero',
                  children: [
                    jsx('div', { className: 'hw-comic-hero-icon', children: hakowireIcon('comic', 30) }),
                    jsx('h2', { children: '开始创作漫画分镜' }),
                    jsx('p', { children: '支持 2×2 Q版四格与 1×N 日系竖排条漫，气泡在画布上自由拖动，可独立创作或联动小说目录与下方 Hermes 对话。' }),
                    jsxs('div', {
                      className: 'hw-comic-template-grid',
                      children: [
                        jsxs('button', {
                          type: 'button',
                          className: 'hw-comic-template-card',
                          onClick: () => {
                            setNewForm(f => ({ ...f, layout: 'grid-2x2' }))
                            setNewOpen(true)
                          },
                          children: [
                            jsx('span', { className: 'hw-comic-tpl-icon', children: hakowireIcon('comic', 18) }),
                            jsx('strong', { children: '2×2 四格漫画' }),
                            jsx('small', { children: 'Q版横排 · 4格固定 · 气泡留白' })
                          ]
                        }),
                        jsxs('button', {
                          type: 'button',
                          className: 'hw-comic-template-card',
                          onClick: () => {
                            setNewForm(f => ({ ...f, layout: 'strip-1xn' }))
                            setNewOpen(true)
                          },
                          children: [
                            jsx('span', { className: 'hw-comic-tpl-icon', children: hakowireIcon('strip', 18) }),
                            jsx('strong', { children: '1×N 竖排条漫' }),
                            jsx('small', { children: '日系竖排 · 1~12格 · 从右向左台词' })
                          ]
                        })
                      ]
                    })
                  ]
                })
              })
        ]
      }),
      jsxs('aside', {
        className: 'hw-comic-inspector',
        hidden: !showInspector,
        children: [
          draft?.mode === 'novel-linked' && draft?.linked_book ? jsxs('div', {
            className: 'hw-comic-sec',
            children: [
              jsxs('h4', {
                children: [
                  '小说联动',
                  jsx('span', { className: 'hw-comic-chip', children: draft.linked_book })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-grid2',
                children: [
                  (() => {
                    const entry = (novelCatalog || []).find(b => b.name === draft.linked_book)
                    const chs = Array.isArray(entry?.chapters) ? entry.chapters : []
                    return chs.length
                      ? jsx('select', {
                          value: String(importChapterNo || chs[0]),
                          onChange: e => setImportChapterNo(e.target.value),
                          children: chs.map(n => jsx('option', { value: String(n), children: `第 ${n} 章` }, n))
                        })
                      : jsx('input', {
                          type: 'number',
                          min: 1,
                          value: importChapterNo,
                          placeholder: '章号',
                          onChange: e => setImportChapterNo(e.target.value)
                        })
                  })(),
                  jsx('button', {
                    type: 'button',
                    className: 'hw-comic-btn-accent',
                    disabled: busy,
                    onClick: () => void importNovelChapter(),
                    children: '导入'
                  })
                ]
              }),
              jsxs('button', {
                type: 'button',
                className: 'hw-comic-btn-ghost',
                style: { width: '100%' },
                onClick: () => host?.navigate?.('/hakowire'),
                children: [hakowireIcon('book', 13), '去小说台查看正文']
              })
            ]
          }) : null,
          draft?.panels?.length ? jsxs('div', {
            className: 'hw-comic-sec',
            children: [
              jsxs('h4', {
                children: [
                  '分镜切换',
                  jsx('span', { className: 'hw-comic-count', children: `${draft.panels.filter(p => p.status === 'succeeded').length}/${draft.panels.length}` })
                ]
              }),
              jsx('div', {
                className: 'hw-comic-panel-tabs',
                children: draft.panels.map((p, idx) => jsxs('button', {
                  type: 'button',
                  className: 'hw-comic-panel-tab' + (p.id === selectedPanelId ? ' active' : ''),
                  'data-status': p.status,
                  title: `${p.id} · ${COMIC_STATUS_LABELS[p.status] || p.status}`,
                  onClick: () => { setSelectedPanelId(p.id); setSelectedBubbleId('') },
                  children: [
                    jsx('i', { className: 'hw-status-dot', 'data-status': p.status }),
                    jsx('span', { children: `格 ${idx + 1}` })
                  ]
                }, p.id))
              })
            ]
          }) : null,
          selectedPanel ? jsxs('div', {
            className: 'hw-comic-sec',
            children: [
              jsxs('h4', {
                children: [
                  `分镜 · ${selectedPanel.id}`,
                  jsx('span', {
                    className: 'hw-comic-badge',
                    'data-status': selectedPanel.status,
                    children: COMIC_STATUS_LABELS[selectedPanel.status] || selectedPanel.status
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '画面提示词' }),
                  jsx('textarea', {
                    rows: 4,
                    placeholder: '描述无文字、无气泡的纯画面内容（预留气泡留白）',
                    value: selectedPanel.prompt || '',
                    onChange: e => mutatePanel(selectedPanel.id, p => ({ ...p, prompt: e.target.value }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '生图后端' }),
                  jsx('select', {
                    value: selectedPanel.backend || 'mock',
                    onChange: e => {
                      const nextBackend = e.target.value
                      const pr = (providers || []).find(item => item.id === nextBackend)
                      const models = Array.isArray(pr?.models) ? pr.models : []
                      const nextModel = (models.length && !models.includes(selectedPanel.model_id))
                        ? models[0]
                        : (selectedPanel.model_id || models[0] || 'mock-png-v1')
                      writePref('hakowire.comic.lastBackend', nextBackend)
                      writePref('hakowire.comic.lastModel', nextModel)
                      dirtyRef.current = true
                      setDraft(prev => {
                        if (!prev) return prev
                        return {
                          ...prev,
                          default_backend: nextBackend,
                          default_model_id: nextModel,
                          panels: prev.panels.map(p => (
                            p.id === selectedPanel.id || p.status !== 'succeeded'
                              ? { ...p, backend: nextBackend, model_id: nextModel }
                              : p
                          ))
                        }
                      })
                    },
                    children: (providers.length ? providers : [{ id: 'mock', label: 'Mock（零成本）', configured: true }]).map(pr =>
                      jsx('option', {
                        value: pr.id,
                        children: `${pr.label || pr.id}${pr.configured === true ? ' · 就绪' : (pr.configured === false ? ' · 未配置' : '')}`
                      }, pr.id)
                    )
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-grid2',
                children: [
                  jsxs('div', {
                    className: 'hw-comic-field',
                    children: [
                      jsx('label', { children: '模型' }),
                      Array.isArray(activeProvider?.models) && activeProvider.models.length
                        ? jsx('select', {
                            value: selectedPanel.model_id || activeProvider.models[0],
                            onChange: e => {
                              const nextModel = e.target.value
                              const curBackend = selectedPanel.backend || draft?.default_backend || 'mock'
                              writePref('hakowire.comic.lastBackend', curBackend)
                              writePref('hakowire.comic.lastModel', nextModel)
                              dirtyRef.current = true
                              setDraft(prev => {
                                if (!prev) return prev
                                return {
                                  ...prev,
                                  default_backend: curBackend,
                                  default_model_id: nextModel,
                                  panels: prev.panels.map(p => (
                                    p.id === selectedPanel.id || p.status !== 'succeeded'
                                      ? { ...p, model_id: nextModel }
                                      : p
                                  ))
                                }
                              })
                            },
                            children: activeProvider.models.map(m => jsx('option', { value: m, children: m }, m))
                          })
                        : jsx('input', {
                            value: selectedPanel.model_id || '',
                            placeholder: 'model_id',
                            onChange: e => {
                              const nextModel = e.target.value
                              const curBackend = selectedPanel.backend || draft?.default_backend || 'mock'
                              writePref('hakowire.comic.lastBackend', curBackend)
                              writePref('hakowire.comic.lastModel', nextModel)
                              dirtyRef.current = true
                              setDraft(prev => {
                                if (!prev) return prev
                                return {
                                  ...prev,
                                  default_backend: curBackend,
                                  default_model_id: nextModel,
                                  panels: prev.panels.map(p => (
                                    p.id === selectedPanel.id || p.status !== 'succeeded'
                                      ? { ...p, model_id: nextModel }
                                      : p
                                  ))
                                }
                              })
                            }
                          })
                    ]
                  }),
                  jsxs('div', {
                    className: 'hw-comic-field',
                    children: [
                      jsx('label', { children: '种子' }),
                      jsx('input', {
                        type: 'number',
                        value: selectedPanel.seed ?? '',
                        placeholder: '随机',
                        onChange: e => mutatePanel(selectedPanel.id, p => ({ ...p, seed: e.target.value === '' ? null : Number(e.target.value) }))
                      })
                    ]
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-row',
                children: [
                  jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-btn-primary',
                    style: { flex: 1 },
                    disabled: busy,
                    onClick: () => void generatePanel(selectedPanel.id),
                    children: [hakowireIcon('sparkles', 13), selectedPanel.asset_id ? '重绘此格' : '生成此格']
                  }),
                  jsxs('button', {
                    type: 'button',
                    style: { flex: 1 },
                    onClick: () => {
                      const slots = [
                        { x: 0.04, y: 0.04, tail_x: 0.28, tail_y: 0.32 },
                        { x: 0.60, y: 0.05, tail_x: 0.66, tail_y: 0.33 },
                        { x: 0.04, y: 0.72, tail_x: 0.28, tail_y: 0.56 },
                        { x: 0.60, y: 0.72, tail_x: 0.66, tail_y: 0.56 }
                      ]
                      const slot = slots[(selectedPanel.bubbles || []).length % slots.length]
                      const rect = geomRef.current?.rects?.find(r => r.panel?.id === selectedPanel.id)
                      const nb = fitBubbleToText({
                        kind: 'speech',
                        direction: draft?.layout === 'strip-1xn' ? 'vertical' : 'horizontal',
                        text: '台词文本',
                        font_size: 22,
                        ...slot
                      }, rect?.w, rect?.h)
                      mutatePanel(selectedPanel.id, p => ({ ...p, bubbles: [...(p.bubbles || []), nb] }))
                      setSelectedBubbleId(nb.id)
                    },
                    children: [hakowireIcon('bubble', 13), '添加气泡']
                  })
                ]
              })
            ]
          }) : null,
          selectedPanel && (selectedPanel.bubbles || []).length === 0 ? jsxs('div', {
            className: 'hw-comic-tip-card',
            children: [
              hakowireIcon('bubble', 15),
              jsx('span', { children: '本分镜尚无气泡。点击「添加气泡」后，可在画布上直接拖拽排版。' })
            ]
          }) : null,
          selectedPanel && (selectedPanel.bubbles || []).length > 0 ? jsxs('div', {
            className: 'hw-comic-sec',
            children: [
              jsxs('h4', {
                children: [
                  '本格气泡',
                  jsx('span', { className: 'hw-comic-count', children: selectedPanel.bubbles.length })
                ]
              }),
              jsx('div', {
                className: 'hw-comic-bubble-list',
                children: selectedPanel.bubbles.map(b => {
                  const kindLabel = COMIC_BUBBLE_KINDS.find(k => k.id === b.kind)?.label || b.kind
                  const preview = (b.text || '（空台词）').replace(/\s+/g, ' ').slice(0, 14)
                  return jsxs('button', {
                    type: 'button',
                    className: 'hw-comic-bubble-pill' + (b.id === selectedBubbleId ? ' active' : ''),
                    onClick: () => setSelectedBubbleId(b.id),
                    children: [
                      jsx('em', { children: kindLabel }),
                      jsx('span', { children: preview })
                    ]
                  }, b.id)
                })
              })
            ]
          }) : null,
          selectedBubble ? jsxs('div', {
            className: 'hw-comic-sec',
            children: [
              jsxs('h4', {
                children: [
                  '选中气泡',
                  jsx('small', { className: 'hw-comic-sub', children: '可拖气泡与尾尖' })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsx('label', { children: '台词文本' }),
                  jsx('textarea', {
                    rows: 3,
                    value: selectedBubble.text,
                    onChange: e => mutatePanel(selectedPanel.id, p => ({
                      ...p,
                      bubbles: p.bubbles.map(b => b.id === selectedBubble.id ? { ...b, text: e.target.value } : b)
                    }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-grid-eq',
                children: [
                  jsxs('div', {
                    className: 'hw-comic-field',
                    children: [
                      jsx('label', { children: '样式' }),
                      jsxs('select', {
                        value: selectedBubble.kind,
                        onChange: e => mutatePanel(selectedPanel.id, p => ({
                          ...p,
                          bubbles: p.bubbles.map(b => b.id === selectedBubble.id ? clampRelativeBubble({ ...b, kind: e.target.value }) : b)
                        })),
                        children: COMIC_BUBBLE_KINDS.map(k => jsx('option', { value: k.id, children: k.label }, k.id))
                      })
                    ]
                  }),
                  jsxs('div', {
                    className: 'hw-comic-field',
                    children: [
                      jsx('label', { children: '排布方向' }),
                      jsxs('select', {
                        value: selectedBubble.direction,
                        onChange: e => mutatePanel(selectedPanel.id, p => ({
                          ...p,
                          bubbles: p.bubbles.map(b => b.id === selectedBubble.id ? { ...b, direction: e.target.value } : b)
                        })),
                        children: [
                          jsx('option', { value: 'horizontal', children: '横排居中' }),
                          jsx('option', { value: 'vertical', children: '竖排从右向左' })
                        ]
                      })
                    ]
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-field',
                children: [
                  jsxs('div', {
                    className: 'hw-comic-row-between',
                    children: [
                      jsx('label', { children: '字号' }),
                      jsx('span', { className: 'hw-comic-num', children: selectedBubble.font_size + ' px' })
                    ]
                  }),
                  jsx('input', {
                    className: 'hw-comic-range',
                    type: 'range', min: 14, max: 56, value: selectedBubble.font_size,
                    onChange: e => mutatePanel(selectedPanel.id, p => ({
                      ...p,
                      bubbles: p.bubbles.map(b => b.id === selectedBubble.id ? { ...b, font_size: Number(e.target.value) } : b)
                    }))
                  })
                ]
              }),
              jsxs('div', {
                className: 'hw-comic-row',
                children: [
                  jsx('button', {
                    type: 'button',
                    style: { flex: 1 },
                    onClick: () => {
                      const rect = geomRef.current?.rects?.find(r => r.panel?.id === selectedPanel.id)
                      mutatePanel(selectedPanel.id, p => ({
                        ...p,
                        bubbles: p.bubbles.map(b => b.id === selectedBubble.id ? fitBubbleToText(b, rect?.w, rect?.h) : b)
                      }))
                    },
                    children: '自适应大小'
                  }),
                  jsx('button', {
                    type: 'button',
                    className: 'hw-comic-btn-danger',
                    style: { flex: 1 },
                    onClick: () => {
                      mutatePanel(selectedPanel.id, p => ({ ...p, bubbles: p.bubbles.filter(b => b.id !== selectedBubble.id) }))
                      setSelectedBubbleId('')
                    },
                    children: '删除气泡'
                  })
                ]
              })
            ]
          }) : null
        ]
      })
    ]
  })
}
