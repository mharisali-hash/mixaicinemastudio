import { useId, useState } from 'react'
import { Bookmark, Camera, Trash2 } from 'lucide-react'
import { RefSlot } from '@/components/generate/RefSlot'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { useLooks, useShootRun } from '@/hooks/useProductShoot'
import { DEFAULT_PHOTO, photosPayload, shootApi, type PhotoForm, type ShootMode, type ShootOptions } from '@/lib/productShoot'
import { cn, plural } from '@/lib/utils'
import { announce } from '@/stores/ui'
import { Chips, MultiChips } from './parts'
import { panel } from './shared'

const MODES: { id: ShootMode; label: string; hint: string }[] = [
  { id: 'exact', label: 'Exact', hint: 'Your product exactly as photographed, in a new scene' },
  { id: 'free', label: 'Creative', hint: 'Freer scenes; small details of the product may change' },
  { id: 'packshot', label: 'Plain packshot', hint: 'Clean colour background for marketplaces, ready at once' },
]

// a tint per group, so the cards read at a glance before any picture loads
const GROUP_TINT: Record<string, string> = {
  clothing: 'from-[#b9a48a] to-[#6f6457]',
  beauty: 'from-[#e9d5cf] to-[#a8817a]',
  food: 'from-[#c58b4f] to-[#5e3b22]',
  jewellery: 'from-[#3b3b46] to-[#121216]',
  home: 'from-[#c9cfc2] to-[#717a6b]',
  seasonal: 'from-[#c9a23c] to-[#7a2a1f]',
}

function SceneCards({ options, value, onChange }: { options: ShootOptions; value: string | null; onChange: (id: string | null) => void }) {
  const [group, setGroup] = useState(options.groups[0]?.id ?? 'clothing')
  const id = useId()
  const scenes = options.scenes.filter((s) => s.group === group)
  return (
    <div className="flex flex-col gap-2">
      <div id={id} className="section-label">
        Scene
      </div>
      <div role="tablist" aria-label="Scene groups" className="flex flex-wrap gap-1">
        {options.groups.map((g) => (
          <button
            key={g.id}
            role="tab"
            type="button"
            aria-selected={group === g.id}
            onClick={() => setGroup(g.id)}
            className={cn('rounded-full px-3 py-1 text-small', group === g.id ? 'bg-studio-raised text-studio-text' : 'text-studio-muted hover:text-studio-text')}
          >
            {g.label}
          </button>
        ))}
      </div>
      <div role="radiogroup" aria-labelledby={id} className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {scenes.map((s) => (
          <button
            key={s.id}
            type="button"
            role="radio"
            aria-checked={value === s.id}
            onClick={() => onChange(value === s.id ? null : s.id)}
            className={cn(
              'flex aspect-[4/3] items-end rounded-[6px] border-2 bg-gradient-to-br p-2 text-left text-small font-medium text-white shadow-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent',
              GROUP_TINT[s.group] ?? GROUP_TINT.home,
              value === s.id ? 'border-studio-accent' : 'border-transparent',
            )}
          >
            <span className="drop-shadow">{s.label}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

export function PhotosTab({ options, productIds }: { options: ShootOptions; productIds: string[] }) {
  const uid = useId()
  const [form, setForm] = useState<PhotoForm>(DEFAULT_PHOTO)
  const [lookName, setLookName] = useState('')
  const set = <K extends keyof PhotoForm>(k: K, v: PhotoForm[K]) => setForm((f) => ({ ...f, [k]: v }))
  const looks = useLooks()
  const photos = useShootRun(shootApi.photos)
  const packshot = useShootRun(shootApi.packshot)
  const saveLook = useShootRun(shootApi.saveLook)
  const removeLook = useShootRun(shootApi.removeLook)
  const plain = form.mode === 'packshot'
  const run = plain ? packshot : photos

  const sizes = Math.max(1, new Set(options.marketplaces.filter((m) => form.marketplaces.includes(m.id)).map((m) => (plain ? m.id : m.aspect))).size)
  const count = productIds.length * sizes * (plain ? 1 : form.takes)
  const blocked = !productIds.length
    ? 'Pick a product above first.'
    : !plain && !form.scene_id && !form.scene_text.trim()
      ? 'Pick a scene or describe one.'
      : null

  const submit = () => {
    if (blocked || run.isPending) return
    if (plain) {
      packshot.mutate(
        { product_ids: productIds, marketplaces: form.marketplaces, aspect: form.aspect, backdrop: form.backdrop, shadow: form.shadow },
        { onSuccess: (r) => announce(`${plural(r.items.length, 'packshot')} ready below.`) },
      )
    } else {
      photos.mutate(photosPayload(form, productIds), { onSuccess: (r) => announce(`Making ${plural(r.items.length, 'photo')}. They appear below as they finish.`) })
    }
  }

  return (
    <form
      className={panel}
      aria-label="Product photos"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <Chips label="Kind" options={MODES} value={form.mode} onChange={(v) => v && set('mode', v)} hint={MODES.find((m) => m.id === form.mode)?.hint} />

      {!plain && (
        <>
          <SceneCards options={options} value={form.scene_id} onChange={(id) => set('scene_id', id)} />
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${uid}-scene`}>{form.scene_id ? 'Anything to add to the scene' : 'Or describe your own scene'}</Label>
            <Textarea
              id={`${uid}-scene`}
              rows={2}
              maxLength={600}
              value={form.scene_text}
              onChange={(e) => set('scene_text', e.target.value)}
              placeholder="e.g. on a rooftop café table at golden hour, city blurred behind"
            />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Chips label="Shot" options={options.shots} value={form.shot} onChange={(v) => set('shot', v)} allowNone hint={form.shot ? undefined : "Empty: the scene's own"} />
            <Chips label="Shadow" options={options.shadows} value={form.shadow} onChange={(v) => v && set('shadow', v)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${uid}-props`}>Props around it (optional)</Label>
            <Input
              id={`${uid}-props`}
              value={form.props.join(', ')}
              onChange={(e) => set('props', e.target.value.split(',').map((p) => p.trimStart()).slice(0, 4))}
              placeholder="e.g. lemon slices, mint leaves"
            />
          </div>
          <div className="flex flex-wrap items-start gap-6">
            <RefSlot label="Match a look" value={form.style_id} onChange={(id) => set('style_id', id)} description="A photo whose colours and light to follow (optional)." />
            {form.mode === 'exact' && (
              <label className="flex items-center gap-2 text-body">
                <Switch checked={form.match_light} onCheckedChange={(v) => set('match_light', v)} />
                Blend the product into the scene's light
              </label>
            )}
          </div>
        </>
      )}

      {plain && (
        <div className="grid gap-4 md:grid-cols-2">
          <Chips label="Background" options={options.backdrops.map((b) => ({ id: b.id, label: b.id.charAt(0).toUpperCase() + b.id.slice(1) }))} value={form.backdrop} onChange={(v) => v && set('backdrop', v)} />
          <Chips label="Shadow" options={options.shadows} value={form.shadow} onChange={(v) => v && set('shadow', v)} />
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <MultiChips
          label="Made for"
          options={options.marketplaces}
          value={form.marketplaces}
          onChange={(v) => set('marketplaces', v)}
          hint={form.marketplaces.length ? 'One set per size these need.' : 'Or pick a shape on the right.'}
        />
        {!form.marketplaces.length && <Chips label="Shape" options={options.aspects.map((a) => ({ id: a, label: a }))} value={form.aspect} onChange={(v) => v && set('aspect', v)} />}
      </div>

      {!plain && <Chips label="Takes" options={[1, 2, 3, 4].map((n) => ({ id: n, label: `×${n}` }))} value={form.takes} onChange={(v) => v && set('takes', v)} />}

      <details className="rounded-[6px] border border-studio-border-strong px-3 py-2">
        <summary className="cursor-pointer text-small text-studio-muted">Saved looks {looks.data?.length ? `(${looks.data.length})` : ''}</summary>
        <div className="mt-3 flex flex-col gap-3">
          {looks.data?.length ? (
            <ul className="flex flex-wrap gap-2">
              {looks.data.map((l) => (
                <li key={l.id} className="flex items-center gap-1 rounded-[6px] border border-studio-border-strong pl-2">
                  <button type="button" className="text-small hover:text-studio-accent-hover" onClick={() => (setForm({ ...DEFAULT_PHOTO, ...l.recipe }), announce(`${l.name} applied.`))}>
                    {l.name}
                  </button>
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={`Delete the look ${l.name}`} onClick={() => removeLook.mutate(l.id)}>
                    <Trash2 aria-hidden className="size-3.5" />
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-small text-studio-muted">Save a setup you like to use it again on other products.</p>
          )}
          <div className="flex items-end gap-2">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${uid}-look`}>Name this setup</Label>
              <Input id={`${uid}-look`} value={lookName} maxLength={80} onChange={(e) => setLookName(e.target.value)} placeholder="e.g. Summer marble" />
            </div>
            <Button
              type="button"
              disabled={!lookName.trim() || saveLook.isPending}
              onClick={() => {
                const recipe: Partial<PhotoForm> = { ...form }
                delete recipe.takes
                saveLook.mutate({ name: lookName.trim(), recipe }, { onSuccess: () => (setLookName(''), announce('Look saved.')) })
              }}
            >
              <Bookmark aria-hidden />
              Save look
            </Button>
          </div>
        </div>
      </details>

      {run.isError && <ErrorState compact title="Couldn't start" error={run.error} />}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" size="lg" disabled={!!blocked || run.isPending} aria-describedby={blocked ? `${uid}-why` : undefined}>
          <Camera aria-hidden />
          {plain ? `Make ${plural(count, 'packshot')}` : `Shoot ${plural(count, 'photo')}`}
        </Button>
        <p id={`${uid}-why`} className="text-small text-studio-muted">
          {blocked ?? (plain ? 'Drawn here in a moment, no waiting in the queue.' : 'About 30 seconds a photo once it starts.')}
        </p>
      </div>
    </form>
  )
}
