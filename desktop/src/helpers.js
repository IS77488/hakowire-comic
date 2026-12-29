function hakowireIcon(name, size = 15) {
  const paths = {
    pen: 'M12 19l7-7 3-10-10 3-7 7 7 7z M2 22l9-9 M13 11a2 2 0 1 1 0-4 2 2 0 0 1 0 4Z M4 15l5 5',
    book: 'M12 6c-3-2-7-2-10-1v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1v14',
    files: 'M3 4h18v16H3z M9 4v16 M5.5 8h1 M5.5 12h1',
    chat: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-1-2V6a2 2 0 0 1 2-2Z M7 9h10 M7 13h6',
    add: 'M5 12h14 M12 5v14',
    refresh: 'M20 5v6h-6 M20 11a8 8 0 1 0-2 7',
    trash: 'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
    folder: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z',
    upload: 'M12 16V4 M7 9l5-5 5 5 M4 19h16',
    paperclip: 'M21 11.5l-8.5 8.5a5 5 0 0 1-7-7l9.2-9.2a3.3 3.3 0 0 1 4.6 4.6L10 17.7a1.6 1.6 0 0 1-2.3-2.3L16 7.1',
    comic: 'M3 3h8v8H3z M13 3h8v8h-8z M3 13h8v8H3z M13 13h8v8h-8z',
    strip: 'M4 4h16v4H4z M4 10h16v4H4z M4 16h16v4H4z',
    sparkles: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z',
    save: 'M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2Z M17 21v-8H7v8 M7 3v5h8',
    play: 'M6 4l14 8-14 8V4Z',
    pause: 'M7 5h3v14H7z M14 5h3v14h-3z',
    download: 'M12 4v12 M7 11l5 5 5-5 M4 20h16',
    bubble: 'M5 5h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-6l-5 4v-4H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Z',
    send: 'M22 2L11 13 M22 2l-7 20-4-9-9-4 20-7Z',
    link: 'M10 13a5 5 0 0 0 7.07 0l2.12-2.12a5 5 0 0 0-7.07-7.07L10.9 5.03 M14 11a5 5 0 0 0-7.07 0L4.81 13.1a5 5 0 0 0 7.07 7.07l1.2-1.2',
    sliders: 'M4 6h16 M4 12h16 M4 18h16 M9 4v4 M15 10v4 M11 16v4'
  }
  return jsx('svg', {
    width: size, height: size, viewBox: '0 0 24 24', fill: 'none',
    stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round',
    'aria-hidden': true, children: jsx('path', { d: paths[name] })
  })
}
