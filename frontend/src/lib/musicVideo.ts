import { API_BASE, request } from './api'
import type { ComicPicture } from './comics'
import type { Job, QuickStage } from './types'

// contract-v46-music-video.md

export type MusicVideoStatus = 'running' | 'failed' | 'done' | 'idle'
export type MvQuality = 'standard' | 'high'
export type MvLength = 'whole' | '30' | '60'
export type Sings = 'auto' | 'him' | 'her' | 'both' | 'none'
export type ShotKind = 'sing' | 'together' | 'story' | 'place'

export interface MvPerformer {
  name: string
  media_id: string | null
  character_id: string | null
  sings: Sings
}

export interface MvPart {
  kind: string
  start: number
  end: number
}

export interface MvShot {
  id: string
  n: number
  start_s: number
  end_s: number
  part: string
  kind: ShotKind
  people: string[]
  names: string[]
  words: string
  scene: string
  action: string
  place: string
  picture: ComicPicture | null
  clip: ComicPicture | null
  error: string | null
  waiting: boolean
}

export interface MusicVideo {
  id: string
  title: string
  language: string
  status: MusicVideoStatus
  stage: string
  settings: { look: string; aspect: string; captions: boolean; quality: MvQuality; length: MvLength; idea: string }
  stages: (Omit<QuickStage, 'key'> & { key: string })[]
  song: { duration_s: number; bpm: number | null; sung: boolean; wave: number[]; parts: MvPart[] } | null
  theme: string
  cast: { id: string; name: string; voice: Sings; look: string; pictures: ComicPicture[] }[]
  shots: MvShot[]
  // how many edits wait for "Update video"
  changes: number
  video: { media_id: string; generation_id: string; url: string | null; thumb_url: string | null; duration_s: number; srt: boolean } | null
  job: Job | null
  updated_at: string
}

export interface MusicVideoSummary {
  id: string
  title: string
  status: MusicVideoStatus
  look: string
  aspect: string
  duration_s: number | null
  cover_url: string | null
  updated_at: string
}

export interface MusicVideoOptions {
  looks: { id: string; label: string }[]
  aspects: string[]
  languages: { id: string; label: string }[]
  min_s: number
  max_s: number
  max_performers: number
  minutes: Record<MvQuality, { seconds: number; minutes: number }[]>
}

export interface MusicVideoCreate {
  song_id: string
  length: MvLength
  lyrics: string
  language: string
  performers: MvPerformer[]
  idea: string
  title: string
  look: string
  aspect: string
  captions: boolean
  quality: MvQuality
  adults: boolean
}

export interface ShotEdit {
  scene?: string
  change?: string
  action?: string
  people?: string[]
  keep_picture?: boolean
}

const base = (id: string) => `/music-videos/${id}`

export const musicVideoApi = {
  options: () => request<MusicVideoOptions>('GET', '/music-videos/options'),
  list: () => request<MusicVideoSummary[]>('GET', '/music-videos'),
  get: (id: string) => request<MusicVideo>('GET', base(id)),
  create: (body: MusicVideoCreate) => request<MusicVideo>('POST', '/music-videos', body),
  remove: (id: string) => request<void>('DELETE', base(id)),
  continue: (id: string) => request<Job>('POST', `${base(id)}/continue`, {}),
  patch: (id: string, body: { title?: string; captions?: boolean }) => request<MusicVideo>('PATCH', base(id), body),
  shot: (id: string, shot: string, body: ShotEdit) => request<MusicVideo>('PATCH', `${base(id)}/shots/${shot}`, body),
  srtUrl: (id: string) => `${API_BASE}${base(id)}/file/srt`,
}

export const musicVideoLink = (songId: string) => `/video/music?song=${encodeURIComponent(songId)}`

export const SINGS: { value: Sings; label: string }[] = [
  { value: 'auto', label: 'Decide for me' },
  { value: 'him', label: 'His lines' },
  { value: 'her', label: 'Her lines' },
  { value: 'both', label: 'All lines' },
  { value: 'none', label: "Doesn't sing" },
]

export const KINDS: Record<ShotKind, string> = { sing: 'Singing', together: 'Together', story: 'Story', place: 'Place' }

const PARTS: Record<string, string> = { hook: 'Chorus', refrain: 'Chorus', mukhda: 'Chorus', antara: 'Verse', break: 'Music', music: 'Music', instrumental: 'Music', solo: 'Music' }
export const partName = (kind: string) => PARTS[kind] ?? kind.charAt(0).toUpperCase() + kind.slice(1)

/** Minutes for a song of this length, read off the server's few known points. */
export function minutesFor(o: MusicVideoOptions | undefined, seconds: number, quality: MvQuality): number | null {
  const pts = o?.minutes[quality]
  if (!pts?.length || !(seconds > 0)) return null
  const after = pts.findIndex((p) => p.seconds >= seconds)
  if (after === 0) return pts[0].minutes
  if (after < 0) return pts[pts.length - 1].minutes
  const [a, b] = [pts[after - 1], pts[after]]
  return Math.round(a.minutes + ((seconds - a.seconds) / (b.seconds - a.seconds)) * (b.minutes - a.minutes))
}

export const usedSeconds = (song: number, length: MvLength) => (length === 'whole' ? song : Math.min(song, Number(length)))

export function lengthText(minutes: number) {
  if (minutes < 60) return `${minutes} minutes`
  const h = Math.floor(minutes / 60)
  const m = Math.round((minutes % 60) / 5) * 5
  return m === 60 ? `${h + 1} hours` : `${h} ${h === 1 ? 'hour' : 'hours'}${m ? ` ${m} minutes` : ''}`
}

/** What stops the form from being sent, in the order it is filled in. */
export function blockedBy(f: MusicVideoCreate, songS: number | null, o: MusicVideoOptions | undefined): string | null {
  if (!f.song_id) return 'Choose a song first.'
  if (songS && o) {
    if (songS < o.min_s) return `The song has to be at least ${o.min_s} seconds long.`
    if (usedSeconds(songS, f.length) > o.max_s) return `A video can be up to ${Math.round(o.max_s / 60)} minutes. Use the best 30 or 60 seconds instead.`
  }
  const names = f.performers.map((p) => p.name.trim().toLowerCase())
  if (names.some((n) => !n)) return 'Give every performer a name.'
  if (new Set(names).size < names.length) return 'Give the two performers different names.'
  if (f.performers.some((p) => p.media_id) && !f.adults) return 'Confirm the photos below the performers.'
  return null
}

export const shotAt = (shots: MvShot[], t: number) => shots.find((s) => t >= s.start_s && t < s.end_s) ?? null

export const shotLabel = (s: MvShot) =>
  [`Shot ${s.n}`, partName(s.part), KINDS[s.kind], s.words || 'music only', s.waiting ? 'waiting for the update' : '', s.error ? 'needs another try' : ''].filter(Boolean).join(', ')
