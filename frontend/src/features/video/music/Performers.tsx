import { useId, useState } from 'react'
import { ImagePlus, Upload, UserRound, X } from 'lucide-react'
import { MediaPicker } from '@/components/media/MediaPicker'
import { Button, buttonVariants } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { useStudioCharacters } from '@/hooks/useCharacterStudio'
import { useMediaItem } from '@/hooks/useMedia'
import { useUploads } from '@/hooks/useUploads'
import { SINGS, type MvPerformer, type Sings } from '@/lib/musicVideo'
import { acceptFor } from '@/lib/upload'
import { cn } from '@/lib/utils'

const SELECT = 'h-8 w-full rounded-[6px] border border-studio-border-strong bg-studio-raised px-2 text-body focus-visible:outline-2 focus-visible:outline-studio-accent'

interface Props {
  value: MvPerformer[]
  max: number
  adults: boolean
  onChange: (v: MvPerformer[]) => void
  onAdults: (v: boolean) => void
}

/** Who is in the video: photos or saved characters, up to two. None is fine, they are invented then. */
export function Performers({ value, max, adults, onChange, onAdults }: Props) {
  const uid = useId()
  const [open, setOpen] = useState<'photo' | 'character' | null>(null)
  const chars = useStudioCharacters().data ?? []
  const add = (p: Partial<MvPerformer>) => onChange([...value, { name: '', media_id: null, character_id: null, sings: 'auto' as Sings, ...p }].slice(0, max))
  const up = useUploads(['image'], (m) => add({ media_id: m.id }))
  const row = up.rows[up.rows.length - 1]
  const patch = (i: number, p: Partial<MvPerformer>) => onChange(value.map((v, k) => (k === i ? { ...v, ...p } : v)))
  const free = chars.filter((c) => !value.some((v) => v.character_id === c.id))

  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="section-label mb-1">Performers (optional)</legend>
      <p className="text-small text-studio-muted">Up to {max} people. They sing the song and act its story together. With none, we invent them.</p>
      {value.length > 0 && (
        <ul className="grid gap-2 sm:grid-cols-2">
          {value.map((p, i) => (
            <li key={p.media_id ?? p.character_id ?? i} className="flex gap-2.5 rounded-[6px] border border-studio-border-strong bg-studio-raised p-2">
              <Face performer={p} characters={chars} />
              <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                <div className="flex items-end gap-1">
                  <div className="min-w-0 flex-1">
                    <Label htmlFor={`${uid}-n${i}`}>Name</Label>
                    <Input id={`${uid}-n${i}`} dir="auto" maxLength={40} value={p.name} onChange={(e) => patch(i, { name: e.target.value })} />
                  </div>
                  <Button type="button" size="icon-sm" variant="ghost" aria-label={`Remove ${p.name || `performer ${i + 1}`}`} onClick={() => onChange(value.filter((_, k) => k !== i))}>
                    <X aria-hidden />
                  </Button>
                </div>
                <Label htmlFor={`${uid}-s${i}`}>Sings</Label>
                <select id={`${uid}-s${i}`} className={SELECT} value={p.sings} onChange={(e) => patch(i, { sings: e.target.value as Sings })}>
                  {SINGS.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </div>
            </li>
          ))}
        </ul>
      )}
      {value.length < max && (
        <div className="flex flex-wrap items-center gap-2">
          <label className={cn(buttonVariants({ variant: 'secondary', size: 'sm' }), 'cursor-pointer focus-within:outline-2 focus-within:outline-studio-accent')}>
            <Upload aria-hidden />
            Upload a photo
            <input
              type="file"
              accept={acceptFor(['image'])}
              className="sr-only"
              onChange={(e) => {
                if (e.target.files?.length) up.add([e.target.files[0]])
                e.target.value = ''
              }}
            />
          </label>
          <Button type="button" size="sm" variant="secondary" onClick={() => setOpen('photo')}>
            <ImagePlus aria-hidden />
            Photo from Library
          </Button>
          {free.length > 0 && (
            <Button type="button" size="sm" variant="secondary" onClick={() => setOpen('character')}>
              <UserRound aria-hidden />
              From Characters
            </Button>
          )}
        </div>
      )}
      {row?.state === 'uploading' && <Progress value={row.progress} label={`Uploading ${row.name}`} />}
      {row?.state === 'error' && (
        <p role="alert" className="text-small text-studio-danger">
          {row.error}
        </p>
      )}
      {value.some((p) => p.media_id) && (
        <label className="flex cursor-pointer items-start gap-2 rounded-[6px] border border-studio-border-strong bg-studio-raised p-2.5 text-body has-focus-visible:outline-2 has-focus-visible:outline-studio-accent">
          <input type="checkbox" className="mt-0.5 size-4 accent-studio-accent" checked={adults} onChange={(e) => onAdults(e.target.checked)} />
          Everyone in these photos is an adult and has agreed to this.
        </label>
      )}
      <MediaPicker
        open={open === 'photo'}
        onOpenChange={(v) => setOpen(v ? 'photo' : null)}
        kind="image"
        max={1}
        title="Choose a photo"
        description="One person, facing the camera, with a clear face."
        confirmLabel="Use this photo"
        onConfirm={(items) => {
          if (items[0]) add({ media_id: items[0].id })
          setOpen(null)
        }}
      />
      <Dialog open={open === 'character'} onOpenChange={(v) => setOpen(v ? 'character' : null)}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Choose a character</DialogTitle>
            <DialogDescription>The people you made in Characters.</DialogDescription>
          </DialogHeader>
          <ul className="grid max-h-[50vh] grid-cols-3 gap-2 overflow-y-auto p-1 sm:grid-cols-4">
            {free.map((c) => {
              const g = c.approved_portrait ?? c.portrait
              return (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => {
                      add({ character_id: c.id, name: c.name.slice(0, 40) })
                      setOpen(null)
                    }}
                    className="flex w-full flex-col gap-1 rounded-[6px] border border-studio-border-strong bg-studio-raised p-1.5 text-small hover:border-studio-border-hover focus-visible:outline-2 focus-visible:outline-studio-accent"
                  >
                    <span className="aspect-square w-full overflow-hidden rounded-[4px] bg-studio-panel">{g && <img src={g.thumb_url ?? g.media_url ?? ''} alt="" className="size-full object-cover object-top" />}</span>
                    <span dir="auto" className="truncate">
                      {c.name}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </DialogContent>
      </Dialog>
    </fieldset>
  )
}

function Face({ performer, characters }: { performer: MvPerformer; characters: NonNullable<ReturnType<typeof useStudioCharacters>['data']> }) {
  const item = useMediaItem(performer.media_id).data
  const c = characters.find((x) => x.id === performer.character_id)
  const g = c?.approved_portrait ?? c?.portrait
  const src = item?.thumb_url ?? item?.media_url ?? g?.thumb_url ?? g?.media_url
  return <span className="block h-28 w-20 shrink-0 overflow-hidden rounded-[4px] bg-studio-panel">{src && <img src={src} alt="" className="size-full object-cover object-top" />}</span>
}
