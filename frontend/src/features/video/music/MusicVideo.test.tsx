import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { blockedBy, lengthText, minutesFor, shotAt, type MusicVideo, type MusicVideoCreate, type MvShot } from '@/lib/musicVideo'
import { T, job, media, mockApi, renderAt } from '@/test/media-fixtures'
import { MusicVideoPage } from './MusicVideoPage'
import { MusicVideosPage } from './MusicVideosPage'

const routes = [
  { path: '/video/music', element: <MusicVideosPage /> },
  { path: '/video/music/:id', element: <MusicVideoPage /> },
]

const OPTIONS = {
  looks: [
    { id: 'cinema', label: 'Cinematic' },
    { id: 'bollywood', label: 'Bollywood colour' },
  ],
  aspects: ['16:9', '9:16'],
  languages: [{ id: 'auto', label: 'Find out by listening' }],
  min_s: 15,
  max_s: 360,
  max_performers: 2,
  minutes: {
    standard: [
      { seconds: 30, minutes: 15 },
      { seconds: 60, minutes: 25 },
      { seconds: 210, minutes: 70 },
    ],
    high: [{ seconds: 30, minutes: 40 }],
  },
}

const pic = (id: string) => ({ id, status: 'ready', url: `/m/${id}`, thumb_url: null })
const shot = (n: number, extra: Partial<MvShot> = {}): MvShot => ({
  id: `s${n}`, n, start_s: (n - 1) * 4, end_s: n * 4, part: 'verse', kind: 'story', people: ['a'], names: ['Aly'], words: '', scene: `Scene ${n}`, action: 'wind', place: 'Station', picture: pic(`p${n}`), clip: pic(`c${n}`), error: null, waiting: false, ...extra,
})

function video(extra: Partial<MusicVideo> = {}): MusicVideo {
  return {
    id: 'v1', title: 'Rain at Platform Two', language: 'en', status: 'done', stage: 'done',
    settings: { look: 'cinema', aspect: '16:9', captions: false, quality: 'standard', length: 'whole', idea: '' },
    stages: ['song', 'story', 'performers', 'pictures', 'shots', 'final'].map((key) => ({ key, label: key, status: 'done' as const, detail: null })),
    song: { duration_s: 12, bpm: 96, sung: true, wave: [0.2, 0.8, 0.5], parts: [{ kind: 'verse', start: 0, end: 4 }, { kind: 'chorus', start: 4, end: 12 }] },
    theme: 'Two people meet and stay.',
    cast: [{ id: 'a', name: 'Aly', voice: 'him', look: 'tall', pictures: [pic('f1')] }],
    shots: [shot(1), shot(2, { kind: 'sing', part: 'chorus', words: 'Stay with me' }), shot(3)],
    changes: 0,
    video: { media_id: 'm1', generation_id: 'g1', url: '/m/final', thumb_url: null, duration_s: 12, srt: true },
    job: null,
    updated_at: T,
    ...extra,
  }
}

const serve = (v: MusicVideo, more: (method: string, path: string, body: unknown) => unknown = () => undefined) =>
  mockApi((method, path, _q, body) => more(method, path, body) ?? (path === '/music-videos/options' ? OPTIONS : path === '/music-videos/v1' ? v : path === '/media/song1' ? media('song1', { kind: 'audio', title: 'My song', duration_s: 210 }) : []))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('the sums', () => {
  it('reads the time between the known points', () => {
    expect(minutesFor(OPTIONS, 30, 'standard')).toBe(15)
    expect(minutesFor(OPTIONS, 45, 'standard')).toBe(20)
    expect(minutesFor(OPTIONS, 999, 'standard')).toBe(70)
    expect(lengthText(70)).toBe('1 hour 10 minutes')
    expect(lengthText(119)).toBe('2 hours')
  })

  it('says what is missing', () => {
    const f = { song_id: 's', length: 'whole', performers: [], adults: false } as unknown as MusicVideoCreate
    const who = (name: string, media_id: string | null = null) => ({ name, media_id, character_id: null, sings: 'auto' as const })
    expect(blockedBy({ ...f, song_id: '' }, null, OPTIONS)).toMatch(/song first/)
    expect(blockedBy(f, 500, OPTIONS)).toMatch(/up to 6 minutes/)
    expect(blockedBy({ ...f, length: '30' }, 500, OPTIONS)).toBeNull()
    expect(blockedBy({ ...f, performers: [who('A'), who('a ')] }, 60, OPTIONS)).toMatch(/different names/)
    expect(blockedBy({ ...f, performers: [who('A', 'p')] }, 60, OPTIONS)).toMatch(/Confirm the photos/)
  })

  it('finds the shot at a moment', () => {
    expect(shotAt(video().shots, 4)?.id).toBe('s2')
    expect(shotAt(video().shots, 12)).toBeNull()
  })
})

describe('starting one', () => {
  it('needs only a song, and a link can bring it', async () => {
    const calls = serve(video(), (m, p) => (m === 'POST' && p === '/music-videos' ? video({ status: 'running' }) : undefined))
    renderAt('/video/music?song=song1', routes)
    expect(await screen.findByText('My song')).toBeInTheDocument()
    expect(await screen.findByText(/About 1 hour 10 minutes/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Best 30 seconds' }))
    expect(screen.getByText(/About 15 minutes/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Make music video' }))
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/video/music/v1'))
    expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({ song_id: 'song1', length: '30', performers: [], look: 'cinema', adults: false })
  })

  it('does not send without a song', async () => {
    const calls = serve(video())
    renderAt('/video/music', routes)
    expect(await screen.findByText('Choose a song first.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Make music video' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })
})

describe('the finished video', () => {
  it('names each shot by its words and remakes one', async () => {
    const calls = serve(video(), (m) => (m === 'PATCH' ? video({ status: 'idle', changes: 1, shots: [shot(1), shot(2, { waiting: true }), shot(3)] }) : undefined))
    renderAt('/video/music/v1', routes)
    await userEvent.click(await screen.findByRole('button', { name: 'Shot 2, Chorus, Singing, Stay with me' }))
    const side = screen.getByRole('complementary', { name: 'Change the video' })
    await userEvent.type(within(side).getByLabelText('Change something in it'), 'Make it night')
    await userEvent.click(within(side).getByRole('button', { name: 'Change it' }))
    expect(await screen.findByRole('button', { name: 'Update video' })).toBeInTheDocument()
    const sent = calls.find((c) => c.method === 'PATCH')
    expect(sent?.path).toBe('/music-videos/v1/shots/s2')
    expect(sent?.body).toEqual({ change: 'Make it night' })
  })

  it('shows progress and can be cancelled', async () => {
    const calls = serve(video({ status: 'running', video: null, job: job('j1', { status: 'running', message: 'Filming shot 2 of 3' }) }), (m, p) => (p === '/jobs/j1/cancel' && m === 'POST' ? job('j1', { status: 'cancelled' }) : undefined))
    renderAt('/video/music/v1', routes)
    expect(await screen.findByText('Filming shot 2 of 3')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Download' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Shot 1, Verse, Story, music only' }))
    expect(screen.getByText(/once the video has finished/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(calls.some((c) => c.path === '/jobs/j1/cancel')).toBe(true))
  })

  it('offers another try when a shot is a still picture', async () => {
    serve(video({ shots: [shot(1, { error: 'This shot could not be made.' }), shot(2)] }))
    renderAt('/video/music/v1', routes)
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Shot 1.*needs another try/ })).toBeInTheDocument()
  })
})
