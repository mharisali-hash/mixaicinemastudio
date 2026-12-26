import { API_BASE, request } from './api'
import type { Job, QuickStage } from './types'

// contract-v45-comics.md

export type LineKind = 'speech' | 'thought' | 'shout' | 'caption' | 'sfx'
export type ComicStatus = 'running' | 'failed' | 'done' | 'idle'
export type ComicStyle = 'hero' | 'manga' | 'clear' | 'kids' | 'water' | 'noir' | 'retro' | 'cartoon'
/** x, y, w, h in shares of what it sits in (a panel on its page, a balloon in its panel). */
export type Box = [number, number, number, number]

export interface ComicLine {
  id: string
  kind: LineKind
  who: string | null
  name: string
  text: string
  // the balloon's middle when somebody moved it; null leaves it to the letterer
  x: number | null
  y: number | null
  box?: Box | null
}

export interface ComicPicture {
  id: string
  status: string
  url: string | null
  thumb_url: string | null
}

export interface ComicPanel {
  id: string
  box: Box
  scene: string
  cast: string[]
  error: string | null
  picture: ComicPicture | null
  lines: ComicLine[]
}

export interface ComicPage {
  id: string
  n: number
  kind: 'cover' | 'page'
  layout: string
  layouts: string[]
  media_id: string | null
  drawn: boolean
  image_url: string | null
  panels: ComicPanel[]
}

export interface Comic {
  id: string
  title: string
  language: string
  rtl: boolean
  status: ComicStatus
  stage: string
  settings: { idea: string; script: string; author: string; pages: number; style: ComicStyle; size: string; cover: boolean }
  aspect: number
  stages: (Omit<QuickStage, 'key'> & { key: string })[]
  cast: { id: string; name: string; look: string; picture: ComicPicture | null }[]
  pages: ComicPage[]
  // some page has little speech, and more can be written over its art
  quiet: boolean
  files: { read: boolean; booklet: boolean; zip: boolean }
  job: Job | null
  updated_at: string
}

export interface ComicSummary {
  id: string
  title: string
  language: string
  status: ComicStatus
  pages: number
  style: ComicStyle
  cover_url: string | null
  updated_at: string
}

export interface ComicOptions {
  styles: { id: ComicStyle; label: string }[]
  sizes: { id: string; label: string; mm: [number, number] }[]
  languages: { id: string; label: string; rtl: boolean }[]
  pages: { pages: number; minutes: number }[]
  max_characters: number
}

export interface ComicCreate {
  idea: string
  script: string
  title: string
  author: string
  pages: number
  language: string
  style: ComicStyle
  size: string
  cover: boolean
  character_ids: string[]
}

export type LineEdit = Pick<ComicLine, 'kind' | 'who' | 'text' | 'x' | 'y'> & { id?: string }

const base = (id: string) => `/comics/${id}`

export const comicsApi = {
  options: () => request<ComicOptions>('GET', '/comics/options'),
  list: () => request<ComicSummary[]>('GET', '/comics'),
  get: (id: string) => request<Comic>('GET', base(id)),
  create: (body: ComicCreate) => request<Comic>('POST', '/comics', body),
  remove: (id: string) => request<void>('DELETE', base(id)),
  continue: (id: string) => request<Job>('POST', `${base(id)}/continue`, {}),
  patch: (id: string, body: { title?: string; author?: string }) => request<Comic>('PATCH', base(id), body),
  layout: (id: string, page: string, layout: string) => request<Comic>('PATCH', `${base(id)}/pages/${page}`, { layout }),
  lines: (id: string, panel: string, lines: LineEdit[]) => request<Comic>('PATCH', `${base(id)}/panels/${panel}`, { lines }),
  redraw: (id: string, panel: string, body: { scene?: string; change?: string }) =>
    request<Comic>('POST', `${base(id)}/panels/${panel}/redraw`, body),
  speech: (id: string) => request<Comic>('POST', `${base(id)}/dialogue`, {}),
  fileUrl: (id: string, which: 'read' | 'booklet' | 'zip') => `${API_BASE}${base(id)}/file/${which}`,
}

export const MAX_LINES = 5
export const LINE_MAX = 180

export const LINE_KINDS: { value: LineKind; label: string }[] = [
  { value: 'speech', label: 'Speech' },
  { value: 'thought', label: 'Thought' },
  { value: 'shout', label: 'Shout' },
  { value: 'caption', label: 'Caption' },
  { value: 'sfx', label: 'Sound' },
]

export const pageName = (p: Pick<ComicPage, 'kind' | 'n'>) => (p.kind === 'cover' ? 'Cover' : `Page ${p.n}`)

export const hasSpeaker = (kind: LineKind) => kind !== 'caption' && kind !== 'sfx'

/** What a reader who can't see the page needs: each panel's picture and its words, in order. */
export function pageScript(c: Comic, p: ComicPage): string {
  if (p.kind === 'cover') return `Cover of ${c.title}. ${p.panels[0]?.scene ?? ''}`.trim()
  return p.panels
    .map((q, i) => {
      const words = q.lines.map((l) => (l.name && hasSpeaker(l.kind) ? `${l.name}: ${l.text}` : l.text)).join(' ')
      return `Panel ${i + 1}. ${q.scene} ${words}`.trim()
    })
    .join(' ')
}

const clamp = (v: number, half: number) => Math.min(Math.max(v, Math.min(half, 0.5)), Math.max(1 - half, 0.5))

/** The middle of a balloon after moving it by a share of the panel, kept inside the frame. */
export function moved(line: ComicLine, dx: number, dy: number): { x: number; y: number } {
  const [bx, by, bw, bh] = line.box ?? [0.35, 0.05, 0.3, 0.15]
  const x = (line.x ?? bx + bw / 2) + dx
  const y = (line.y ?? by + bh / 2) + dy
  return { x: Number(clamp(x, bw / 2).toFixed(4)), y: Number(clamp(y, bh / 2).toFixed(4)) }
}

/** Where to show a balloon's outline: where it was printed, or where it has been moved to since. */
export function balloonBox(line: ComicLine): Box | null {
  if (!line.box) return null
  const [bx, by, bw, bh] = line.box
  if (line.x === null || line.y === null) return [bx, by, bw, bh]
  return [line.x - bw / 2, line.y - bh / 2, bw, bh]
}

export const edits = (lines: ComicLine[]): LineEdit[] =>
  lines.map(({ id, kind, who, text, x, y }) => ({ ...(id.startsWith('new-') ? {} : { id }), kind, who: hasSpeaker(kind) ? who : null, text: text.trim(), x, y }))

export const sameLines = (a: ComicLine[], b: ComicLine[]) => JSON.stringify(edits(a)) === JSON.stringify(edits(b))
