import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { balloonBox, edits, moved, pageScript, type Comic, type ComicLine } from '@/lib/comics'
import { T, job, mockApi, renderAt } from '@/test/media-fixtures'
import { ComicPage } from './ComicPage'
import { ComicsPage } from './ComicsPage'

const routes = [
  { path: '/image/comics', element: <ComicsPage /> },
  { path: '/image/comics/:id', element: <ComicPage /> },
]

const OPTIONS = {
  styles: [
    { id: 'hero', label: 'Superhero' },
    { id: 'manga', label: 'Manga' },
  ],
  sizes: [{ id: 'a5', label: 'A5', mm: [148, 210] }],
  languages: [
    { id: 'en', label: 'English', rtl: false },
    { id: 'ur', label: 'Urdu', rtl: true },
  ],
  pages: [
    { pages: 1, minutes: 5 },
    { pages: 4, minutes: 9 },
    { pages: 8, minutes: 16 },
  ],
  max_characters: 4,
}

const line = (id: string, text: string, extra: Partial<ComicLine> = {}): ComicLine => ({ id, kind: 'speech', who: 'z', name: 'Zed', text, x: null, y: null, box: [0.1, 0.05, 0.4, 0.2], ...extra })
const picture = (id: string) => ({ id, status: 'ready', url: `/m/${id}`, thumb_url: null })

function comic(extra: Partial<Comic> = {}): Comic {
  const keys = ['story', 'cast', 'panels', 'pages']
  return {
    id: 'c1',
    title: 'The Tea Robot',
    language: 'en',
    rtl: false,
    status: 'done',
    stage: 'done',
    settings: { idea: 'tea', script: '', author: '', pages: 2, style: 'hero', size: 'a5', cover: true },
    aspect: 0.7048,
    stages: keys.map((key) => ({ key, label: key, status: 'done' as const, detail: null })),
    cast: [{ id: 'z', name: 'Zed', look: 'a copper robot', picture: null }],
    pages: [
      { id: 'pc', n: 0, kind: 'cover', layout: 'cover', layouts: [], media_id: 'm0', drawn: true, image_url: '/m/cover', panels: [{ id: 'qc', box: [0, 0, 1, 1], scene: 'Zed lifts a teapot', cast: ['Zed'], error: null, picture: picture('gc'), lines: [] }] },
      {
        id: 'p1', n: 1, kind: 'page', layout: '2a', layouts: ['2a', '2b'], media_id: 'm1', drawn: true, image_url: '/m/p1',
        panels: [
          { id: 'q1', box: [0.05, 0.05, 0.9, 0.43], scene: 'Zed waits', cast: ['Zed'], error: null, picture: picture('g1'), lines: [line('l1', 'Anyone there?')] },
          { id: 'q2', box: [0.05, 0.52, 0.9, 0.43], scene: 'Steam', cast: [], error: null, picture: picture('g2'), lines: [] },
        ],
      },
    ],
    quiet: false,
    files: { read: true, booklet: false, zip: true },
    job: null,
    updated_at: T,
    ...extra,
  }
}

const serve = (c: Comic, more: (method: string, path: string, body: unknown) => unknown = () => undefined) =>
  mockApi((method, path, _q, body) => more(method, path, body) ?? (path === '/comics/options' ? OPTIONS : path === `/comics/${c.id}` ? c : []))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('balloon positions', () => {
  it('moves from where the balloon was printed and stays inside the panel', () => {
    expect(moved(line('a', 'x'), 0.1, 0.1)).toEqual({ x: 0.4, y: 0.25 })
    expect(moved(line('a', 'x'), 5, -5)).toEqual({ x: 0.8, y: 0.1 })
    expect(balloonBox(line('a', 'x', { x: 0.5, y: 0.5 }))).toEqual([0.3, 0.4, 0.4, 0.2])
  })
  it('sends no id for a new line and no speaker for a caption', () => {
    expect(edits([line('new-1', ' Hi '), line('l2', 'Later', { kind: 'caption' })])).toEqual([
      { kind: 'speech', who: 'z', text: 'Hi', x: null, y: null },
      { id: 'l2', kind: 'caption', who: null, text: 'Later', x: null, y: null },
    ])
  })
  it('reads a page out in order', () => {
    expect(pageScript(comic(), comic().pages[1])).toBe('Panel 1. Zed waits Zed: Anyone there? Panel 2. Steam')
  })
})

describe('new comic', () => {
  it('needs only an idea, says how long it takes and opens the comic', async () => {
    const calls = serve(comic(), (method, path) => (method === 'POST' && path === '/comics' ? comic({ status: 'running', pages: [], job: job('j1') }) : undefined))
    renderAt('/image/comics', routes)
    await screen.findByText('No comics yet')
    expect(screen.getByText('Say what happens in it first.')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('What happens in it?'), 'A robot sells tea')
    await userEvent.click(screen.getByRole('radio', { name: '8' }))
    expect(screen.getByText(/About 16 minutes/)).toBeTruthy()
    await userEvent.click(screen.getByRole('radio', { name: 'Manga' }))
    await userEvent.selectOptions(screen.getByLabelText('Language'), 'ur')
    await userEvent.click(screen.getByRole('button', { name: 'Make comic' }))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/image/comics/c1'))
    expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({ idea: 'A robot sells tea', pages: 8, style: 'manga', language: 'ur', character_ids: [] })
  })
})

describe('a finished comic', () => {
  const open = async () => {
    renderAt('/image/comics/c1', routes)
    await userEvent.click(await screen.findByRole('button', { name: /^1/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Panel 1' }))
  }

  it('offers the downloads it has', async () => {
    serve(comic())
    renderAt('/image/comics/c1', routes)
    expect((await screen.findByRole('link', { name: 'PDF to read' })).getAttribute('href')).toBe('/api/comics/c1/file/read')
    expect(screen.queryByRole('link', { name: 'Booklet to print' })).toBeNull()
    expect(screen.getByRole('img', { name: /Cover of The Tea Robot/ })).toBeTruthy()
  })

  it('moves a balloon with the arrow keys and saves it with new words', async () => {
    const calls = serve(comic(), (method) => (method === 'PATCH' ? comic() : undefined))
    await open()
    const balloon = screen.getByRole('button', { name: /Move the balloon/ })
    fireEvent.keyDown(balloon, { key: 'ArrowRight' })
    fireEvent.keyDown(balloon, { key: 'ArrowDown', shiftKey: true })
    const words = screen.getByLabelText('Line 1, words')
    await userEvent.clear(words)
    expect(screen.getByText(/Write something in the empty line/)).toBeTruthy()
    await userEvent.type(words, 'Tea!')
    await userEvent.click(screen.getByRole('button', { name: 'Save words' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const sent = calls.find((c) => c.method === 'PATCH')!
    expect(sent.path).toBe('/comics/c1/panels/q1')
    expect(sent.body).toEqual({ lines: [{ id: 'l1', kind: 'speech', who: 'z', text: 'Tea!', x: 0.32, y: 0.21 }] })
  })

  it('drags a balloon by the share of the panel it moved', async () => {
    serve(comic())
    await open()
    const balloon = screen.getByRole('button', { name: /Move the balloon/ })
    balloon.setPointerCapture = () => {}
    balloon.parentElement!.getBoundingClientRect = () => ({ width: 200, height: 100 }) as DOMRect
    fireEvent.pointerDown(balloon, { clientX: 0, clientY: 0, pointerId: 1 })
    fireEvent.pointerMove(balloon, { clientX: 40, clientY: 30, pointerId: 1 })
    fireEvent.pointerUp(balloon, { pointerId: 1 })
    expect(balloon.style.left).toBe('30%')
    expect(balloon.style.top).toBe('35%')
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(screen.getByRole('button', { name: /Move the balloon/ }).style.left).toBe('10%')
  })

  it('redraws one panel, from a change or a new description', async () => {
    const calls = serve(comic(), (method, path) => (method === 'POST' && path.endsWith('/redraw') ? comic({ status: 'running', job: job('j2') }) : undefined))
    await open()
    await userEvent.type(screen.getByLabelText('Change something in it'), 'make it night')
    await userEvent.click(screen.getByRole('button', { name: 'Change it' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ change: 'make it night' }))
    // locked while it draws
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Panel 1' })).toBeNull())
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeTruthy()
  })

  it('switches the page layout', async () => {
    const calls = serve(comic(), (method) => (method === 'PATCH' ? comic() : undefined))
    renderAt('/image/comics/c1', routes)
    await userEvent.click(await screen.findByRole('button', { name: /^1/ }))
    await userEvent.click(within(screen.getByRole('region', { name: 'Page layout' })).getByRole('button', { name: 'Layout 2' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PATCH')).toMatchObject({ path: '/comics/c1/pages/p1', body: { layout: '2b' } }))
  })
})

describe('a comic with little speech', () => {
  it('offers bubbles, and only then', async () => {
    const calls = serve(comic({ quiet: true }), (method) => (method === 'POST' ? comic({ status: 'running' }) : undefined))
    renderAt('/image/comics/c1', routes)
    await userEvent.click(await screen.findByRole('button', { name: 'Add speech bubbles' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/comics/c1/dialogue')).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Add speech bubbles' })).toBeNull())
  })
})

describe('a comic that stopped', () => {
  it('says why and carries on', async () => {
    const c = comic({ status: 'failed', pages: [], files: { read: false, booklet: false, zip: false } })
    c.stages[0] = { ...c.stages[0], status: 'failed', detail: 'The story writer couldn’t be reached.' }
    const calls = serve(c, (method) => (method === 'POST' ? job('j3') : undefined))
    renderAt('/image/comics/c1', routes)
    expect((await screen.findAllByText(/couldn’t be reached/)).length).toBeGreaterThan(0)
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(calls.some((x) => x.path === '/comics/c1/continue')).toBe(true))
  })
})
