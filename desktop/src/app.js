function ensureStyle() {
  if (typeof document === 'undefined') return
  if (document.getElementById(STYLE_ID)) return
  const el = document.createElement('style')
  el.id = STYLE_ID
  el.textContent = CSS
  document.head.appendChild(el)
}

function removeStyle() {
  if (typeof document === 'undefined') return
  const el = document.getElementById(STYLE_ID)
  if (el && typeof el.remove === 'function') el.remove()
}

function emitExtensionEvent(name, detail) {
  try {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
      const ev = typeof CustomEvent === 'function'
        ? new CustomEvent(name, { detail })
        : { type: name, detail }
      window.dispatchEvent(ev)
    }
  } catch { /* non-browser test environment */ }
}

function ComicEmbeddedStudio({
  activeBook = '',
  books = [],
  onContextChange,
  showSide = true,
  showInspector = true,
  refreshTick = 0
} = {}) {
  const [novelCatalog, setNovelCatalog] = useState([])

  useEffect(() => {
    ensureStyle()
    let alive = true
    ;(async () => {
      try {
        const res = await api('/comic/novel-books')
        if (alive && Array.isArray(res?.books)) setNovelCatalog(res.books)
      } catch { /* sibling novel workspace is optional */ }
    })()
    return () => { alive = false }
  }, [])

  const mergedBooks = useMemo(() => {
    const seen = new Set()
    const out = []
    for (const item of [...(Array.isArray(books) ? books : []), ...novelCatalog.map(b => b?.name)]) {
      const name = String(item || '').trim()
      if (!name || seen.has(name)) continue
      seen.add(name)
      out.push(name)
    }
    return out
  }, [books, novelCatalog])

  return jsx(ComicStudio, {
    activeBook,
    books: mergedBooks,
    novelCatalog,
    onContextChange,
    showSide,
    showInspector,
    refreshTick
  })
}

export default {
  id: PANE_ID,
  name: 'Hakowire Comic',
  register(ctx) {
    ensureStyle()
    setPluginRest(ctx?.rest)

    const ext = {
      id: PANE_ID,
      version: '1.0.0',
      ComicStudio: ComicEmbeddedStudio,
      ensureStyle
    }
    globalThis.__HAKOWIRE_COMIC_EXTENSION__ = ext
    emitExtensionEvent('hakowire:comic-extension-change', { mounted: true })

    ctx?.onDispose?.(() => {
      if (globalThis.__HAKOWIRE_COMIC_EXTENSION__?.id === PANE_ID) {
        delete globalThis.__HAKOWIRE_COMIC_EXTENSION__
      }
      removeStyle()
      emitExtensionEvent('hakowire:comic-extension-change', { mounted: false })
    })

    ctx.registerMany([
      {
        area: PALETTE_AREA,
        id: 'open',
        data: {
          id: 'hakowire-comic.open',
          keywords: ['hakowire', 'comic', '漫画', '分镜', 'storyboard', '4koma'],
          label: '打开 Hakowire 漫画视图',
          run: () => {
            globalThis.__HAKOWIRE_PENDING_VIEW__ = 'comic'
            emitExtensionEvent('hakowire:open-comic', {})
            host.navigate('/hakowire')
          }
        }
      }
    ])
  }
}
