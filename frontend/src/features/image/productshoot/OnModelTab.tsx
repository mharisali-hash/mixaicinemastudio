import { useId, useState } from 'react'
import { Loader2, Shirt, UserPlus } from 'lucide-react'
import { RefSlot } from '@/components/generate/RefSlot'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useShootModels, useShootRun } from '@/hooks/useProductShoot'
import { DEFAULT_PERSON, pickLabel, shootApi, type PersonForm, type ShootOptions } from '@/lib/productShoot'
import { cn, plural } from '@/lib/utils'
import { announce } from '@/stores/ui'
import { Chips, TabIntro } from './parts'
import { panel } from './shared'

type Who = 'ai' | 'photo'

const PICKER_LABELS: Record<keyof PersonForm, string> = { gender: 'Model', age: 'Age', look: 'Look', body: 'Build', hair: 'Hair', pose: 'Pose' }

function NewModel({ options, onMade }: { options: ShootOptions; onMade: (ids: string[]) => void }) {
  const [p, setP] = useState<PersonForm>(DEFAULT_PERSON)
  const make = useShootRun(shootApi.makeModel)
  return (
    <div className="flex flex-col gap-3 rounded-[6px] border border-studio-border-strong p-3">
      <div className="grid gap-3 md:grid-cols-2">
        {(Object.keys(PICKER_LABELS) as (keyof PersonForm)[]).map((k) => (
          <Chips key={k} label={PICKER_LABELS[k]} options={options.model_picker[k].map((v) => ({ id: v, label: pickLabel(v) }))} value={p[k]} onChange={(v) => v && setP((x) => ({ ...x, [k]: v }))} />
        ))}
      </div>
      {make.isError && <ErrorState compact title="Couldn't start" error={make.error} />}
      <div className="flex items-center gap-3">
        <Button
          type="button"
          disabled={make.isPending}
          onClick={() => make.mutate({ ...p, count: 2 }, { onSuccess: (r) => (onMade(r.items.map((i) => i.id)), announce('Making two models to choose from. About half a minute.')) })}
        >
          <UserPlus aria-hidden />
          Make two to choose from
        </Button>
        <p className="text-small text-studio-muted">Made-up adults, kept here for every product.</p>
      </div>
    </div>
  )
}

export function OnModelTab({ options }: { options: ShootOptions }) {
  const uid = useId()
  const [who, setWho] = useState<Who>('ai')
  const [models, setModels] = useState<string[]>([])
  const [photo, setPhoto] = useState<string | null>(null)
  const [consent, setConsent] = useState(false)
  const [items, setItems] = useState<(string | null)[]>([null, null])
  const [category, setCategory] = useState<string | null>(null)
  const [where, setWhere] = useState<'keep' | 'studio' | 'custom'>('keep')
  const [place, setPlace] = useState('')
  const [takes, setTakes] = useState(1)
  const [adding, setAdding] = useState(false)
  const made = useShootModels()
  const run = useShootRun(shootApi.onModel)
  const wear = options.wear.find((w) => w.id === category)
  const people = who === 'ai' ? models : photo ? [photo] : []
  const products = items.filter((x): x is string => !!x)
  const count = people.length * takes * (wear?.extra_close ? 2 : 1)

  const blocked = !people.length
    ? who === 'ai'
      ? 'Pick a model (or make one).'
      : 'Add the person’s photo.'
    : who === 'photo' && !consent
      ? 'Tick that this is you, or that you have their permission.'
      : !products.length
        ? 'Add the product photo.'
        : !category
          ? 'Say what kind of item it is.'
          : null

  const submit = () => {
    if (blocked || run.isPending || !category) return
    run.mutate(
      {
        person_ids: people,
        product_ids: products,
        category,
        consent: who === 'photo' && consent,
        takes,
        ...(where === 'custom' && place.trim() ? { where: place.trim() } : where !== 'custom' ? { where } : {}),
      },
      { onSuccess: (r) => announce(`Making ${plural(r.items.length, 'picture')}. About 30 seconds each.`) },
    )
  }

  return (
    <form
      className={panel}
      aria-label="On a model"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <TabIntro title="On a model">Your clothing or accessory, worn by an AI model or by someone in your own photo.</TabIntro>

      <Chips
        label="Who wears it"
        options={[
          { id: 'ai' as Who, label: 'AI model' },
          { id: 'photo' as Who, label: 'A photo of a person' },
        ]}
        value={who}
        onChange={(v) => v && setWho(v)}
      />

      {who === 'ai' ? (
        <div className="flex flex-col gap-2">
          <div className="section-label" id={`${uid}-models`}>
            Your models {models.length > 0 && <span className="normal-case text-studio-muted">· {models.length} picked</span>}
          </div>
          <ul aria-labelledby={`${uid}-models`} className="flex flex-wrap gap-2">
            {(made.data ?? []).map((m) => {
              const picked = models.includes(m.id)
              const busy = m.status === 'queued' || m.status === 'generating'
              return (
                <li key={m.id}>
                  <button
                    type="button"
                    aria-pressed={picked}
                    disabled={busy}
                    onClick={() => setModels((x) => (picked ? x.filter((i) => i !== m.id) : [...x, m.id].slice(-4)))}
                    aria-label={`${m.title}${busy ? ', still being made' : ''}`}
                    className={cn('relative block h-32 w-[5.5rem] overflow-hidden rounded-[6px] border-2 bg-studio-raised', picked ? 'border-studio-accent' : 'border-studio-border-strong')}
                  >
                    {m.thumb_url ? <img src={m.thumb_url} alt="" className="size-full object-cover" /> : <Loader2 aria-hidden className="m-auto size-5 animate-spin" />}
                  </button>
                </li>
              )
            })}
            <li>
              <button
                type="button"
                aria-expanded={adding}
                onClick={() => setAdding((a) => !a)}
                className="flex h-32 w-[5.5rem] flex-col items-center justify-center gap-1 rounded-[6px] border-2 border-dashed border-studio-border-strong text-small text-studio-muted hover:text-studio-text"
              >
                <UserPlus aria-hidden className="size-5" />
                New model
              </button>
            </li>
          </ul>
          <p className="text-small text-studio-muted">Pick up to four: each wears the product.</p>
          {adding && <NewModel options={options} onMade={(ids) => (setAdding(false), setModels(ids.slice(0, 1)))} />}
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <RefSlot label="The person" value={photo} onChange={setPhoto} required description="A clear, full-length photo of one person." />
          <label className="flex max-w-xl items-start gap-2 text-body">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-1 size-4 accent-studio-accent" />
            <span>This is me, or I have this person’s permission to use their photo.</span>
          </label>
        </div>
      )}

      <div className="flex flex-wrap gap-3">
        <RefSlot label="Product" value={items[0]} onChange={(id) => setItems(([, b]) => [id, b])} required description="The garment or item: a flat-lay or a product photo." />
        <RefSlot label="Second item" value={items[1]} onChange={(id) => setItems(([a]) => [a, id])} description="Optional: e.g. trousers to go with the top." />
      </div>

      <Chips label="What is it" options={options.wear} value={category} onChange={setCategory} hint={wear?.extra_close ? 'Also a close-up, so it shows.' : undefined} />

      <div className="flex flex-col gap-2">
        <Chips
          label="Background"
          options={[
            { id: 'keep' as const, label: 'Keep the photo’s' },
            { id: 'studio' as const, label: 'Plain studio' },
            { id: 'custom' as const, label: 'Somewhere else' },
          ]}
          value={where}
          onChange={(v) => v && setWhere(v)}
        />
        {where === 'custom' && (
          <div className="flex max-w-xl flex-col gap-1.5">
            <Label htmlFor={`${uid}-where`}>Where</Label>
            <Input id={`${uid}-where`} value={place} maxLength={200} onChange={(e) => setPlace(e.target.value)} placeholder="e.g. a sunny street in Lahore's old city" />
          </div>
        )}
      </div>

      <Chips label="Takes" options={[1, 2, 3, 4].map((n) => ({ id: n, label: `×${n}` }))} value={takes} onChange={(v) => v && setTakes(v)} />

      {run.isError && <ErrorState compact title="Couldn't start" error={run.error} />}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" size="lg" disabled={!!blocked || run.isPending}>
          <Shirt aria-hidden />
          Try it on{count ? ` · ${plural(count, 'picture')}` : ''}
        </Button>
        <p className="text-small text-studio-muted">{blocked ?? 'Fully clothed, about 30 seconds a picture.'}</p>
      </div>
    </form>
  )
}
