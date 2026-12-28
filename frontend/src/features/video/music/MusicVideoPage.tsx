import { useEffect, useId, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Captions, Download, RefreshCw } from 'lucide-react'
import { ErrorState } from '@/components/studio/states'
import { SwitchRow } from '@/components/studio/switch-row'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { StageTimeline } from '@/features/quick/StageTimeline'
import { useJobAction } from '@/hooks/useJobs'
import { musicVideoKey, useContinueMusicVideo, useMusicVideo, useMusicVideoEdits } from '@/hooks/useMusicVideos'
import { downloadUrl } from '@/lib/media'
import { musicVideoApi, shotAt, type MusicVideo, type MvShot } from '@/lib/musicVideo'
import type { QuickStage } from '@/lib/types'
import { announce } from '@/stores/ui'
import { ShotPanel } from './ShotPanel'
import { ShotStrip } from './ShotStrip'

export function MusicVideoPage() {
  const { id = '' } = useParams()
  const q = useMusicVideo(id)
  if (q.isPending)
    return (
      <div className="flex flex-col gap-2 p-6">
        <Skeleton className="h-10" />
        <Skeleton className="h-96" />
      </div>
    )
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} className="m-6" />
  return <Workspace key={q.data.id} video={q.data} />
}

function Workspace({ video }: { video: MusicVideo }) {
  const [shotId, setShotId] = useState<string | null>(null)
  const [playing, setPlaying] = useState<string | null>(null)
  const player = useRef<HTMLVideoElement>(null)
  const edit = useMusicVideoEdits(video.id)
  const shot = video.shots.find((s) => s.id === shotId) ?? null

  const was = useRef(video.status)
  useEffect(() => {
    if (was.current === 'running' && video.status === 'done') announce('Your music video is finished.')
    was.current = video.status
  }, [video.status])

  const pick = (s: MvShot) => {
    setShotId(s.id)
    // a hair inside the shot, so the frame shown is its own and not the last of the one before
    if (player.current) player.current.currentTime = s.start_s + 0.05
  }
  return (
    <main data-f6-region tabIndex={-1} aria-labelledby="mv-title" className="flex h-full min-h-0 flex-col focus-visible:outline-none">
      <header className="flex flex-wrap items-center gap-2 border-b border-studio-border bg-studio-panel px-3 py-2">
        <Button asChild size="sm" variant="ghost">
          <Link to="/video/music">
            <ArrowLeft aria-hidden />
            All music videos
          </Link>
        </Button>
        <h1 id="mv-title" dir="auto" className="mr-auto min-w-0 truncate font-display text-[18px] font-semibold">
          {video.title || 'New music video'}
        </h1>
        {video.video && (
          <div role="group" aria-label="Download" className="flex flex-wrap items-center gap-1.5">
            <Button asChild size="sm" variant="primary">
              <a href={downloadUrl(video.video.generation_id)} download>
                <Download aria-hidden />
                Download
              </a>
            </Button>
            {video.video.srt && (
              <Button asChild size="sm">
                <a href={musicVideoApi.srtUrl(video.id)} download>
                  <Captions aria-hidden />
                  Subtitles
                </a>
              </Button>
            )}
          </div>
        )}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 px-4 py-5 md:px-8">
          <Progress video={video} />
          <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
            <div className="flex min-w-0 flex-col gap-4">
              {video.video?.url && (
                <video
                  ref={player}
                  key={video.video.generation_id}
                  src={video.video.url}
                  poster={video.video.thumb_url ?? undefined}
                  controls
                  playsInline
                  preload="metadata"
                  aria-label={video.title || 'Your music video'}
                  onTimeUpdate={(e) => setPlaying(shotAt(video.shots, e.currentTarget.currentTime)?.id ?? null)}
                  className="darkroom max-h-[62vh] w-full rounded-[8px] object-contain"
                  style={{ aspectRatio: video.settings.aspect.replace(':', ' / ') }}
                />
              )}
              <ShotStrip video={video} current={shotId} playing={playing} onPick={pick} />
            </div>
            {video.shots.length > 0 && (
              <aside aria-label="Change the video" className="flex flex-col gap-4 rounded-[8px] border border-studio-border bg-studio-panel p-4 lg:self-start">
                {shot ? (
                  <ShotPanel key={`${shot.id}-${shot.scene}-${shot.action}-${shot.waiting}`} video={video} shot={shot} edit={edit} />
                ) : (
                  <p className="text-body text-studio-muted">Choose a shot below the song to watch it by itself, change it with words or make it again.</p>
                )}
                {video.video && video.status !== 'running' && <Details key={video.title} video={video} edit={edit} />}
              </aside>
            )}
          </div>
          {video.theme && (
            <section aria-label="The story" className="flex flex-col gap-2">
              <p dir="auto" className="text-body text-studio-muted">
                {video.theme}
              </p>
              <Cast video={video} />
            </section>
          )}
        </div>
      </div>
    </main>
  )
}

function Cast({ video }: { video: MusicVideo }) {
  if (!video.cast.length) return null
  return (
    <ul aria-label="Performers" className="flex flex-wrap gap-3">
      {video.cast.map((m) => (
        <li key={m.id} className="flex items-center gap-2 text-small">
          {m.pictures.map((p) => p.url && <img key={p.id} src={p.thumb_url ?? p.url} alt="" loading="lazy" className="h-20 w-14 rounded-[4px] object-cover object-top" />)}
          <span dir="auto" className="font-medium">
            {m.name}
          </span>
        </li>
      ))}
    </ul>
  )
}

function Progress({ video }: { video: MusicVideo }) {
  const qc = useQueryClient()
  const cancel = useJobAction('cancel')
  const go = useContinueMusicVideo(video.id)
  const failed = video.stages.find((s) => s.status === 'failed')
  const gaps = video.shots.some((s) => s.error)
  const running = video.status === 'running'
  const changed = !running && !!video.video && video.changes > 0
  if (video.status === 'done' && !gaps) return null
  const said = running
    ? video.job?.message || 'Working on it'
    : failed
      ? failed.detail || 'It stopped before the end.'
      : changed
        ? `${video.changes} ${video.changes === 1 ? 'change is' : 'changes are'} waiting. Change as much as you like, then update the video once.`
        : gaps
          ? 'Some shots couldn’t be made and show a still picture instead. Try them again together, or choose one.'
          : 'Paused. What is finished is kept.'
  return (
    <section aria-label="How far it is" className="flex flex-col gap-3">
      {(running || !video.video) && <StageTimeline stages={video.stages as unknown as QuickStage[]} />}
      <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-studio-border bg-studio-panel px-3 py-2">
        <p role="status" className="mr-auto min-w-0 text-body">
          {said}
        </p>
        {running && video.job && (
          <Button type="button" size="sm" loading={cancel.isPending} onClick={() => cancel.mutate(video.job!.id, { onSettled: () => qc.invalidateQueries({ queryKey: musicVideoKey(video.id) }) })}>
            Cancel
          </Button>
        )}
        {!running && (
          <Button type="button" size="sm" variant="primary" loading={go.isPending} onClick={() => go.mutate(undefined, { onSuccess: () => announce(changed ? 'Updating your video.' : 'Carrying on with your video.') })}>
            <RefreshCw aria-hidden />
            {failed || (gaps && !changed) ? 'Try again' : changed ? 'Update video' : 'Carry on'}
          </Button>
        )}
      </div>
      {(go.isError || cancel.isError) && (
        <p role="alert" className="text-small text-studio-danger">
          {(go.error ?? cancel.error)?.message}
        </p>
      )}
    </section>
  )
}

function Details({ video, edit }: { video: MusicVideo; edit: ReturnType<typeof useMusicVideoEdits> }) {
  const uid = useId()
  const [title, setTitle] = useState(video.title)
  const same = title.trim() === video.title
  return (
    <form
      className="flex flex-col gap-3 border-t border-studio-border pt-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (title.trim() && !same) edit.details.mutate({ title: title.trim() }, { onSuccess: () => announce('Title saved.') })
      }}
    >
      {video.song?.sung && (
        <SwitchRow id={`${uid}-w`} checked={video.settings.captions} disabled={edit.details.isPending} onChange={(v) => edit.details.mutate({ captions: v })} title="Words on screen" hint="Shown with the next update; no shot is made again." />
      )}
      <div className="flex flex-col gap-1">
        <Label htmlFor={`${uid}-t`}>Title</Label>
        <Input id={`${uid}-t`} dir="auto" maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
      </div>
      <Button type="submit" size="sm" className="self-start" disabled={same || !title.trim()} loading={edit.details.isPending && !!edit.details.variables?.title}>
        Save the title
      </Button>
      {edit.details.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.details.error.message}
        </p>
      )}
    </form>
  )
}
