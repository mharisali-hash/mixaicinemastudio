import { useState } from 'react'
import { AudioLines, X } from 'lucide-react'
import { MediaPicker } from '@/components/media/MediaPicker'
import { useMediaItem } from '@/hooks/useMedia'
import { formatDuration } from '@/lib/duration'
import { cn } from '@/lib/utils'

const BOX = 'relative size-16 shrink-0 overflow-hidden rounded-[6px] md:size-[72px]'

/** A speech or song the clip lip-syncs to. Same footprint as the picture slots beside it. */
export function AudioSlot({ value, onChange, maxS }: { value: string | null; onChange: (id: string | null) => void; maxS: number }) {
  const [picking, setPicking] = useState(false)
  const item = useMediaItem(value).data
  const name = value ? item?.title || 'Audio' : null
  const long = !!item?.duration_s && item.duration_s > maxS
  return (
    <div className="flex flex-col items-center gap-1">
      {value ? (
        <div className={cn(BOX, 'flex flex-col items-center justify-center gap-0.5 border border-studio-border-strong bg-studio-raised px-1 text-center')}>
          <AudioLines aria-hidden className="size-5 text-studio-accent-hover" />
          <span className="font-mono text-[11px] text-studio-muted">{item?.duration_s ? formatDuration(Math.min(item.duration_s, maxS)) : '…'}</span>
          <button
            type="button"
            onClick={() => onChange(null)}
            aria-label={`Remove the audio${name ? ` ${name}` : ''}`}
            className="absolute right-0.5 top-0.5 flex size-6 items-center justify-center rounded-full bg-studio-darkroom/80 text-studio-on-dark hover:bg-studio-darkroom"
          >
            <X aria-hidden className="size-3.5" />
          </button>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setPicking(true)}
          aria-label="Add a voice or audio file"
          className={cn(BOX, 'flex items-center justify-center border border-dashed border-studio-border-strong text-studio-muted hover:bg-studio-panel-hover hover:text-studio-text')}
        >
          <AudioLines aria-hidden className="size-5" />
        </button>
      )}
      <span className="max-w-[80px] truncate text-[11px] text-studio-muted" title={name ?? undefined}>
        {name ?? 'Voice / audio'}
      </span>
      {long && <span className="max-w-[96px] text-center text-[11px] text-studio-muted">Uses the first {formatDuration(maxS)}</span>}
      <MediaPicker
        open={picking}
        onOpenChange={setPicking}
        kind="audio"
        max={1}
        title="Pick a voice or audio"
        description="A speech or song from your library, or upload one. The clip lip-syncs to it and runs as long as it, up to 15 seconds."
        confirmLabel="Use this"
        onConfirm={(items) => {
          if (items[0]) onChange(items[0].id)
          setPicking(false)
        }}
      />
    </div>
  )
}
