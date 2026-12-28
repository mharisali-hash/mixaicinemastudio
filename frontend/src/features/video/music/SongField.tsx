import { useState } from 'react'
import { AlertTriangle, Library, Music, Upload, X } from 'lucide-react'
import { MediaPicker } from '@/components/media/MediaPicker'
import { Button, buttonVariants } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { useMediaItem } from '@/hooks/useMedia'
import { useUploads } from '@/hooks/useUploads'
import { clock } from '@/lib/audio'
import { acceptFor } from '@/lib/upload'
import { cn } from '@/lib/utils'

/** The one thing a music video can't start without. */
export function SongField({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const [picking, setPicking] = useState(false)
  const item = useMediaItem(value || null).data
  const up = useUploads(['audio'], (m) => onChange(m.id))
  const row = up.rows[up.rows.length - 1]
  return (
    <section aria-labelledby="mv-song" className="flex flex-col gap-2">
      <h3 id="mv-song" className="section-label">
        Your song
      </h3>
      {value && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[6px] border border-studio-accent bg-studio-accent-soft p-2.5">
          <Music aria-hidden className="size-5 shrink-0 text-studio-accent" />
          <span className="min-w-0 flex-1">
            <span dir="auto" className="block truncate text-body font-medium">
              {item ? item.title || 'Untitled' : 'Loading…'}
            </span>
            {!!item?.duration_s && <span className="block text-small text-studio-muted">{clock(item.duration_s)}</span>}
          </span>
          {item?.media_url && <audio controls preload="none" src={item.media_url} aria-label={`Listen to ${item.title || 'the song'}`} className="order-last h-9 w-full sm:order-none sm:w-64" />}
          <Button type="button" size="icon-sm" variant="ghost" aria-label="Remove the song" onClick={() => onChange('')}>
            <X aria-hidden />
          </Button>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="secondary" onClick={() => setPicking(true)}>
          <Library aria-hidden />
          {value ? 'Change the song' : 'Choose from Library'}
        </Button>
        <label className={cn(buttonVariants({ variant: 'secondary' }), 'cursor-pointer focus-within:outline-2 focus-within:outline-studio-accent')}>
          <Upload aria-hidden />
          Upload a song
          <input
            type="file"
            accept={acceptFor(['audio'])}
            className="sr-only"
            onChange={(e) => {
              if (e.target.files?.length) up.add([e.target.files[0]])
              e.target.value = ''
            }}
          />
        </label>
      </div>
      {row?.state === 'uploading' && <Progress value={row.progress} label={`Uploading ${row.name}`} />}
      {row?.state === 'error' && (
        <p role="alert" className="flex items-center gap-1.5 text-small text-studio-danger">
          <AlertTriangle aria-hidden className="size-4 shrink-0" />
          {row.error}
        </p>
      )}
      <MediaPicker
        open={picking}
        onOpenChange={setPicking}
        kind="audio"
        max={1}
        title="Choose the song"
        description="A song you made here, or one you uploaded."
        confirmLabel="Use this song"
        onConfirm={(items) => {
          if (items[0]) onChange(items[0].id)
          setPicking(false)
        }}
      />
    </section>
  )
}
