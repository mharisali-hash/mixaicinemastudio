import { useId, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { Clapperboard } from 'lucide-react'
import { Chips } from '@/components/studio/chips'
import { SwitchRow } from '@/components/studio/switch-row'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useMediaItem } from '@/hooks/useMedia'
import { useCreateMusicVideo, useMusicVideoOptions } from '@/hooks/useMusicVideos'
import { blockedBy, lengthText, minutesFor, usedSeconds, type MusicVideoCreate, type MvLength, type MvQuality } from '@/lib/musicVideo'
import { announce } from '@/stores/ui'
import { Performers } from './Performers'
import { SongField } from './SongField'

const SELECT = 'h-8 w-full rounded-[6px] border border-studio-border-strong bg-studio-raised px-2 text-body focus-visible:outline-2 focus-visible:outline-studio-accent'
const LENGTHS: { value: MvLength; label: string }[] = [
  { value: 'whole', label: 'Whole song' },
  { value: '30', label: 'Best 30 seconds' },
  { value: '60', label: 'Best 60 seconds' },
]
const QUALITY: { value: MvQuality; label: string }[] = [
  { value: 'standard', label: 'Standard' },
  { value: 'high', label: 'High' },
]
const SHAPES: Record<string, string> = { '16:9': 'Wide 16:9', '9:16': 'Tall 9:16', '1:1': 'Square 1:1' }

/** Only a song is needed. The rest follows its words unless the person says otherwise. */
export function NewMusicVideoForm() {
  const uid = useId()
  const id = (s: string) => `${uid}-${s}`
  const nav = useNavigate()
  const [params] = useSearchParams()
  const create = useCreateMusicVideo()
  const options = useMusicVideoOptions().data
  const [f, setF] = useState<MusicVideoCreate>({
    song_id: params.get('song') ?? '', length: 'whole', lyrics: '', language: 'auto', performers: [], idea: '', title: '', look: 'cinema', aspect: '16:9', captions: false, quality: 'standard', adults: false,
  })
  const set = <K extends keyof MusicVideoCreate>(k: K, v: MusicVideoCreate[K]) => setF((o) => ({ ...o, [k]: v }))
  const song = useMediaItem(f.song_id || null).data
  const seconds = song?.duration_s ?? null
  const own = typeof song?.params?.lyrics === 'string' && song.params.lyrics.trim() !== ''
  const blocked = blockedBy(f, seconds, options)
  const minutes = seconds ? minutesFor(options, usedSeconds(seconds, f.length), f.quality) : null

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (blocked || create.isPending) return
    create.mutate(
      { ...f, performers: f.performers.map((p) => ({ ...p, name: p.name.trim() })) },
      {
        onSuccess: (v) => {
          announce('Your music video has started.')
          nav(`/video/music/${v.id}`)
        },
      },
    )
  }

  return (
    <form onSubmit={submit} aria-labelledby={id('h')} className="flex flex-col gap-5 rounded-[8px] border border-studio-border bg-studio-panel p-4 shadow-card">
      <h2 id={id('h')} className="font-display text-title font-semibold">
        New music video
      </h2>
      <SongField value={f.song_id} onChange={(v) => set('song_id', v)} />
      <Chips legend="Use" value={f.length} onChange={(v) => set('length', v)} options={LENGTHS} />
      <Performers value={f.performers} max={options?.max_performers ?? 2} adults={f.adults} onChange={(v) => set('performers', v)} onAdults={(v) => set('adults', v)} />
      <div className="flex flex-col gap-1">
        <Label htmlFor={id('idea')}>What should happen in it? (optional)</Label>
        <Textarea id={id('idea')} dir="auto" rows={3} maxLength={4000} value={f.idea} onChange={(e) => set('idea', e.target.value)} placeholder="They meet at a small railway station in the rain, lose each other, and find each other again" />
        <span className="text-small text-studio-muted">Left empty, the story follows the words of the song.</span>
      </div>
      <Chips legend="Look" value={f.look} onChange={(v) => set('look', v)} className="grid grid-cols-2 sm:grid-cols-4" options={(options?.looks ?? [{ id: 'cinema', label: 'Cinematic' }]).map((l) => ({ value: l.id, label: l.label }))} />
      <Chips legend="Shape" value={f.aspect} onChange={(v) => set('aspect', v)} options={(options?.aspects ?? ['16:9']).map((a) => ({ value: a, label: SHAPES[a] ?? a }))} />
      <SwitchRow id={id('caps')} checked={f.captions} onChange={(v) => set('captions', v)} title="Words on screen" hint="Each line of the song appears as it is sung. You can switch this later." />
      <details className="rounded-[6px] border border-studio-border bg-studio-raised p-3">
        <summary className="cursor-pointer text-small font-medium focus-visible:outline-2 focus-visible:outline-studio-accent">Lyrics, language and more</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1 sm:col-span-2">
            <Label htmlFor={id('lyrics')}>Lyrics (optional)</Label>
            <Textarea id={id('lyrics')} dir="auto" rows={6} maxLength={12000} value={f.lyrics} onChange={(e) => set('lyrics', e.target.value)} aria-describedby={id('lyrics-hint')} />
            <span id={id('lyrics-hint')} className="text-small text-studio-muted">
              {own ? 'This song knows its own words, so you can leave this empty.' : 'Paste them for the best timing. Left empty, we listen for them.'} To say who sings, write [verse: him], [verse: her] or [chorus: both] above the lines.
            </span>
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={id('lang')}>Language of the song</Label>
            <select id={id('lang')} className={SELECT} value={f.language} onChange={(e) => set('language', e.target.value)}>
              {(options?.languages ?? [{ id: 'auto', label: 'Find out by listening' }]).map((l) => (
                <option key={l.id} value={l.id}>
                  {l.label}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <Label htmlFor={id('title')}>Title (optional)</Label>
            <Input id={id('title')} dir="auto" maxLength={120} value={f.title} onChange={(e) => set('title', e.target.value)} />
          </div>
          <Chips legend="Quality" value={f.quality} onChange={(v) => set('quality', v)} options={QUALITY} />
        </div>
      </details>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" size="lg" loading={create.isPending} aria-disabled={!!blocked || undefined} aria-describedby={id('why')}>
          <Clapperboard aria-hidden />
          Make music video
        </Button>
        <span id={id('why')} aria-live="polite" className="text-small text-studio-muted">
          {blocked ?? (minutes ? `About ${lengthText(minutes)}, longer when others are waiting too.` : '')}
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
