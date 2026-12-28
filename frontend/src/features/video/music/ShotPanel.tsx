import { useId, useState } from 'react'
import { RotateCcw, WandSparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import type { useMusicVideoEdits } from '@/hooks/useMusicVideos'
import { clock } from '@/lib/audio'
import { KINDS, partName, type MusicVideo, type MvShot, type ShotEdit } from '@/lib/musicVideo'
import { announce } from '@/stores/ui'

export function ShotPanel({ video, shot, edit }: { video: MusicVideo; shot: MvShot; edit: ReturnType<typeof useMusicVideoEdits> }) {
  const uid = useId()
  const [scene, setScene] = useState(shot.scene)
  const [action, setAction] = useState(shot.action)
  const [change, setChange] = useState('')
  const editable = video.status !== 'running' && video.shots.every((s) => s.scene)
  const made = shot.clip?.status === 'ready' || shot.clip?.status === 'approved'
  const drawn = shot.picture?.status === 'ready' || shot.picture?.status === 'approved'
  const go = (body: ShotEdit, said: string) => edit.shot.mutate({ shot: shot.id, ...body }, { onSuccess: () => announce(said) })
  const newScene = scene.trim() && scene.trim() !== shot.scene
  const newAction = action.trim() && action.trim() !== shot.action

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h2 className="font-display text-title font-semibold">Shot {shot.n}</h2>
        <p className="text-small text-studio-muted">
          {partName(shot.part)} · {clock(shot.start_s)} to {clock(shot.end_s)} · {KINDS[shot.kind]}
          {shot.names.length ? ` · ${shot.names.join(' and ')}` : ''}
          {shot.place ? ` · ${shot.place}` : ''}
        </p>
      </div>
      <div className="darkroom overflow-hidden rounded-[6px]" style={{ aspectRatio: video.settings.aspect.replace(':', ' / '), maxHeight: 320 }}>
        {made && shot.clip?.url ? (
          <video key={shot.clip.id} src={shot.clip.url} poster={shot.picture?.url ?? undefined} controls muted loop playsInline preload="metadata" aria-label={`Shot ${shot.n}`} className="size-full object-contain" />
        ) : (
          drawn && shot.picture?.url && <img src={shot.picture.url} alt={shot.scene} className="size-full object-contain" />
        )}
      </div>
      {shot.words && (
        <p dir="auto" lang={video.language === 'auto' ? undefined : video.language} className="text-body">
          {shot.words}
        </p>
      )}
      {shot.error && (
        <p role="alert" className="rounded-[6px] border border-studio-danger p-2 text-small">
          {shot.error}
        </p>
      )}
      {shot.waiting && editable && <p className="text-small text-studio-muted">This shot will be made again with your next update.</p>}
      {!editable ? (
        <p className="text-small text-studio-muted">You can change this shot once the video has finished.</p>
      ) : (
        <>
          {drawn && (
            <div className="flex flex-col gap-1">
              <Label htmlFor={`${uid}-c`}>Change something in it</Label>
              <Textarea id={`${uid}-c`} dir="auto" rows={2} maxLength={600} value={change} onChange={(e) => setChange(e.target.value)} placeholder="Make it night, with rain" />
              <Button type="button" size="sm" className="self-start" disabled={!change.trim()} loading={edit.shot.isPending && !!edit.shot.variables?.change} onClick={() => go({ change: change.trim() }, 'The change is noted.')}>
                <WandSparkles aria-hidden />
                Change it
              </Button>
            </div>
          )}
          <div className="flex flex-col gap-1">
            <Label htmlFor={`${uid}-s`}>What it shows</Label>
            <Textarea id={`${uid}-s`} dir="auto" rows={4} maxLength={600} value={scene} onChange={(e) => setScene(e.target.value)} />
            <Label htmlFor={`${uid}-a`}>What moves</Label>
            <Textarea id={`${uid}-a`} dir="auto" rows={2} maxLength={300} value={action} onChange={(e) => setAction(e.target.value)} />
            <div className="flex flex-wrap gap-1.5">
              <Button
                type="button"
                size="sm"
                loading={edit.shot.isPending && !edit.shot.variables?.change && !edit.shot.variables?.keep_picture}
                onClick={() => go({ ...(newScene ? { scene: scene.trim() } : {}), ...(newAction ? { action: action.trim() } : {}) }, 'This shot will be made again.')}
              >
                <RotateCcw aria-hidden />
                {newScene || newAction ? 'Use these words' : 'Make again'}
              </Button>
              {drawn && !newScene && !newAction && (
                <Button type="button" size="sm" variant="ghost" loading={edit.shot.isPending && !!edit.shot.variables?.keep_picture} onClick={() => go({ keep_picture: true }, 'Its movement will be made again.')}>
                  Only the movement
                </Button>
              )}
            </div>
          </div>
        </>
      )}
      {edit.shot.isError && (
        <p role="alert" className="text-small text-studio-danger">
          {edit.shot.error.message}
        </p>
      )}
    </div>
  )
}
