import { Link } from 'react-router'
import { Clapperboard } from 'lucide-react'
import { CardDelete } from '@/components/generate/CardDelete'
import { EmptyState, ErrorState } from '@/components/studio/states'
import { Skeleton } from '@/components/ui/skeleton'
import { useDeleteMusicVideo, useMusicVideos } from '@/hooks/useMusicVideos'
import { clock } from '@/lib/audio'
import type { MusicVideoStatus } from '@/lib/musicVideo'
import { NewMusicVideoForm } from './NewMusicVideoForm'

const STATUS: Record<MusicVideoStatus, string> = { running: 'Being made', failed: 'Stopped', done: 'Finished', idle: 'Paused' }

export function MusicVideosPage() {
  const list = useMusicVideos()
  const remove = useDeleteMusicVideo()
  return (
    <main data-f6-region tabIndex={-1} aria-labelledby="mv-h" className="relative h-full overflow-y-auto focus-visible:outline-none">
      <div className="mx-auto grid w-full max-w-6xl grid-cols-[minmax(0,1fr)] gap-6 px-4 py-6 md:px-8 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-2">
          <h1 id="mv-h" className="font-display text-[22px] font-semibold">
            Music Video
          </h1>
          <p className="text-body text-studio-muted">Your song becomes a finished video: people who sing it, a story that follows the words, and cuts on the beat.</p>
          <NewMusicVideoForm />
        </div>
        <section aria-labelledby="mv-mine" className="flex flex-col gap-2">
          <h2 id="mv-mine" className="font-display text-title font-semibold">
            Your music videos
          </h2>
          {list.isPending && <Skeleton className="h-24" />}
          {list.isError && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
          {list.data?.length === 0 && (
            <EmptyState icon={<Clapperboard />} title="No music videos yet">
              Your first one appears here as soon as it starts.
            </EmptyState>
          )}
          <ul className="flex flex-col gap-2">
            {list.data?.map((v) => (
              <li key={v.id} className="flex items-center gap-1">
                <Link
                  to={`/video/music/${v.id}`}
                  className="flex min-w-0 flex-1 items-center gap-3 rounded-[6px] border border-studio-border bg-studio-raised p-2 hover:border-studio-border-hover focus-visible:outline-2 focus-visible:outline-studio-accent"
                >
                  <span className="darkroom flex aspect-video w-24 shrink-0 overflow-hidden rounded-[3px]">{v.cover_url && <img src={v.cover_url} alt="" loading="lazy" className="size-full object-cover" />}</span>
                  <span className="min-w-0 flex-1">
                    <span dir="auto" className="block truncate text-body font-medium">
                      {v.title || 'New music video'}
                    </span>
                    <span className="block text-small text-studio-muted">
                      {STATUS[v.status]}
                      {v.duration_s ? ` · ${clock(v.duration_s)}` : ''}
                    </span>
                  </span>
                </Link>
                {v.status !== 'running' && (
                  <CardDelete name={v.title || 'New music video'} description="The project is deleted. A finished video stays in your Library, in the Music Videos folder." onDelete={() => remove.mutateAsync(v.id)} />
                )}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </main>
  )
}
