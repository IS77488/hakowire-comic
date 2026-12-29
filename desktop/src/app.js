function ensureStyle() {
  if (typeof document === 'undefined') return
  if (document.getElementById(STYLE_ID)) return
  const el = document.createElement('style')
  el.id = STYLE_ID
  el.textContent = CSS
  document.head.appendChild(el)
}

function ComicWorkbench() {
  const [showSide, setShowSide] = useState(true)
  const [showInspector, setShowInspector] = useState(true)
  const [comicCtx, setComicCtx] = useState(null)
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

  return jsxs('div', {
    className: 'ink-host',
    'data-view': 'comic',
    children: [
      jsxs('header', {
        className: 'ink-brandbar',
        children: [
          jsx('span', { className: 'ink-logo', children: hakowireIcon('comic', 16) }),
          jsxs('span', {
            className: 'ink-brandname',
            children: [
              jsx('b', { children: 'Hakowire Comic' }),
              jsx('i', { children: '漫画分镜工作台' })
            ]
          }),
          comicCtx?.title
            ? jsx('span', {
                className: 'ink-brandstatus',
                children: `${comicCtx.title} · ${comicCtx.layout === 'grid-2x2' ? '四格' : '条漫'}`
              })
            : null,
          jsx('span', { className: 'ink-brandspacer' }),
          comicCtx?.linked_book
            ? jsxs('button', {
                type: 'button',
                className: 'ink-pane-toggle',
                title: `跳回小说写作台《${comicCtx.linked_book}》`,
                onClick: () => host?.navigate?.('/hakowire'),
                children: [hakowireIcon('book', 14), '打开小说台']
              })
            : null,
          jsxs('button', {
            type: 'button',
            className: 'ink-pane-toggle',
            'aria-pressed': showSide,
            onClick: () => setShowSide(v => !v),
            children: [hakowireIcon('files', 14), '项目']
          }),
          jsxs('button', {
            type: 'button',
            className: 'ink-pane-toggle',
            'aria-pressed': showInspector,
            onClick: () => setShowInspector(v => !v),
            children: [hakowireIcon('sliders', 14), '属性']
          })
        ]
      }),
      jsx(ComicStudio, {
        activeBook: '',
        books: novelCatalog.map(b => b.name),
        novelCatalog,
        onContextChange: setComicCtx,
        showSide,
        showInspector
      })
    ]
  })
}

export default {
  id: PANE_ID,
  name: 'Hakowire Comic',
  register(ctx) {
    ensureStyle()
    setPluginRest(ctx?.rest)
    ctx.registerMany([
      { area: ROUTES_AREA, id: 'page', data: { path: ROUTE }, title: '漫画台', render: () => jsx(ComicWorkbench, {}) },
      { area: SIDEBAR_NAV_AREA, id: 'nav', data: { codicon: 'layout-grid', label: '漫画台', path: ROUTE } },
      {
        area: PALETTE_AREA,
        id: 'open',
        data: {
          id: 'hakowire-comic.open',
          keywords: ['hakowire', 'comic', '漫画', '分镜', 'storyboard', '4koma'],
          label: '打开 Hakowire 漫画台',
          run: () => host.navigate(ROUTE)
        }
      }
    ])
  }
}
