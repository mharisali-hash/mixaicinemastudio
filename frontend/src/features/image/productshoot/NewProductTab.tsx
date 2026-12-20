import { useId, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, Loader2, Package, PenTool, Sparkles } from 'lucide-react'
import { RefSlot } from '@/components/generate/RefSlot'
import { ErrorState } from '@/components/studio/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useBrandKits } from '@/hooks/useBrandKits'
import { useDrafts, useKitPacks, useLogos, useShootRun } from '@/hooks/useProductShoot'
import { shootApi, type NewProductOptions, type PacksForm } from '@/lib/productShoot'
import type { MediaItem } from '@/lib/types'
import { cn, plural } from '@/lib/utils'
import { announce } from '@/stores/ui'
import { Chips, MultiChips } from './parts'
import { panel } from './shared'

const isBusy = (m: MediaItem) => m.status === 'queued' || m.status === 'generating'
// logos are mostly made for light packs, so they're judged on a light checker
const checker = 'bg-[conic-gradient(#ebe6dc_25%,#f7f4ee_0_50%,#ebe6dc_0_75%,#f7f4ee_0)] bg-[length:16px_16px]'

function Step({ n, title, intro, done, children }: { n: number; title: string; intro: string; done?: string | null; children: React.ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id} className={panel}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span
          aria-hidden
          className={cn(
            'grid size-7 shrink-0 place-items-center rounded-full border text-small font-semibold',
            done ? 'border-studio-accent bg-studio-accent text-studio-bg' : 'border-studio-border-strong text-studio-muted',
          )}
        >
          {done ? <Check className="size-4" /> : n}
        </span>
        <h2 id={id} className="font-display text-panel font-semibold">
          <span className="sr-only">Step {n}: </span>
          {title}
        </h2>
        <p className="text-small text-studio-muted">{done ?? intro}</p>
      </div>
      {children}
    </section>
  )
}

/** Pictures to choose one from: a radio group of thumbnails, still-cooking ones shown spinning. */
function PickGrid({ label, items, value, onChange, wide, transparent }: { label: string; items: MediaItem[]; value: string | null; onChange: (id: string) => void; wide?: boolean; transparent?: boolean }) {
  const id = useId()
  if (!items.length) return null
  return (
    <div className="flex flex-col gap-1.5">
      <div id={id} className="section-label">
        {label}
      </div>
      <ul role="radiogroup" aria-labelledby={id} className={cn('grid gap-2', wide ? 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-4' : 'grid-cols-3 sm:grid-cols-4 lg:grid-cols-6')}>
        {items.map((m) => {
          const busy = isBusy(m)
          const failed = m.status === 'failed'
          const picked = value === m.id
          return (
            <li key={m.id}>
              <button
                type="button"
                role="radio"
                aria-checked={picked}
                disabled={busy || failed}
                onClick={() => onChange(m.id)}
                aria-label={`${m.title}${busy ? ', still being made' : failed ? ', failed' : ''}`}
                className={cn(
                  'relative block aspect-square w-full overflow-hidden rounded-[6px] border-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent',
                  transparent ? checker : 'bg-studio-raised',
                  picked ? 'border-studio-accent' : 'border-studio-border-strong hover:border-studio-border-hover',
                )}
              >
                {m.thumb_url && !busy ? (
                  <img src={m.thumb_url} alt="" loading="lazy" className={cn('size-full', transparent ? 'object-contain p-2' : 'object-cover')} />
                ) : (
                  <span className="grid size-full place-items-center text-small text-studio-muted">
                    {busy ? <Loader2 aria-hidden className="size-5 animate-spin" /> : 'Failed'}
                  </span>
                )}
                {picked && (
                  <span aria-hidden className="absolute right-1.5 top-1.5 grid size-5 place-items-center rounded-full bg-studio-accent text-studio-bg">
                    <Check className="size-3.5" />
                  </span>
                )}
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function Field({ label, value, onChange, placeholder, max, required, hint }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string; max: number; required?: boolean; hint?: string }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} value={value} maxLength={max} required={required} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-describedby={hint ? `${id}-h` : undefined} />
      {hint && (
        <p id={`${id}-h`} className="text-small text-studio-muted">
          {hint}
        </p>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- 1. the product

function ProductStep({ what, setWhat, picked, setPicked, onUse }: { what: string; setWhat: (v: string) => void; picked: string | null; setPicked: (id: string | null) => void; onUse: (productId: string) => void }) {
  const [look, setLook] = useState('')
  const drafts = useDrafts()
  const make = useShootRun(shootApi.newProduct)
  const use = useShootRun((id: string) => shootApi.addProduct(id, what.trim() || undefined))
  const items = drafts.data ?? []
  return (
    <Step n={1} title="Your product" intro="No photo yet? Describe it and pick the best of four." done={use.isSuccess ? 'Added to your products.' : null}>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (what.trim()) make.mutate({ what: what.trim(), ...(look.trim() ? { look: look.trim() } : {}), count: 4 }, { onSuccess: () => announce('Making four to choose from. About 20 seconds each.') })
        }}
      >
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="What is it?" value={what} onChange={setWhat} max={200} required placeholder="e.g. golden jaggery cubes" />
          <Field label="How it should look (optional)" value={look} onChange={setLook} max={200} placeholder="e.g. a neat pile, a few broken pieces" />
        </div>
        {make.isError && <ErrorState compact title="Couldn't start" error={make.error} />}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant={items.length ? 'secondary' : 'primary'} disabled={!what.trim() || make.isPending}>
            <Sparkles aria-hidden />
            Make four to choose from
          </Button>
          <p className="text-small text-studio-muted">Already have a photo? Add it on the Photos tab.</p>
        </div>
      </form>
      <PickGrid label="Pick one" items={items} value={picked} onChange={setPicked} />
      {picked && (
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" variant="primary" disabled={use.isPending} onClick={() => use.mutate(picked, { onSuccess: (p) => (onUse(p.id), announce('Added to your products. Photos and Videos can use it now.')) })}>
            Use this product
          </Button>
          <p className="text-small text-studio-muted">It also goes on the packs in step 3.</p>
          {use.isError && <ErrorState compact title="Couldn't add it" error={use.error} />}
        </div>
      )}
    </Step>
  )
}

// ---------------------------------------------------------------- 2. brand and logo

function FeelPicker({ feels, value, onChange }: { feels: NewProductOptions['feels']; value: string; onChange: (id: string) => void }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1.5">
      <div id={id} className="section-label">
        Feel
      </div>
      <div role="radiogroup" aria-labelledby={id} className="flex flex-wrap gap-2">
        {feels.map((f) => (
          <button
            key={f.id}
            type="button"
            role="radio"
            aria-checked={value === f.id}
            onClick={() => onChange(f.id)}
            className={cn(
              'flex min-h-9 items-center gap-2 rounded-[6px] border px-2.5 py-1 text-small focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-studio-accent',
              value === f.id ? 'border-studio-accent bg-studio-accent/15 text-studio-text' : 'border-studio-border-strong bg-studio-raised text-studio-muted hover:text-studio-text',
            )}
          >
            <span aria-hidden className="flex">
              {f.colours.map((c) => (
                <span key={c} className="-mr-1 size-4 rounded-full border border-black/30" style={{ background: c }} />
              ))}
            </span>
            <span className="ml-1">{f.label}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

const COLOUR_ROLES = ['Main', 'Accent', 'Light']

function BrandStep({ options, sell, kitId, onKit }: { options: NewProductOptions; sell: string; kitId: string | null; onKit: (id: string | null) => void }) {
  const qc = useQueryClient()
  const { kits } = useBrandKits()
  const withLogo = kits.filter((k) => k.logos?.primary?.media_id)
  const [mode, setMode] = useState<'new' | 'kit'>('new')
  const [name, setName] = useState('')
  const [what, setWhat] = useState<string | null>(null)
  const [tagline, setTagline] = useState('')
  const [feel, setFeel] = useState(options.feels[0]?.id ?? 'natural')
  const [colours, setColours] = useState<string[]>(options.feels[0]?.colours ?? [])
  const [logo, setLogo] = useState<string | null>(null)
  const logos = useLogos()
  const exact = useShootRun(shootApi.exactLogos)
  const designed = useShootRun(shootApi.designedLogos)
  const save = useShootRun(shootApi.saveBrand)
  const form = { name: name.trim(), what: (what ?? sell).trim() || undefined, tagline: tagline.trim() || undefined, feel, palette: colours }
  const picked = kits.find((k) => k.id === kitId)

  const pickFeel = (id: string) => {
    setFeel(id)
    setColours(options.feels.find((f) => f.id === id)?.colours ?? [])
  }

  return (
    <Step n={2} title="Brand and logo" intro="Your brand name, a logo, and colours for the packs." done={picked ? `Using the ${picked.name} brand kit.` : null}>
      {withLogo.length > 0 && (
        <Chips
          label="Logo"
          options={[
            { id: 'new' as const, label: 'Make a new logo' },
            { id: 'kit' as const, label: 'Use a brand kit I have' },
          ]}
          value={mode}
          onChange={(v) => v && setMode(v)}
        />
      )}

      {mode === 'kit' && withLogo.length > 0 ? (
        <Chips label="Brand kit" options={withLogo.map((k) => ({ id: k.id, label: k.name }))} value={kitId} onChange={(v) => onKit(v)} />
      ) : (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (!form.name) return
            setLogo(null)
            exact.mutate(form)
            designed.mutate({ ...form, count: 3 })
            announce('Three exact-name logos are ready. Three designed ones take about a minute.')
          }}
        >
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Brand name" value={name} onChange={setName} max={40} required placeholder="e.g. Hay Jagrys" />
            <Field label="What you sell" value={what ?? sell} onChange={setWhat} max={60} placeholder="e.g. Pure Cane Jaggery" />
            <Field label="Short line (optional)" value={tagline} onChange={setTagline} max={60} placeholder="e.g. Slow cooked, the old way" />
          </div>
          <FeelPicker feels={options.feels} value={feel} onChange={pickFeel} />
          <fieldset className="flex flex-col gap-1.5">
            <legend className="section-label mb-1.5">Colours</legend>
            <div className="flex flex-wrap items-center gap-3">
              {colours.map((c, i) => (
                <label key={i} className="flex items-center gap-1.5 text-small text-studio-muted">
                  <input type="color" value={c} onChange={(e) => setColours((x) => x.map((y, j) => (j === i ? e.target.value : y)))} className="size-8 cursor-pointer rounded-[4px] border border-studio-border-strong bg-transparent" />
                  {COLOUR_ROLES[i]}
                </label>
              ))}
            </div>
          </fieldset>
          {exact.isError && <ErrorState compact title="Couldn't make the logos" error={exact.error} />}
          {designed.isError && <p className="text-small text-studio-muted">Designed logos aren't available right now; the exact-name ones are ready.</p>}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" variant={logos.data?.length ? 'secondary' : 'primary'} disabled={!form.name || exact.isPending}>
              <PenTool aria-hidden />
              Make logos
            </Button>
            <p className="text-small text-studio-muted">Exact-name logos are spelt just as you type. Designed ones are checked and redrawn if the name slips.</p>
          </div>
          <PickGrid label="Pick a logo" items={logos.data ?? []} value={logo} onChange={setLogo} wide transparent />
          {logo && (
            <div className="flex flex-wrap items-center gap-3">
              <Button
                type="button"
                variant="primary"
                disabled={!form.name || save.isPending}
                onClick={() =>
                  save.mutate(
                    { ...form, logo_id: logo },
                    {
                      onSuccess: (r) => {
                        qc.invalidateQueries({ queryKey: ['brand-kits'] })
                        onKit(r.kit_id)
                        announce(`Saved as the ${form.name} brand kit. Ads and Print can use it too.`)
                      },
                    },
                  )
                }
              >
                Use this logo
              </Button>
              <p className="text-small text-studio-muted">Saved as a brand kit, so Ads and Print can use it too.</p>
              {save.isError && <ErrorState compact title="Couldn't save the brand" error={save.error} />}
            </div>
          )}
        </form>
      )}
    </Step>
  )
}

// ---------------------------------------------------------------- 3. packaging

const SHOW_LABELS: Record<PacksForm['show'], string> = { beside: 'Beside the pack', spilling: 'Spilling out', pack_only: 'Pack only' }

function PackStep({ options, kitId, product, setProduct, sell, onUse }: { options: NewProductOptions; kitId: string | null; product: string | null; setProduct: (id: string | null) => void; sell: string; onUse: (productId: string) => void }) {
  const [kinds, setKinds] = useState<string[]>(['stand_pouch', 'tuck_box'])
  const [what, setWhat] = useState<string | null>(null)
  const [weight, setWeight] = useState('')
  const [line, setLine] = useState('')
  const [show, setShow] = useState<PacksForm['show']>('beside')
  const [takes, setTakes] = useState(1)
  const [pick, setPick] = useState<string | null>(null)
  const packs = useKitPacks(kitId)
  const run = useShootRun(shootApi.makePacks)
  const use = useShootRun((id: string) => shootApi.addProduct(id))
  const n = kinds.length * takes
  const blocked = !kitId ? 'Pick or make a logo in step 2 first.' : !kinds.length ? 'Pick one or more packs.' : null

  return (
    <Step n={3} title="Packaging" intro="Your logo on pouches and boxes, with your product beside them.">
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (blocked || !kitId) return
          run.mutate(
            {
              kit_id: kitId,
              ...(product ? { product_id: product } : {}),
              ...((what ?? sell).trim() ? { what: (what ?? sell).trim() } : {}),
              ...(weight.trim() ? { weight: weight.trim() } : {}),
              ...(line.trim() ? { line: line.trim() } : {}),
              kinds,
              show: product ? show : 'pack_only',
              takes,
            },
            { onSuccess: (r) => announce(`Making ${plural(r.items.length, 'pack')}. About 30 seconds each; each name is checked.`) },
          )
        }}
      >
        <MultiChips label="Packs" options={options.packs} value={kinds} onChange={setKinds} />
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="Printed under the logo" value={what ?? sell} onChange={setWhat} max={50} placeholder="e.g. Pure Jaggery" />
          <Field label="Weight (optional)" value={weight} onChange={setWeight} max={20} placeholder="e.g. 500 g" />
          <Field label="One more line (optional)" value={line} onChange={setLine} max={50} placeholder="e.g. Made in Pakistan" />
        </div>
        <p className="text-small text-studio-muted">Only these words go on the pack. Nothing else is added.</p>
        <div className="grid gap-4 md:grid-cols-[12rem_minmax(0,1fr)]">
          <RefSlot label="Your product (optional)" value={product} onChange={setProduct} description="Shown with the pack." />
          <div className="flex flex-col gap-3">
            {product && <Chips label="Show the product" options={options.show.map((s) => ({ id: s as PacksForm['show'], label: SHOW_LABELS[s as PacksForm['show']] ?? s }))} value={show} onChange={(v) => v && setShow(v)} />}
            <Chips
              label="Takes of each"
              options={[
                { id: 1, label: '1' },
                { id: 2, label: '2' },
              ]}
              value={takes}
              onChange={(v) => v && setTakes(v)}
            />
          </div>
        </div>
        {run.isError && <ErrorState compact title="Couldn't start" error={run.error} />}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant="primary" disabled={!!blocked || run.isPending}>
            <Package aria-hidden />
            Make {plural(n, 'pack')}
          </Button>
          {blocked && <p className="text-small text-studio-muted">{blocked}</p>}
        </div>
      </form>
      <PickGrid label="Your packs" items={packs.data ?? []} value={pick} onChange={setPick} wide />
      {pick && (
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" variant="primary" disabled={use.isPending} onClick={() => use.mutate(pick, { onSuccess: (p) => (onUse(p.id), announce('Pack added to your products. Shoot it in any scene on the Photos tab.')) })}>
            Use as my product
          </Button>
          <p className="text-small text-studio-muted">Then put it in a scene, make a video, or a listing set.</p>
          {use.isError && <ErrorState compact title="Couldn't add it" error={use.error} />}
        </div>
      )}
    </Step>
  )
}

export function NewProductTab({ options, onProduct }: { options: NewProductOptions; onProduct: (productId: string, go: boolean) => void }) {
  const [what, setWhat] = useState('')
  const [draft, setDraft] = useState<string | null>(null)
  // undefined: follow the product picked in step 1; null: the person took it off
  const [packProduct, setPackProduct] = useState<string | null | undefined>(undefined)
  const [kitId, setKitId] = useState<string | null>(null)
  // "golden jaggery cubes" → "Golden Jaggery Cubes" as a starting point for the pack line; the person can change it
  const sell = what.trim().replace(/\b\p{L}/gu, (c) => c.toUpperCase())

  return (
    <div className="flex flex-col gap-4">
      <ProductStep
        what={what}
        setWhat={setWhat}
        picked={draft}
        setPicked={setDraft}
        onUse={(id) => {
          setPackProduct(undefined)
          onProduct(id, false)
        }}
      />
      <BrandStep options={options} sell={sell} kitId={kitId} onKit={setKitId} />
      <PackStep options={options} kitId={kitId} product={packProduct === undefined ? draft : packProduct} setProduct={setPackProduct} sell={sell} onUse={(id) => onProduct(id, true)} />
    </div>
  )
}
