import { useId, useState } from 'react'
import { useNavigate } from 'react-router'
import { BookOpen } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { SwitchRow } from '@/components/studio/switch-row'
import { useStudioCharacters } from '@/hooks/useCharacterStudio'
import { useComicOptions, useCreateComic } from '@/hooks/useComics'
import type { ComicCreate } from '@/lib/comics'
import { cn } from '@/lib/utils'
import { announce } from '@/stores/ui'

const SELECT = 'h-8 w-full rounded-[6px] border border-studio-border-strong bg-studio-raised px-2 text-body focus-visible:outline-2 focus-visible:outline-studio-accent'
const IDEA_MAX = 4000

/** A row of radio buttons that look like chips; arrow keys come free with the native inputs. */
function Chips<V extends string | number>({ legend, value, options, onChange, className }: { legend: string; value: V; options: { value: V; label: string }[]; onChange: (v: V) => void; className?: string }) {
  const name = useId()
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="section-label mb-1">{legend}</legend>
      <div className={cn('flex flex-wrap gap-1.5', className)}>
        {options.map((o) => (
          <label
            key={o.value}
            className={cn(
              'flex min-h-9 min-w-10 cursor-pointer items-center justify-center rounded-[6px] border px-3 text-center text-small has-focus-visible:outline-2 has-focus-visible:outline-offset-1 has-focus-visible:outline-studio-accent',
              o.value === value ? 'border-studio-accent bg-studio-accent-soft font-medium text-studio-text' : 'border-studio-border-strong bg-studio-raised text-studio-muted hover:border-studio-border-hover hover:text-studio-text',
            )}
          >
            <input type="radio" name={name} value={o.value} checked={o.value === value} onChange={() => onChange(o.value)} className="sr-only" />
            {o.label}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

/** Only an idea is needed; everything else has a sensible start. */
export function NewComicForm() {
  const uid = useId()
  const id = (s: string) => `${uid}-${s}`
  const nav = useNavigate()
  const create = useCreateComic()
  const options = useComicOptions().data
  const chars = useStudioCharacters()
  const [f, setF] = useState<ComicCreate>({ idea: '', script: '', title: '', author: '', pages: 4, language: 'en', style: 'hero', size: 'a5', cover: true, character_ids: [] })
  const set = <K extends keyof ComicCreate>(k: K, v: ComicCreate[K]) => setF((o) => ({ ...o, [k]: v }))
  const missing = !f.idea.trim() && !f.script.trim()
  const most = options?.max_characters ?? 4
  const minutes = options?.pages.find((p) => p.pages === f.pages)?.minutes
  const cast = chars.data ?? []

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (missing || create.isPending) return
    create.mutate(f, {
      onSuccess: (c) => {
        announce('Your comic has started.')
        nav(`/image/comics/${c.id}`)
      },
    })
  }

  const toggle = (cid: string) => set('character_ids', f.character_ids.includes(cid) ? f.character_ids.filter((x) => x !== cid) : [...f.character_ids, cid])

  return (
    <form onSubmit={submit} aria-labelledby={id('h')} className="flex flex-col gap-4 rounded-[8px] border border-studio-border bg-studio-panel p-4 shadow-card">
      <h2 id={id('h')} className="font-display text-title font-semibold">
        New comic
      </h2>
      <div className="flex flex-col gap-1">
        <Label htmlFor={id('idea')}>What happens in it?</Label>
        <Textarea id={id('idea')} dir="auto" rows={4} maxLength={IDEA_MAX} value={f.idea} onChange={(e) => set('idea', e.target.value)} placeholder="A shy robot opens a tea stall in old Lahore and waits for its first customer" />
      </div>
      <Chips legend="Pages" value={f.pages} onChange={(v) => set('pages', v)} options={(options?.pages ?? [{ pages: 4 }]).map((p) => ({ value: p.pages, label: String(p.pages) }))} />
      <Chips legend="Style" value={f.style} onChange={(v) => set('style', v)} className="grid grid-cols-2 sm:grid-cols-4" options={(options?.styles ?? []).map((s) => ({ value: s.id, label: s.label }))} />
      <div className="flex flex-col gap-1 sm:max-w-xs">
        <Label htmlFor={id('lang')}>Language</Label>
        <select id={id('lang')} className={SELECT} value={f.language} onChange={(e) => set('language', e.target.value)}>
          {(options?.languages ?? [{ id: 'en', label: 'English' }]).map((l) => (
            <option key={l.id} value={l.id}>
              {l.label}
            </option>
          ))}
        </select>
      </div>
      {cast.length > 0 && (
        <fieldset className="flex flex-col gap-1">
          <legend className="section-label mb-1">Your characters (optional)</legend>
          <p className="text-small text-studio-muted">Pick up to {most} to star in it. New characters are made up when you pick none.</p>
          <div className="flex max-h-44 flex-wrap gap-1.5 overflow-y-auto p-0.5">
            {cast.map((c) => {
              const on = f.character_ids.includes(c.id)
              const g = c.approved_portrait ?? c.portrait
              const full = !on && f.character_ids.length >= most
              return (
                <label
                  key={c.id}
                  className={cn(
                    'flex min-h-9 max-w-48 items-center gap-2 rounded-[6px] border py-1 pr-3 pl-1 text-small has-focus-visible:outline-2 has-focus-visible:outline-studio-accent',
                    on ? 'border-studio-accent bg-studio-accent-soft font-medium' : 'border-studio-border-strong bg-studio-raised',
                    full ? 'cursor-not-allowed opacity-60' : 'cursor-pointer hover:border-studio-border-hover',
                  )}
                >
                  <input type="checkbox" className="sr-only" checked={on} disabled={full} onChange={() => toggle(c.id)} />
                  <span className="size-7 shrink-0 overflow-hidden rounded-[4px] bg-studio-panel">{g && <img src={g.thumb_url ?? g.media_url ?? ''} alt="" className="size-full object-cover object-top" />}</span>
                  <span dir="auto" className="truncate">
                    {c.name}
                  </span>
                </label>
              )
            })}
          </div>
        </fieldset>
      )}
      <details className="rounded-[6px] border border-studio-border bg-studio-raised p-3">
        <summary className="cursor-pointer text-small font-medium focus-visible:outline-2 focus-visible:outline-studio-accent">More choices</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1">
            <Label htmlFor={id('title')}>Title (optional)</Label>
            <Input id={id('title')} dir="auto" maxLength={120} value={f.title} onChange={(e) => set('title', e.target.value)} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={id('author')}>Author name (optional)</Label>
            <Input id={id('author')} dir="auto" maxLength={80} value={f.author} onChange={(e) => set('author', e.target.value)} />
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={id('size')}>Page size</Label>
            <select id={id('size')} className={SELECT} value={f.size} onChange={(e) => set('size', e.target.value)}>
              {(options?.sizes ?? [{ id: 'a5', label: 'A5', mm: [148, 210] as [number, number] }]).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label} ({s.mm[0]} × {s.mm[1]} mm)
                </option>
              ))}
            </select>
          </div>
          <SwitchRow id={id('cover')} checked={f.cover && f.pages > 1} disabled={f.pages === 1} onChange={(v) => set('cover', v)} title="Cover" hint="The first page carries the title." />
          <div className="flex flex-col gap-1 sm:col-span-2">
            <Label htmlFor={id('script')}>Your own script (optional)</Label>
            <Textarea id={id('script')} dir="auto" rows={5} maxLength={12000} value={f.script} onChange={(e) => set('script', e.target.value)} aria-describedby={id('script-hint')} />
            <span id={id('script-hint')} className="text-small text-studio-muted">
              Your dialogue is kept as you wrote it and shared out over the pages.
            </span>
          </div>
        </div>
      </details>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" size="lg" loading={create.isPending} aria-disabled={missing || undefined} aria-describedby={id('why')}>
          <BookOpen aria-hidden />
          Make comic
        </Button>
        <span id={id('why')} aria-live="polite" className="text-small text-studio-muted">
          {missing ? 'Say what happens in it first.' : minutes ? `About ${minutes} minutes, longer when others are waiting too.` : ''}
        </span>
      </div>
      {create.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {create.error.message}
        </p>
      )}
    </form>
  )
}
