import { useEffect, useRef } from 'react'
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react'
import { clock } from '@/lib/audio'
import { KINDS, partName, shotLabel, type MusicVideo, type MvShot } from '@/lib/musicVideo'
import { cn } from '@/lib/utils'

// wide enough that the shortest shot (about 1.6 s) is still an easy target
const PX_PER_S = 30

const CHORUS = new Set(['chorus', 'hook', 'refrain', 'mukhda'])
const SUNG = new Set(['verse', 'pre-chorus', 'bridge', 'antara'])
const band = (kind: string) => (CHORUS.has(kind) ? 'border-studio-accent bg-studio-accent-soft' : SUNG.has(kind) ? 'border-studio-gold bg-studio-gold/15' : 'border-studio-border-strong bg-studio-raised')

/** Every shot under the song it was cut to. One scroller, so picture, wave and parts always line up. */
export function ShotStrip({ video, current, playing, onPick }: { video: MusicVideo; current: string | null; playing: string | null; onPick: (s: MvShot) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const song = video.song
  const width = Math.round((song?.duration_s ?? 0) * PX_PER_S)

  useEffect(() => {
    const el = box.current?.querySelector<HTMLElement>(`[data-shot="${playing}"]`)
    const b = box.current
    if (!el || !b) return
    const left = el.offsetLeft
    if (left < b.scrollLeft || left + el.offsetWidth > b.scrollLeft + b.clientWidth) b.scrollLeft = Math.max(0, left - 40)
  }, [playing])

  if (!song || !video.shots.length) return null
  return (
    <section aria-label="Shots" className="flex flex-col gap-1">
      <div ref={box} className="relative overflow-x-auto rounded-[8px] border border-studio-border bg-studio-panel p-2">
        <div style={{ width }} className="relative flex flex-col gap-1">
          <div aria-hidden className="relative h-5">
            {song.parts.map((p, i) => (
              <span key={i} className={cn('absolute inset-y-0 truncate rounded-[3px] border-l-2 px-1.5 text-[11px] leading-5', band(p.kind))} style={{ left: p.start * PX_PER_S, width: (p.end - p.start) * PX_PER_S - 2 }}>
                {partName(p.kind)}
              </span>
            ))}
          </div>
          <svg aria-hidden viewBox={`0 0 ${song.wave.length} 20`} preserveAspectRatio="none" className="h-7 w-full text-studio-muted">
            {song.wave.map((v, i) => (
              <rect key={i} x={i + 0.15} width={0.7} y={10 - v * 9.5} height={Math.max(0.6, v * 19)} fill="currentColor" />
            ))}
          </svg>
          <ol className="relative h-24">
            {video.shots.map((s) => {
              const on = s.id === current
              const live = s.clip?.status === 'queued' || s.clip?.status === 'generating' || s.picture?.status === 'queued' || s.picture?.status === 'generating'
              const src = s.picture?.thumb_url ?? s.picture?.url
              return (
                <li key={s.id} className="absolute inset-y-0" style={{ left: s.start_s * PX_PER_S, width: (s.end_s - s.start_s) * PX_PER_S - 3 }}>
                  <button
                    type="button"
                    data-shot={s.id}
                    aria-pressed={on}
                    aria-label={shotLabel(s)}
                    title={s.words || undefined}
                    onClick={() => onPick(s)}
                    className={cn(
                      'darkroom relative block size-full overflow-hidden rounded-[4px] border-2 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-studio-accent',
                      on ? 'border-studio-accent' : s.id === playing ? 'border-studio-gold' : 'border-transparent hover:border-studio-border-hover',
                    )}
                  >
                    {src && <img src={src} alt="" loading="lazy" className="size-full object-cover" />}
                    <span aria-hidden className="absolute inset-x-0 bottom-0 truncate bg-studio-darkroom/80 px-1 py-0.5 text-left text-[11px] text-studio-on-dark">
                      {s.n} {KINDS[s.kind]}
                    </span>
                    {(s.error || s.waiting || live) && (
                      <span aria-hidden className="absolute right-1 top-1 rounded-full bg-studio-darkroom/85 p-1 text-studio-on-dark">
                        {s.error ? <AlertTriangle className="size-3.5" /> : s.waiting && video.status !== 'running' ? <RefreshCw className="size-3.5" /> : <Loader2 className="size-3.5 motion-safe:animate-spin" />}
                      </span>
                    )}
                  </button>
                </li>
              )
            })}
          </ol>
        </div>
      </div>
      <p className="text-small text-studio-muted">
        {video.shots.length} shots over {clock(song.duration_s)}
        {song.bpm ? `, cut to a beat of ${Math.round(song.bpm)} a minute` : ''}. Choose one to see it or change it.
      </p>
    </section>
  )
}
