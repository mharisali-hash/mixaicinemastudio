import { useId, useState } from 'react'
import { Link } from 'react-router'
import { Box, Clapperboard, Sparkles } from 'lucide-react'
import { ImageSourceField } from '@/components/media/ImageSourceField'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useShootRun } from '@/hooks/useProductShoot'
import { make3dHref } from '@/lib/model3d'
import { shootApi, type ShootOptions } from '@/lib/productShoot'
import { announce } from '@/stores/ui'
import { Chips, TabIntro } from './parts'
import { panel } from './shared'

export function VideosTab({ options, imageId, onImage }: { options: ShootOptions; imageId: string | null; onImage: (id: string | null) => void }) {
  const uid = useId()
  const [camera, setCamera] = useState('push_in')
  const [motion, setMotion] = useState<string | null>(null)
  const [length, setLength] = useState(5)
  const [aspect, setAspect] = useState('9:16')
  const [note, setNote] = useState('')
  const [why, setWhy] = useState<string | null>(null)
  const run = useShootRun(shootApi.video)
  const suggest = useShootRun(shootApi.suggestMotion)

  const submit = () => {
    if (!imageId || run.isPending) return
    run.mutate(
      { image_id: imageId, camera, scene_motion: motion, duration_s: length, aspect, ...(note.trim() ? { note: note.trim() } : {}) },
      { onSuccess: () => announce(`Making a ${length}-second video. It appears below when it's done, in a few minutes.`) },
    )
  }

  return (
    <form
      className={panel}
      aria-label="Product video"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <TabIntro title="Product video">The camera and the setting move; your product stays still and sharp.</TabIntro>
      <div className="grid gap-4 md:grid-cols-[18rem_minmax(0,1fr)]">
        <ImageSourceField label="Start picture" value={imageId} onChange={(id) => (onImage(id), setWhy(null))} required aspectClass="aspect-[4/5]" hint="A product photo from this page works best." />
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              disabled={!imageId || suggest.isPending}
              onClick={() =>
                imageId &&
                suggest.mutate(imageId, {
                  onSuccess: (s) => {
                    setCamera(s.camera[0])
                    setMotion(s.scene_motion)
                    setWhy(s.why)
                    announce(`Picked ${s.camera[0].replace('_', ' ')}${s.scene_motion ? ` with ${s.scene_motion.replace('_', ' ')}` : ''}.`)
                  },
                })
              }
            >
              <Sparkles aria-hidden />
              Pick the motion for me
            </Button>
            {why && <p className="text-small text-studio-muted">{why}</p>}
          </div>
          <Chips label="Camera" options={options.camera_moves} value={camera} onChange={(v) => v && setCamera(v)} />
          <Chips label="Around the product" options={options.scene_motions} value={motion} onChange={setMotion} allowNone hint={motion ? undefined : 'Optional: leave it still.'} />
          <div className="grid gap-4 sm:grid-cols-2">
            <Chips label="Length" options={options.video_lengths.map((n) => ({ id: n, label: `${n} s` }))} value={length} onChange={(v) => v && setLength(v)} />
            <Chips label="Shape" options={options.video_aspects.map((a) => ({ id: a, label: a }))} value={aspect} onChange={(v) => v && setAspect(v)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${uid}-note`}>Anything else (optional)</Label>
            <Input id={`${uid}-note`} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder="e.g. warm evening light slowly fades in" />
          </div>
        </div>
      </div>
      {run.isError && <ErrorState compact title="Couldn't start" error={run.error} />}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" size="lg" disabled={!imageId || run.isPending}>
          <Clapperboard aria-hidden />
          Make a {length}-second video
        </Button>
        <p className="text-small text-studio-muted">{imageId ? 'A few minutes once it starts.' : 'Add a start picture first.'}</p>
        {imageId && (
          <Link to={make3dHref({ picture: imageId })} className="ml-auto inline-flex items-center gap-1.5 text-small text-studio-muted underline-offset-4 hover:text-studio-text hover:underline">
            <Box aria-hidden className="size-4" />
            A 360° turntable instead, in 3D Studio
          </Link>
        )}
      </div>
    </form>
  )
}
