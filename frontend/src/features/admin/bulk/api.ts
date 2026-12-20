import { request } from '@/lib/api'
import { PHOTO_EXTS, uploadErrorText, xhrUpload } from '@/lib/upload'

export type BulkAction = 'cutout' | 'edit' | 'remove'
export type BatchStatus = 'uploading' | 'running' | 'paused' | 'done' | 'cancelled'
// review: the picture check set it aside for a person to keep or make again
export type ItemStatus = 'uploaded' | 'queued' | 'running' | 'done' | 'review' | 'failed' | 'cancelled'

export interface BulkOptions {
  instruction?: string
  magic_prompt?: 'off' | 'auto' | 'on'
  // edit: things to keep out (only models that read a negative prompt use it), and the edit model
  negative?: string
  model?: string
  aspect?: string
  feather?: number
  // remove: what should go in every picture
  words?: string
  keywords?: string
  // edit and remove: one yes/no question the vision model asks of every finished picture; null switches it off
  // fix: an edit of the picture that failed (empty with the people check: it names who to remove)
  check?: { question: string; fail_on: 'yes' | 'no'; fix?: string } | null
  // edit: look at each picture first and write its own instruction (who to keep, background, new outfit)
  people?: PeopleRule | null
}

export interface PeopleRule {
  on: boolean
  keep: 'woman' | 'man' | 'largest'
  which: 'front' | 'left' | 'right'
  background: 'white' | 'grey' | 'keep'
  background_text?: string
  outfit?: string
  extra?: string
}

export interface BulkBatch {
  id: string
  name: string
  action: BulkAction
  options: BulkOptions
  status: BatchStatus
  // why the batch paused itself (ComfyUI stopped answering); null otherwise
  note?: string | null
  counts: Record<ItemStatus | 'total', number>
  run_job_id: string | null
  // seconds left at the pace of the last twenty pictures; null until there is a pace to go by
  eta_s: number | null
  created_at: string
  updated_at: string
}

export interface BulkItem {
  id: string
  seq: number
  filename: string
  status: ItemStatus
  error: string | null
  instruction: string | null
  keywords: string | null
  prompt_used: string | null
  sample: boolean
  source_url: string | null
  result_url: string | null
}

export interface BulkExport {
  job_id: string
  status: string
  progress: number
  message: string
  error: string | null
  created_at: string
  options: { originals?: boolean; captions?: boolean; split?: boolean }
  parts: { n: number; count: number; bytes: number; url: string }[]
}

export interface PromptsResult {
  rows: number
  matched: number
  unmatched: string[]
  unmatched_count: number
}

export const ACTION_LABEL: Record<BulkAction, string> = { cutout: 'Remove background', edit: 'Edit with an instruction', remove: 'Remove by words' }
export const STATUS: Record<BatchStatus, { label: string; tone: 'neutral' | 'accent' | 'success' | 'warning' | 'danger' }> = {
  uploading: { label: 'Not started', tone: 'neutral' },
  running: { label: 'Running', tone: 'accent' },
  paused: { label: 'Paused', tone: 'warning' },
  done: { label: 'Finished', tone: 'success' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
}
export const bulkKey = ['admin', 'bulk'] as const

const base = '/admin/bulk'

export const bulkApi = {
  list: () => request<BulkBatch[]>('GET', base),
  create: (body: { name: string; action: BulkAction; options: BulkOptions }) => request<BulkBatch>('POST', base, body),
  get: (id: string) => request<BulkBatch>('GET', `${base}/${id}`),
  patch: (id: string, body: { name?: string; options?: BulkOptions }) => request<BulkBatch>('PATCH', `${base}/${id}`, body),
  remove: (id: string) => request<void>('DELETE', `${base}/${id}`),
  check: (id: string, files: { name: string; size: number }[]) => request<{ have: string[] }>('POST', `${base}/${id}/check`, { files }),
  preview: (id: string) => request<{ items: string[] }>('POST', `${base}/${id}/preview`, {}),
  run: (id: string) => request<BulkBatch>('POST', `${base}/${id}/run`, {}),
  pause: (id: string) => request<BulkBatch>('POST', `${base}/${id}/pause`, {}),
  cancel: (id: string) => request<BulkBatch>('POST', `${base}/${id}/cancel`, {}),
  retryFailed: (id: string) => request<BulkBatch>('POST', `${base}/${id}/retry-failed`, {}),
  review: (id: string, itemId: string, verdict: 'keep' | 'remake') => request<BulkBatch>('POST', `${base}/${id}/items/${itemId}/${verdict}`, {}),
  items: (id: string, query: { status?: string; after?: number; limit?: number }) =>
    request<{ items: BulkItem[]; next: number | null }>('GET', `${base}/${id}/items`, undefined, query),
  exportStart: (id: string, body: { originals: boolean; captions: boolean; split: boolean }) => request<{ job_id: string }>('POST', `${base}/${id}/export`, body),
  exports: (id: string) => request<{ exports: BulkExport[] }>('GET', `${base}/${id}/exports`),
}

export const uploadBulkFile = (id: string, file: File, name: string) =>
  xhrUpload<{ id: string; duplicate: boolean }>(`${base}/${id}/files?name=${encodeURIComponent(name)}`, file, () => {}, (status, detail, n) =>
    status === 415 && detail ? `“${n}”: ${detail}` : uploadErrorText(status, detail, n))

export const uploadBulkZip = (id: string, file: File, onProgress: (f: number) => void) =>
  xhrUpload<{ job_id: string }>(`${base}/${id}/zip`, file, onProgress, (status, detail, n) => detail || uploadErrorText(status, detail, n))

export const uploadPrompts = (id: string, file: File) =>
  xhrUpload<PromptsResult>(`${base}/${id}/prompts`, file, () => {}, (status, detail, n) => detail || uploadErrorText(status, detail, n))

// a folder pick brings everything in it: only pictures go up, the rest is counted and left behind
export const isPicture = (f: File) => PHOTO_EXTS.includes(f.name.split('.').pop()?.toLowerCase() ?? '')

/** The name the server keys a file by: its path inside the picked folder, so a re-pick finds it again. */
export const pathOf = (f: File) => (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name
